"""
Learning from analysts — consulted BEFORE any LLM call.

Analysts record, per problem (fingerprint):
  - whether the AI was correct / partly right / wrong
  - the confirmed bug, actual root cause and fix
  - a different classification, if the rules got it wrong

The pipeline then uses that history:
  1. same problem, root cause confirmed     → reuse it, no LLM call
  2. same problem, AI suspect marked wrong  → exclude that bug from the candidates
  3. same problem, reclassified             → apply the analyst's classification
  4. similar problems solved before         → top analyst learnings go into the prompt
  5. repeated reclassifications             → suggested new rules in the report
"""

import re
from collections import Counter

from . import store
from .bug_index import extract_objects, keywords

VERDICTS = ("correct", "partly", "wrong")
CLASSIFICATIONS = ("Application issue", "Environment issue", "Testware issue")
MAX_LEARNINGS = 3


def record(fb: dict) -> dict:
    analyst = (fb.get("analyst") or "").strip()
    if not analyst:
        raise ValueError("Enter your name.")
    if not fb.get("fingerprint"):
        raise ValueError("fingerprint is required.")
    verdict = (fb.get("ai_verdict") or "").strip().lower()
    if verdict and verdict not in VERDICTS:
        raise ValueError(f"ai_verdict must be one of {VERDICTS}.")
    reclass = (fb.get("reclassify_to") or "").strip()
    if reclass and reclass not in CLASSIFICATIONS:
        raise ValueError(f"reclassify_to must be one of {CLASSIFICATIONS}.")
    if verdict in ("partly", "wrong") and not (fb.get("root_cause") or "").strip() and not fb.get("note"):
        raise ValueError("When the AI was not fully right, add the actual root cause or a note.")
    if not verdict and not reclass:
        raise ValueError("Nothing to save: give a verdict on the AI analysis or a new classification.")
    with store.connect() as conn:
        cur = conn.execute(
            "INSERT INTO analyst_feedback (created_at, event, image, fingerprint, product, classification, error, "
            "ai_verdict, ai_suspect, confirmed_bug, root_cause, fix, reclassify_to, analyst, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (store.now(), fb.get("event", ""), fb.get("image"), fb["fingerprint"], fb.get("product", ""),
             fb.get("classification", ""), fb.get("error", ""), verdict, fb.get("ai_suspect", ""),
             (fb.get("confirmed_bug") or "").strip(), (fb.get("root_cause") or "").strip(),
             (fb.get("fix") or "").strip(), reclass, analyst, (fb.get("note") or "").strip()))
        row = conn.execute("SELECT * FROM analyst_feedback WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def list_feedback(fingerprint: str | None = None, limit: int = 200) -> list[dict]:
    with store.connect() as conn:
        q, args = "SELECT * FROM analyst_feedback", []
        if fingerprint:
            q, args = q + " WHERE fingerprint = ?", [fingerprint]
        return [dict(r) for r in conn.execute(q + " ORDER BY id DESC LIMIT ?", args + [limit])]


def history(fingerprint: str) -> dict:
    """What analysts decided about THIS problem in earlier runs (latest decision wins)."""
    rows = list_feedback(fingerprint)
    verdict_rows = [r for r in rows if r["ai_verdict"]]
    latest = verdict_rows[0] if verdict_rows else None
    reclass = next((r for r in rows if r["reclassify_to"]), None)
    rejected = sorted({r["ai_suspect"] for r in rows
                       if r["ai_verdict"] == "wrong" and r["ai_suspect"] and r["ai_suspect"] != r["confirmed_bug"]})
    confirmed = None
    if latest and (latest["ai_verdict"] == "correct" or latest["root_cause"]):
        confirmed = latest
    return {"entries": rows[:10], "confirmed": confirmed, "reclassify": reclass, "rejected_suspects": rejected}


def similar_cases(product: str, evidence_text: str, normalised_error: str, exclude_fingerprint: str) -> list[dict]:
    """Analyst-confirmed cases from OTHER problems (other images, earlier fingerprints) of the same product."""
    ev_objects = {o.upper() for o in extract_objects(evidence_text)}
    ev_words = keywords(evidence_text)
    with store.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM analyst_feedback WHERE root_cause <> '' AND fingerprint <> ? AND lower(product) = lower(?) "
            "ORDER BY id DESC", (exclude_fingerprint, product))]
    seen, scored = set(), []
    for r in rows:
        if r["fingerprint"] in seen:          # latest decision per problem only
            continue
        seen.add(r["fingerprint"])
        text = " ".join([r["root_cause"], r["fix"], r["note"], r["error"]])
        objs = sorted(ev_objects & {o.upper() for o in extract_objects(text)})
        words = ev_words & keywords(text)
        same_error = _norm(r["error"]) == normalised_error
        score = 10 * len(objs) + 5 * same_error + min(len(words), 10)
        if score >= 5:
            scored.append({"score": score, "matched_objects": objs, "same_error": same_error,
                           "event": r["event"], "image": r["image"], "analyst": r["analyst"],
                           "ai_verdict": r["ai_verdict"], "confirmed_bug": r["confirmed_bug"],
                           "root_cause": r["root_cause"], "fix": r["fix"], "feedback_id": r["id"]})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:MAX_LEARNINGS]


def _norm(text: str) -> str:
    from .grouping import normalise_error
    return normalise_error(text or "")


def rule_suggestions() -> list[dict]:
    """Error patterns analysts reclassified; repeated ones are candidates for rules.xlsx."""
    with store.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT error, classification, reclassify_to FROM analyst_feedback WHERE reclassify_to <> ''")]
    counts = Counter((_norm(r["error"]), r["classification"], r["reclassify_to"]) for r in rows)
    examples = {(_norm(r["error"]), r["classification"], r["reclassify_to"]): r["error"] for r in rows}
    return [{"error_example": examples[k], "from": k[1], "to": k[2], "times": n,
             "suggestion": f"Add a rule: '{examples[k][:60]}' → {k[2]}" + (" (seen repeatedly)" if n > 1 else "")}
            for k, n in counts.most_common()]


def cleanup_image(conn, image: int) -> int:
    """Feedback is knowledge: it is KEPT across images (learnings). Only used if you choose to purge."""
    return conn.execute("DELETE FROM analyst_feedback WHERE image = ?", (image,)).rowcount


def objects_in(text: str) -> list[str]:
    return sorted({o for o in re.findall(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9]\b", text or "")})
