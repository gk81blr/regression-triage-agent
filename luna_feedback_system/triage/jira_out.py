"""
Build one Jira per failure group and publish it (dry-run by default: JIRA_DRY_RUN=true).

  Application → Bug, with suspect bug, root cause and suggested fix
  Environment → Task, per database
  Testware    → Task, per test set, with the rules sheet's suggested action
  Unclassified→ no Jira; listed in the report so QA can add a rule
"""

import httpx

from . import config
from .rules import is_application

MAX_LISTED_TESTS = 25


def _priority(group) -> str:
    cls = group.classification.lower()
    if cls.startswith("application"):
        return "Critical" if group.analysis.get("verdict") == "likely_regression" else "High"
    if cls.startswith("environment"):
        return "High" if group.count >= 500 else "Medium"
    if group.healing and all(h["status"] == "already_approved" for h in group.healing):
        return "Low"   # a person already approved the fix; the Jira is a record
    return "Medium"


PENDING = ("proposed", "already_pending")


def _issue_type(group) -> str:
    return "Bug" if is_application(group.classification) else "Task"


def _summary(group, event) -> str:
    cls = group.classification.replace(" issue", "")
    scope = group.group_value
    text = f"[{cls}] {scope}: {group.errors[0] if group.errors else group.normalised_error}"
    if group.healing and all(h["status"] == "already_approved" for h in group.healing):
        text = "[Fix approved] " + text
    elif any(h["status"] in PENDING for h in group.healing):
        text = "[Fix proposed] " + text
    suspects = group.analysis.get("suspects") or []
    if suspects:
        text += f" — suspect bug {suspects[0]['bug']}"
    elif group.analysis.get("ranking"):
        text += f" — top suspect bug {group.analysis['ranking'][0]['bug']}"
    return f"{text} ({event.name})"[:255]


def _description(group, event) -> str:
    tests = group.test_ids[:MAX_LISTED_TESTS]
    more = f" (+{len(group.test_ids) - len(tests)} more)" if len(group.test_ids) > len(tests) else ""
    lines = [
        f"Event: {event.name}   Image: {event.image}   Classification: {group.classification}",
        f"Grouped by {group.group_by}: {group.group_value}",
        f"Failures: {group.count} rows, {len(group.test_ids)} distinct tests",
        f"Error: {' | '.join(group.errors)}",
        f"Products: {', '.join(group.products)}",
        f"Databases: {', '.join(group.databases)}",
        f"Test sets: {', '.join(group.test_sets)}",
        f"Test ids: {', '.join(tests)}{more}",
        f"Testers: {', '.join(group.testers)}   QA managers: {', '.join(group.qa_managers)}",
        "",
        f"Action: {group.action_for_agent}",
        f"Suggested action: {group.suggested_action}",
    ]
    if group.reclassified:
        r = group.reclassified
        lines += ["", f"Classification: {r['to']} — set by analyst {r['by']} in {r['event']} "
                      f"(rules said {r['from']}){'. ' + r['note'] if r.get('note') else ''}"]
    a0 = group.analysis or {}
    if a0.get("verdict") == "analyst_confirmed":
        lines += ["", "── Root cause confirmed earlier by an analyst (no AI call this run) ──"]
    for l in a0.get("learnings", []):
        used = " [used]" if l["feedback_id"] in a0.get("learnings_used", []) else ""
        lines.append(f"Analyst learning #{l['feedback_id']} ({l['analyst']}, PI{l['image']}){used}: {l['root_cause']}")
    if group.healing:
        lines += ["", "── Self-healing (object not found) — human review required ──"]
        for h in group.healing:
            if h["status"] in PENDING:
                scripts = ", ".join(h.get("scripts", [])) or "-"
                lines.append(f"FIX PROPOSED #{h['proposal_id']} (pending review): {h['old_id']} → {h['new_id']} "
                             f"(page {h['page']}, element '{h['element']}', score {h.get('score')}). "
                             f"Scripts affected: {scripts}. Approve or reject on the triage page.")
            elif h["status"] == "already_approved":
                lines.append(f"FIX APPROVED earlier #{h['proposal_id']}: {h['old_id']} → {h['new_id']}. "
                             f"Rerun the test with the updated script.")
            else:
                lines.append(f"NEEDS INVESTIGATION {h['old_id']}: {h['status']} — {h.get('reason', '')}")
    a = group.analysis
    if a:
        lines += ["", "── Root-cause analysis (AI-generated — verify before acting) ──"]
        if a.get("note"):
            lines.append(f"Note: {a['note']}")
        lines.append(f"Verdict: {a.get('verdict')}")
        for s in a.get("suspects", []):
            flag = "" if s.get("quotes_verified") else "  [quotes not verified]"
            lines += [f"Suspect bug {s['bug']} — confidence {s['confidence']}{flag}",
                      f"  Reason: {s.get('reason', '')}",
                      f"  Log: \"{s.get('log_quote', '')}\"",
                      f"  Code change doc: \"{s.get('doc_quote', '')}\""]
        if a.get("root_cause"):
            lines += ["", f"Root cause: {a['root_cause']}"]
        if a.get("suggested_fix"):
            lines += [f"Suggested fix: {a['suggested_fix']}"]
        for step in a.get("verify_steps", []):
            lines.append(f"  - Verify: {step}")
        if a.get("ranking"):
            ranked = ", ".join(f"{r['bug']} (score {r['score']})" for r in a["ranking"])
            lines += ["", f"Bugs in image {event.image} ranked by evidence: {ranked}"]
        if a.get("similar_past_fixes"):
            lines += ["", "Similar past fixes (earlier images — reference only):"]
            for p in a["similar_past_fixes"]:
                used = "  [used in suggested fix]" if p["bug"] in a.get("past_fixes_used", []) else ""
                lines.append(f"  - Bug {p['bug']} (PI{p['image']}, similarity {p['similarity']}): {p['title']}{used}")
    return "\n".join(lines)


def build_ticket(group, event) -> dict | None:
    if group.classification == "Unclassified":
        return None
    labels = [event.name, f"PI{event.image}" if event.image else "",
              group.classification.split()[0].lower(), "auto-triage"]
    return {
        "fingerprint": group.fingerprint,
        "classification": group.classification,
        "product": ", ".join(group.products),
        "error": group.errors[0] if group.errors else group.normalised_error,
        "reclassified": group.reclassified,
        "issue_type": _issue_type(group),
        "priority": _priority(group),
        "summary": _summary(group, event),
        "description": _description(group, event),
        "labels": [l for l in labels if l],
        # Jira needs account IDs to assign; names are kept as hints for now
        "assignee_hint": "Dev team" if is_application(group.classification)
                         else ("Infra team" if group.classification.lower().startswith("environment")
                               else ", ".join(group.testers)),
        "watchers_hint": group.qa_managers,
    }


# ── publishing ──────────────────────────────────────────────────────────────
def _adf(text: str) -> dict:
    return {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]} if line else {"type": "paragraph"}
        for line in text.splitlines()]}


def _auth():
    return (config.JIRA_EMAIL, config.JIRA_API_TOKEN)


def create_issue(ticket: dict) -> str:
    """Create a real Jira issue. Only called when JIRA_DRY_RUN=false. (Untested against a live Jira.)"""
    priority_map = {"Critical": "Highest", "High": "High", "Medium": "Medium", "Low": "Low"}
    payload = {"fields": {
        "project": {"key": config.JIRA_PROJECT_KEY},
        "summary": ticket["summary"],
        "issuetype": {"name": ticket["issue_type"]},
        "priority": {"name": priority_map.get(ticket["priority"], "Medium")},
        "labels": [l.replace(" ", "_") for l in ticket["labels"]],
        "description": _adf(ticket["description"]),
    }}
    r = httpx.post(f"{config.JIRA_BASE_URL}/rest/api/3/issue", json=payload, auth=_auth(), timeout=20)
    r.raise_for_status()
    return r.json()["key"]


def comment_issue(key: str, text: str) -> None:
    r = httpx.post(f"{config.JIRA_BASE_URL}/rest/api/3/issue/{key}/comment",
                   json={"body": _adf(text)}, auth=_auth(), timeout=20)
    r.raise_for_status()
