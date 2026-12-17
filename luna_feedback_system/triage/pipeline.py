"""
Triage one event file end to end:

  load Excel → classify with rules → group → (Application only: bug index + instance log + AI)
  → Jira per group (no duplicates across events) → report

Run from the command line:
  python -m triage.pipeline triage_data/sample_events/R1_PI56_210626.xlsx
"""

import json
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from . import (analyzer, bug_index, config, instance_log, jira_out, learning, loader, past_fixes, rules,
               selfheal, store)
from .grouping import build_groups, classify_rows


def _noop(_msg: str) -> None:
    pass


def _from_analyst(group, hist: dict) -> dict:
    """The analyst already confirmed this problem's root cause: reuse it, no LLM call."""
    c = hist["confirmed"]
    bug = c["confirmed_bug"] or c["ai_suspect"]
    return {
        "verdict": "analyst_confirmed", "ai_used": False, "model": None, "ranking": [],
        "suspects": ([{"bug": bug, "confidence": "high", "quotes_verified": True,
                       "reason": f"Confirmed by {c['analyst']} in {c['event']} ({c['created_at'][:10]}).",
                       "log_quote": "", "doc_quote": ""}] if bug else []),
        "root_cause": c["root_cause"] or "(analyst confirmed the earlier AI analysis)",
        "suggested_fix": c["fix"], "verify_steps": [],
        "note": f"Reused analyst decision #{c['id']} — no AI call.",
        "history": hist["entries"], "learnings": [],
    }


def _analyse_application(group, event, docs_cache, progress) -> dict:
    product = group.group_value
    hist = learning.history(group.fingerprint)
    if hist["confirmed"]:
        progress(f"Application issue {product}: analyst already confirmed the root cause — reusing, no AI call")
        return _from_analyst(group, hist)

    if event.image is None:
        docs, idx_stats = [], {"errors": [f"No image number in event name {event.name}"]}
    else:
        if product not in docs_cache:
            progress(f"Indexing bug documents for pi{event.image}/{product}")
            docs_cache[product] = bug_index.index_product(event.image, product)
        docs, idx_stats = docs_cache[product]

    logs, log_errors = {}, []
    for db in group.databases[: config.MAX_LOGS_PER_GROUP]:
        link = instance_log.resolve_link(group.errors[0] if group.errors else "", db, product, event.name)
        try:
            logs[db] = instance_log.error_excerpt(instance_log.fetch(link))
        except Exception as e:  # noqa: BLE001
            log_errors.append(f"{db}: could not fetch instance log ({type(e).__name__}: {e})")

    evidence_text = "\n".join([*logs.values(), *group.descriptions, *group.errors])
    suspects = bug_index.rank_suspects(docs, evidence_text)
    if hist["rejected_suspects"]:                       # analysts said these were wrong for this problem
        suspects = [s for s in suspects if s.bug.bug not in hist["rejected_suspects"]]

    progress(f"Searching similar past fixes for {product} (older images, ChromaDB)")
    similar = past_fixes.find_similar(event.image, product, evidence_text)

    learnings = learning.similar_cases(product, evidence_text, group.normalised_error, group.fingerprint)

    progress(f"Analysing Application issue: {product} ({len(suspects)} candidate bugs, "
             f"{len(similar['matches'])} similar past fixes, {len(learnings)} analyst learnings)")
    result = analyzer.analyse(group, event.image, logs, suspects, similar["matches"],
                              learnings=learnings, rejected=hist["rejected_suspects"])
    result["history"] = hist["entries"]
    result["learnings"] = learnings
    result["bug_index"] = {k: v for k, v in idx_stats.items() if k != "folder"} | {"folder": idx_stats.get("folder")}
    result["instance_log_errors"] = log_errors
    result["past_fixes_search"] = {"stats": similar["stats"], "note": similar["note"]}
    return result


def _self_heal(cdf, groups, event, progress) -> list[dict]:
    """Heal 'object not found' ids once per event, then attach each result to the groups it belongs to."""
    if not config.SELF_HEAL_ENABLED:
        return []
    trigger_errors = [e for e in cdf["error_log"].unique() if selfheal.is_trigger(e)]
    old_ids = [i for e in trigger_errors for i in selfheal.extract_ids(e)]
    if not old_ids:
        return []
    progress(f"Self-healing: {len(set(old_ids))} field id(s) reported as not found")
    results = selfheal.propose(old_ids, event.image, event=event.name, progress=progress)
    by_id = {r["old_id"]: r for r in results}
    for g in groups:
        rows = cdf[(cdf["classification"] == g.classification) & (cdf["rule_id"] == (g.rule_id or 0))
                   & (cdf[g.group_by] == g.group_value)]
        if not g.rule_id:
            rows = rows[rows["norm_error"] == g.normalised_error]
        ids = {i for e in rows["error_log"].unique() if selfheal.is_trigger(e) for i in selfheal.extract_ids(e)}
        g.healing = [by_id[i] for i in sorted(ids) if i in by_id]
    proposed = sum(r["status"] in ("proposed", "already_pending") for r in results)
    approved = sum(r["status"] == "already_approved" for r in results)
    progress(f"Self-healing: {proposed} fix(es) waiting for review, {approved} approved earlier, "
             f"{len(results) - proposed - approved} need investigation")
    return results


def _publish(groups, event, conn, progress) -> list[dict]:
    tickets = []
    for g in groups:
        t = jira_out.build_ticket(g, event)
        if not t:
            continue
        row = conn.execute("SELECT * FROM fingerprints WHERE fingerprint=?", (g.fingerprint,)).fetchone()
        if row and row["jira_key"]:
            t["action"], t["key"] = "update_existing", row["jira_key"]
            if not config.JIRA_DRY_RUN:
                jira_out.comment_issue(t["key"], f"Seen again in {event.name}: {g.count} failures.\n\n{t['description']}")
            conn.execute("UPDATE fingerprints SET last_seen_event=?, times_seen=times_seen+1 WHERE fingerprint=?",
                         (event.name, g.fingerprint))
        else:
            t["action"] = "create"
            t["key"] = (f"DRY-{g.fingerprint[:6].upper()}" if config.JIRA_DRY_RUN else jira_out.create_issue(t))
            conn.execute("INSERT OR REPLACE INTO fingerprints VALUES (?,?,?,?,?,?,?)",
                         (g.fingerprint, event.image, g.classification, event.name, event.name, 1, t["key"]))
        t["dry_run"] = config.JIRA_DRY_RUN
        g.jira = {"key": t["key"], "action": t["action"]}
        tickets.append(t)
    progress(f"Jira: {len(tickets)} tickets ({'dry run' if config.JIRA_DRY_RUN else 'live'})")
    return tickets


def _write_outputs(report: dict, tickets: list[dict], groups) -> Path:
    out = config.OUTPUT_DIR / report["event"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (out / "jiras.json").write_text(json.dumps(tickets, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "groups.json").write_text(
        json.dumps([asdict(g) for g in groups], indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    s = report["summary"]
    md = [f"# Triage report — {report['event']}", "",
          f"Image {report['image']} · {s['rows']} failed rows → {s['groups']} groups → "
          f"{s['jiras_to_create']} new Jiras, {s['jiras_updated']} updated · "
          f"AI calls: {s['ai_calls']} · {report['seconds']}s", "",
          "| Classification | Groups | Rows |", "|---|---|---|"]
    for cls, v in s["by_classification"].items():
        md.append(f"| {cls} | {v['groups']} | {v['rows']} |")
    md += ["", "## Application issues", ""]
    for g in groups:
        if rules.is_application(g.classification):
            a = g.analysis
            md += [f"### {g.group_value} — {g.count} failures ({g.jira.get('key')})",
                   f"- Verdict: **{a.get('verdict')}**"]
            for sus in a.get("suspects", []):
                md.append(f"- Suspect bug **{sus['bug']}** ({sus['confidence']}"
                          f"{', quotes verified' if sus.get('quotes_verified') else ', quotes NOT verified'}): {sus.get('reason')}")
            if a.get("root_cause"):
                md.append(f"- Root cause: {a['root_cause']}")
            if a.get("suggested_fix"):
                md.append(f"- Suggested fix: {a['suggested_fix']}")
            if a.get("note"):
                md.append(f"- Note: {a['note']}")
            for l in a.get("learnings", []):
                used = " — used" if l["feedback_id"] in a.get("learnings_used", []) else ""
                md.append(f"- Analyst learning #{l['feedback_id']} ({l['analyst']}, PI{l['image']}){used}: {l['root_cause']}")
            for p in a.get("similar_past_fixes", []):
                used = " — used in the suggested fix" if p["bug"] in a.get("past_fixes_used", []) else ""
                md.append(f"- Similar past fix: bug {p['bug']} (PI{p['image']}, similarity {p['similarity']}): "
                          f"{p['title']}{used}")
            md.append("")
    if report.get("self_healing"):
        md += ["## Self-healing (object not found)", "",
               "| Old id | Status | New id | Page | Score | Scripts updated | Note |", "|---|---|---|---|---|---|---|"]
        for h in report["self_healing"]:
            files = ", ".join(f"{c['file']} ({c['replacements']})" for c in h.get("changes", [])) or "-"
            md.append(f"| {h['old_id']} | {h['status']} | {h.get('new_id', '-')} | {h.get('page', '-')} | "
                      f"{h.get('score', '-')} | {files} | {h.get('reason', '')} |")
        md.append("")
    md += ["## Jiras", "", "| Key | Action | Type | Priority | Summary |", "|---|---|---|---|---|"]
    for t in tickets:
        md.append(f"| {t['key']} | {t['action']} | {t['issue_type']} | {t['priority']} | {t['summary']} |")
    if report.get("rule_suggestions"):
        md += ["", "## Suggested rules (from analyst reclassifications)", "",
               "| Error | Rules said | Analysts said | Times |", "|---|---|---|---|"]
        for s in report["rule_suggestions"]:
            md.append(f"| {s['error_example']} | {s['from']} | {s['to']} | {s['times']} |")
    if report["unclassified"]:
        md += ["", "## Errors with no rule (add to rules.xlsx)", "", "| Error | Rows | Products |", "|---|---|---|"]
        for u in report["unclassified"]:
            md.append(f"| {u['error']} | {u['rows']} | {', '.join(u['products'])} |")
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    return out


def run_event_file(path: Path, progress: Callable[[str], None] = _noop) -> list[dict]:
    """Process every event in the file. Returns one report per event."""
    progress(f"Loading {path.name}")
    df = loader.load_event_file(path)
    rule_list = rules.load_rules()
    reports = []
    for event_name, edf in df.groupby("event_name", sort=False):
        reports.append(_run_one(event_name, edf, rule_list, path, progress))
    return reports


def _run_one(event_name, df, rule_list, path, progress) -> dict:
    start = time.time()
    event = loader.parse_event_name(event_name)
    progress(f"{event_name}: classifying {len(df)} rows")
    cdf = classify_rows(df, rule_list)
    groups = build_groups(cdf, rule_list, event_name, event.image)
    progress(f"{event_name}: {len(groups)} groups")

    # Analysts' reclassifications of the same problem in earlier runs win over the rules sheet
    for g in groups:
        r = learning.history(g.fingerprint)["reclassify"]
        if r and r["reclassify_to"] != g.classification:
            g.reclassified = {"from": g.classification, "to": r["reclassify_to"], "by": r["analyst"],
                              "event": r["event"], "at": r["created_at"], "note": r["note"]}
            g.classification = r["reclassify_to"]
            progress(f"{g.group_value}: classified as {g.classification} (analyst {r['analyst']}, earlier run)")

    docs_cache: dict = {}
    ai_calls = 0
    for g in groups:
        if rules.is_application(g.classification):
            g.analysis = _analyse_application(g, event, docs_cache, progress)
            ai_calls += int(g.analysis.get("ai_used", False))

    heal_results = _self_heal(cdf, groups, event, progress)

    with store.connect() as conn:
        tickets = _publish(groups, event, conn, progress)
        conn.execute("DELETE FROM groups WHERE event_name=?", (event_name,))
        for g in groups:
            conn.execute("INSERT INTO groups VALUES (?,?,?,?,?,?,?,?)",
                         (g.group_id, event_name, g.fingerprint, g.classification, g.group_by,
                          g.group_value, g.count, store.dumps(asdict(g))))
        conn.execute("INSERT OR REPLACE INTO events VALUES (?,?,?,?,?,?,?,?)",
                     (event_name, event.build, event.image, event.date, str(path), len(df),
                      len(groups), store.now()))

    by_cls: dict = {}
    for g in groups:
        c = by_cls.setdefault(g.classification, {"groups": 0, "rows": 0})
        c["groups"] += 1
        c["rows"] += g.count
    actions = Counter(t["action"] for t in tickets)
    report = {
        "event": event_name, "build": event.build, "image": event.image, "date": event.date,
        "source_file": str(path),
        "seconds": round(time.time() - start, 1),
        "summary": {
            "rows": len(df), "groups": len(groups), "by_classification": by_cls,
            "jiras_to_create": actions.get("create", 0), "jiras_updated": actions.get("update_existing", 0),
            "ai_calls": ai_calls, "jira_dry_run": config.JIRA_DRY_RUN, "llm_model": config.LLM_MODEL,
            "ai_enabled": bool(config.LLM_API_KEY),
        },
        "application_issues": [
            {"product": g.group_value, "failures": g.count, "jira": g.jira, "fingerprint": g.fingerprint,
             "classification": g.classification, "error": g.errors[0] if g.errors else "",
             "reclassified": g.reclassified, **{
                k: g.analysis.get(k) for k in ("verdict", "suspects", "root_cause", "suggested_fix",
                                               "verify_steps", "ranking", "similar_past_fixes",
                                               "past_fixes_used", "past_fixes_search", "note",
                                               "instance_log_errors", "model", "tokens",
                                               "history", "learnings", "learnings_used", "ai_used")}}
            for g in groups if rules.is_application(g.classification)],
        "self_healing": heal_results,
        "rule_suggestions": learning.rule_suggestions(),
        "unclassified": [
            {"error": g.errors[0] if g.errors else g.normalised_error, "rows": g.count, "products": g.products}
            for g in groups if g.classification == rules.UNCLASSIFIED],
    }
    out = _write_outputs(report, tickets, groups)
    report["output_dir"] = str(out)
    progress(f"{event_name}: done in {report['seconds']}s → {out}")
    return report


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m triage.pipeline <event.xlsx>")
    for r in run_event_file(Path(sys.argv[1]), progress=lambda m: print(" ·", m)):
        print(json.dumps(r["summary"], indent=2))
