"""
AI quality evaluation for the Application root-cause analysis (DeepEval).

  python -m evals.harness                 # repeats from EVAL_REPEATS (default 3)
  python -m evals.harness --repeats 5 --cases india_tds_regression

What it does
  1. For each golden case, gather evidence exactly like the pipeline (bug index, instance log,
     ChromaDB past fixes). Analyst learnings are NOT used, so results stay comparable over time.
  2. Run the real analyzer N times (non-deterministic outputs → measure distributions, not one shot).
  3. Score every run with 5 deterministic metrics + 2 DeepEval LLM-judge metrics. The judge is itself
     non-deterministic, so each judge metric is scored EVAL_JUDGE_VOTES times (default 3) and the
     MEDIAN is used — one odd grade can no longer fail a run.
  4. Per case and metric: mean, standard deviation, min. Gate by RISK TIER:
       high   → every run must pass (min ≥ threshold) and std ≤ max_std
       medium → mean ≥ threshold and std ≤ max_std
       low    → mean ≥ threshold
  5. Classify failures: PIPELINE (evidence missing — retrieval/data problem) vs MODEL (evidence was there).
  6. Append a summary to evals/history.jsonl and compare with the previous run of the same golden-set
     version and settings → drift (metric drops > 0.10 are flagged).
Outputs: outputs/evals/<run_id>/report.md + report.json
"""

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

from triage import analyzer, bug_index, config, instance_log, past_fixes
from triage.grouping import Group

EVAL_DIR = Path(__file__).resolve().parent
GOLDEN = EVAL_DIR / "golden_cases.json"
HISTORY = EVAL_DIR / "history.jsonl"
OUT_DIR = config.BASE_DIR / "outputs" / "evals"

JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "gpt-4o-mini")
DEFAULT_REPEATS = int(os.environ.get("EVAL_REPEATS", "3"))
JUDGE_VOTES = max(1, int(os.environ.get("EVAL_JUDGE_VOTES", "3")))   # judge calls per metric per run → median

# Thresholds per metric, by risk tier (business-critical behaviour gets the strictest bar)
THRESHOLDS = {
    "high":   {"schema_compliance": 1.0, "suspect_correctness": 1.0, "quote_groundedness": 1.0,
               "refusal_behaviour": 1.0, "key_facts_coverage": 0.5,
               "root_cause_correctness": 0.6, "faithfulness": 0.7, "max_std": 0.15},
    "medium": {"schema_compliance": 1.0, "suspect_correctness": 1.0, "quote_groundedness": 0.5,
               "refusal_behaviour": 1.0, "key_facts_coverage": 0.5,
               "root_cause_correctness": 0.5, "faithfulness": 0.6, "max_std": 0.25},
    "low":    {"schema_compliance": 1.0, "suspect_correctness": 0.5, "quote_groundedness": 0.5,
               "refusal_behaviour": 0.5, "key_facts_coverage": 0.3,
               "root_cause_correctness": 0.4, "faithfulness": 0.5, "max_std": 0.35},
}
DRIFT_ALERT = 0.10


# ── evidence (same steps as the pipeline, minus analyst learnings) ───────────
def _group(case: dict) -> Group:
    return Group(group_id=f"eval:{case['id']}", fingerprint=f"eval-{case['id']}",
                 classification="Application issue", rule_id=1, pattern=case["error"],
                 normalised_error=case["error"].lower(), group_by="product", group_value=case["product"],
                 action_for_agent="", suggested_action="", count=1, errors=[case["error"]],
                 products=[case["product"]], databases=case["databases"], test_sets=case["test_sets"],
                 test_ids=["eval"], testers=[], qa_managers=[], descriptions=case["descriptions"])


def gather_evidence(case: dict) -> dict:
    problems = []
    docs, stats = bug_index.index_product(case["image"], case["product"])
    if stats.get("errors"):
        problems += stats["errors"]
    logs = {}
    if case.get("log_override"):
        logs[case["databases"][0]] = case["log_override"]
    else:
        for db in case["databases"][: config.MAX_LOGS_PER_GROUP]:
            try:
                logs[db] = instance_log.error_excerpt(instance_log.fetch(
                    instance_log.resolve_link(case["error"], db, case["product"], "eval")))
            except Exception as e:  # noqa: BLE001
                problems.append(f"instance log {db}: {e}")
    text = "\n".join([*logs.values(), *case["descriptions"], case["error"]])
    suspects = bug_index.rank_suspects(docs, text)
    similar = past_fixes.find_similar(case["image"], case["product"], text)
    return {"logs": logs, "suspects": suspects, "past_fixes": similar["matches"], "problems": problems,
            "candidate_bugs": [s.bug.bug for s in suspects]}


def _actual_output(a: dict) -> str:
    sus = "; ".join(f"bug {s['bug']} ({s['confidence']}): {s.get('reason', '')}" for s in a.get("suspects", []))
    return (f"Verdict: {a.get('verdict')}\nSuspects: {sus or 'none'}\n"
            f"Root cause: {a.get('root_cause', '')}\nSuggested fix: {a.get('suggested_fix', '')}")


def _retrieval_context(evidence_sent: dict) -> list[str]:
    ctx = [f"Instance log ({db}):\n{t}" for db, t in evidence_sent.get("instance_log_excerpts", {}).items()]
    ctx += [f"Code change document, bug {c['bug']}:\n{c['code_change_document']}"
            for c in evidence_sent.get("candidate_bugs", [])]
    ctx += [f"Past fix, bug {p['bug']} (PI{p['image']}):\n{p['case']}"
            for p in evidence_sent.get("similar_past_fixes_reference", [])]
    return ctx or ["(no evidence)"]


# ── one evaluation run ───────────────────────────────────────────────────────
def evaluate_case(case: dict, repeats: int, use_judge: bool, log=print) -> dict:
    from deepeval.test_case import LLMTestCase

    from .metrics import DETERMINISTIC, judge_metrics

    tier = THRESHOLDS[case["risk_tier"]]
    ev = gather_evidence(case)
    exp_bug = case["expect"].get("suspect")
    pipeline_issue = None
    if exp_bug and exp_bug not in ev["candidate_bugs"]:
        pipeline_issue = f"expected bug {exp_bug} not retrieved as a candidate ({ev['candidate_bugs']})"
    elif not ev["logs"]:
        pipeline_issue = "no instance log retrieved"

    runs = []
    for i in range(repeats):
        t0 = time.time()
        a = analyzer.analyse(_group(case), case["image"], ev["logs"], ev["suspects"], ev["past_fixes"])
        tc = LLMTestCase(input=f"Root-cause analysis for {case['product']} PI{case['image']}: {case['error']}",
                         actual_output=_actual_output(a), expected_output=case["expect"]["expected_output"],
                         retrieval_context=_retrieval_context(a.get("evidence_sent", {})))
        scores, reasons = {}, {}
        for m in [M(case, a, tier[M.name]) for M in DETERMINISTIC]:
            try:
                m.measure(tc)
                scores[m.name], reasons[m.name] = round(float(m.score), 3), m.reason
            except Exception as e:  # noqa: BLE001 — a broken metric must not hide the other scores
                scores[m.name], reasons[m.name] = None, f"metric error: {type(e).__name__}: {e}"
        if use_judge and a.get("ai_used"):
            votes: dict[str, list[tuple[float | None, str]]] = {}
            for _ in range(JUDGE_VOTES):
                for m in judge_metrics(JUDGE_MODEL, tier):   # fresh metric objects for each vote
                    try:
                        m.measure(tc)
                        votes.setdefault(m.name, []).append((float(m.score), m.reason))
                    except Exception as e:  # noqa: BLE001 — a broken judge must not hide the other scores
                        votes.setdefault(m.name, []).append((None, f"metric error: {type(e).__name__}: {e}"))
            for name, vs in votes.items():
                ok = [v for v in vs if v[0] is not None]
                if not ok:
                    scores[name], reasons[name] = None, vs[-1][1]
                    continue
                med = statistics.median(s for s, _ in ok)
                closest = min(ok, key=lambda v: abs(v[0] - med))     # explain with the vote nearest the median
                scores[name] = round(med, 3)
                reasons[name] = f"median of {len(ok)} judge votes {[round(s, 3) for s, _ in ok]}: {closest[1]}"
        runs.append({"run": i + 1, "seconds": round(time.time() - t0, 1), "verdict": a.get("verdict"),
                     "suspects": [s["bug"] for s in a.get("suspects", [])], "tokens": a.get("tokens"),
                     "scores": scores, "reasons": reasons,
                     # evidence log for human review of borderline cases
                     "actual_output": tc.actual_output,
                     "quotes": [{"bug": s["bug"], "log_quote": s.get("log_quote"), "doc_quote": s.get("doc_quote"),
                                 "verified": s.get("quotes_verified")} for s in a.get("suspects", [])]})
        log(f"   run {i + 1}/{repeats}: verdict={a.get('verdict')} suspects={runs[-1]['suspects']} "
            + " ".join(f"{k}={v}" for k, v in scores.items()))

    stats, failures = {}, []
    for name in runs[0]["scores"]:
        vals = [r["scores"][name] for r in runs if r["scores"].get(name) is not None]
        if not vals:
            stats[name] = {"mean": None, "std": None, "min": None, "threshold": tier.get(name), "passed": False}
            failures.append(f"{name}: metric could not be computed")
            continue
        mean, std, low = statistics.mean(vals), (statistics.pstdev(vals) if len(vals) > 1 else 0.0), min(vals)
        thr = tier[name]
        if case["risk_tier"] == "high":
            ok = low >= thr and std <= tier["max_std"]
        elif case["risk_tier"] == "medium":
            ok = mean >= thr and std <= tier["max_std"]
        else:
            ok = mean >= thr
        stats[name] = {"mean": round(mean, 3), "std": round(std, 3), "min": round(low, 3), "threshold": thr, "passed": ok}
        if not ok:
            failures.append(f"{name}: mean {mean:.2f} / min {low:.2f} / std {std:.2f} vs threshold {thr}")

    top = [r["suspects"][0] if r["suspects"] else "none" for r in runs]
    consistency = max(top.count(x) for x in set(top)) / len(top)
    failure_type = None
    if failures:
        failure_type = "pipeline" if pipeline_issue else "model"
    tokens = [r["tokens"]["prompt"] + r["tokens"]["completion"] for r in runs if r.get("tokens")]
    return {"id": case["id"], "risk_tier": case["risk_tier"], "scenario": case["scenario"],
            "passed": not failures, "failure_type": failure_type, "pipeline_issue": pipeline_issue,
            "failures": failures, "top_suspect_consistency": round(consistency, 3),
            "avg_tokens_per_analysis": round(statistics.mean(tokens)) if tokens else None,
            "candidate_bugs": ev["candidate_bugs"], "evidence_problems": ev["problems"],
            "metrics": stats, "runs": runs}


# ── history and drift ────────────────────────────────────────────────────────
def _drift(summary: dict) -> list[dict]:
    if not HISTORY.exists():
        return []
    prev = None
    for line in HISTORY.read_text(encoding="utf-8").splitlines():
        try:
            h = json.loads(line)
        except ValueError:
            continue
        if h.get("golden_version") == summary["golden_version"] and h["run_id"] != summary["run_id"]:
            prev = h
    if not prev:
        return []
    alerts = []
    for cid, metrics in summary["case_means"].items():
        for name, mean in metrics.items():
            before = prev.get("case_means", {}).get(cid, {}).get(name)
            if mean is not None and before is not None and before - mean > DRIFT_ALERT:
                alerts.append({"case": cid, "metric": name, "before": before, "now": mean,
                               "previous_run": prev["run_id"], "previous_model": prev["model"],
                               "previous_prompt": prev["prompt_hash"]})
    return alerts


def run(repeats: int = DEFAULT_REPEATS, case_ids: list[str] | None = None, use_judge: bool = True,
        log=print) -> dict:
    if not config.LLM_API_KEY:
        raise SystemExit("No LLM API key configured — evaluation needs the model.")
    os.environ.setdefault("OPENAI_API_KEY", config.LLM_API_KEY)   # DeepEval's judge reads this
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    cases = [c for c in golden["cases"] if not case_ids or c["id"] in case_ids]
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    log(f"Evaluation {run_id}: {len(cases)} case(s) × {repeats} run(s) · model {config.LLM_MODEL} · "
        f"judge {JUDGE_MODEL + f' ×{JUDGE_VOTES} (median)' if use_judge else 'off'} · {golden['version']}")
    results = []
    for c in cases:
        log(f"\n▶ {c['id']} [{c['risk_tier']} risk] — {c['scenario']}")
        results.append(evaluate_case(c, repeats, use_judge, log))

    summary = {
        "run_id": run_id, "at": datetime.now().isoformat(timespec="seconds"),
        "golden_version": golden["version"], "model": config.LLM_MODEL,
        "judge_model": JUDGE_MODEL if use_judge else None, "repeats": repeats,
        "judge_votes": JUDGE_VOTES if use_judge else None,
        "prompt_hash": hashlib.sha1(analyzer.SYSTEM_PROMPT.encode()).hexdigest()[:10],
        "cases_run": [r["id"] for r in results],
        "passed": all(r["passed"] for r in results),
        "pass_rate": round(sum(r["passed"] for r in results) / len(results), 3) if results else 0,
        "model_failures": [r["id"] for r in results if r["failure_type"] == "model"],
        "pipeline_failures": [r["id"] for r in results if r["failure_type"] == "pipeline"],
        "case_means": {r["id"]: {k: v["mean"] for k, v in r["metrics"].items()} for r in results},
    }
    summary["drift_alerts"] = _drift(summary)
    with HISTORY.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(summary) + "\n")
    out = OUT_DIR / run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps({"summary": summary, "cases": results}, indent=2), encoding="utf-8")
    (out / "report.md").write_text(_markdown(summary, results), encoding="utf-8")
    summary["output_dir"] = str(out)
    return {"summary": summary, "cases": results}


def _markdown(s: dict, results: list[dict]) -> str:
    md = [f"# AI evaluation {s['run_id']}", "",
          f"Golden set **{s['golden_version']}** · model **{s['model']}** · judge {s['judge_model']}"
          f"{' ×' + str(s['judge_votes']) + ' (median)' if s.get('judge_votes') else ''} · "
          f"{s['repeats']} runs per case · prompt `{s['prompt_hash']}`", "",
          f"**Gate: {'PASS' if s['passed'] else 'FAIL'}** · case pass rate {s['pass_rate']:.0%} · "
          f"model failures: {s['model_failures'] or 'none'} · pipeline failures: {s['pipeline_failures'] or 'none'}", ""]
    if s["drift_alerts"]:
        md += ["## Drift alerts", "", "| Case | Metric | Before | Now |", "|---|---|---|---|"]
        md += [f"| {d['case']} | {d['metric']} | {d['before']} | {d['now']} |" for d in s["drift_alerts"]]
        md.append("")
    for r in results:
        md += [f"## {r['id']} — {'PASS' if r['passed'] else 'FAIL'} ({r['risk_tier']} risk)", "", r["scenario"], "",
               f"Top-suspect consistency {r['top_suspect_consistency']:.0%} · candidates {r['candidate_bugs']} · "
               f"~{r['avg_tokens_per_analysis']} tokens/analysis", "",
               "| Metric | Mean | Std | Min | Threshold | Pass |", "|---|---|---|---|---|---|"]
        for k, v in r["metrics"].items():
            md.append(f"| {k} | {v['mean']} | {v['std']} | {v['min']} | {v['threshold']} | {'✅' if v['passed'] else '❌'} |")
        if r["failures"]:
            md += ["", f"**{r['failure_type']} failure:** " + "; ".join(r["failures"])]
            if r["pipeline_issue"]:
                md.append(f"Pipeline issue: {r['pipeline_issue']}")
        md.append("")
    return "\n".join(md)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Evaluate root-cause analysis quality with DeepEval.")
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    p.add_argument("--cases", nargs="*", help="case ids to run (default: all)")
    p.add_argument("--no-judge", action="store_true", help="deterministic metrics only (cheaper)")
    a = p.parse_args(argv)
    res = run(a.repeats, a.cases, not a.no_judge)
    s = res["summary"]
    print(f"\nGATE: {'PASS' if s['passed'] else 'FAIL'}  ·  pass rate {s['pass_rate']:.0%}  ·  "
          f"model failures {s['model_failures']}  ·  pipeline failures {s['pipeline_failures']}  ·  "
          f"drift alerts {len(s['drift_alerts'])}\nReport: {s['output_dir']}")
    return 0 if s["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
