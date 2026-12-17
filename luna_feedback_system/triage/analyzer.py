"""
Root cause + fix suggestion for APPLICATION issues only.

Evidence given to the model (all masked):
  - the failure group (product, test sets, databases, test descriptions)
  - error lines from the instance log(s)
  - code change documents of the top suspect bugs from the image (ranked by bug_index)

Guardrails:
  - the model may only name bugs from the candidate list
  - log and document lines are numbered (L1, L2 … / D1, D2 …); the model cites line numbers instead of
    retyping text, and the quotes are filled in from those lines, so they are exact by construction
  - a suspect is kept only if it cites a real ERROR line of the log and a real line of its own document;
    otherwise it is dropped (listed in "dropped_suspects" with the reason)
  - "insufficient_evidence" is an allowed answer
"""

import json
import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from . import config
from .bug_index import BACKGROUND_OBJECTS, Suspect, extract_objects
from .instance_log import ERROR_RE
from .masking import mask

DOC_CHARS = 3500  # per suspect document

SYSTEM_PROMPT = """You are a senior PeopleSoft Global Payroll engineer doing root-cause analysis of \
automated test failures after a new PeopleSoft image was applied.

Context:
- GPPDRun (GPPDPRUN) is the Global Payroll COBOL calculation engine. It fails when an element, \
formula, variable, bracket, section or process list cannot be resolved.
- A code change document describes what one bug fix changed in this image.
- Personal data has been masked as <EMPLID>, <NAME>, <AMOUNT>, etc.

Rules:
- Use ONLY the evidence provided. Do not invent objects, functions or bugs.
- Only name bugs from the candidate list.
- Every line of the instance log is numbered L1, L2, … and every line of each code change document \
D1, D2, …. For each suspect give log_line: the number of the instance log ERROR line that supports it \
(e.g. "L3"), and doc_line: the number of the supporting line in THAT bug's own document (e.g. "D5"). \
The doc_line must itself name the changed object — a section heading such as "3. Solution" is not \
evidence. Do not retype the text — the lines are looked up from the numbers.
- A suspect needs an ERROR line that names an object the bug changed. A header line such as \
"Process List: …" is context, not evidence. In candidate_bugs, "objects_matched_on_error_lines" is \
strong evidence; "objects_matched_in_context_only" is weak evidence on its own.
- A run-time limit, timeout or cancellation by the scheduler is a performance or environment symptom; \
it is not evidence that a change to an element, formula, variable, bracket, section or process list \
caused the failure.
- If the evidence does not support a cause, return verdict "insufficient_evidence" with no suspects. \
You may still describe what the log shows (e.g. which variable is not resolved), but do not name a bug.
- The suggested fix must be concrete and must follow from the evidence (object names, sections, \
process lists), and say what the developer should verify.
- "similar_past_fixes_reference" contains fixes from EARLIER images for similar-looking problems. \
Use them ONLY as guidance for the suggested fix and verify steps (e.g. a pattern that was fixed before). \
Never use them as evidence for which bug caused this failure. If you used one, list its bug number in \
"past_fixes_used" and mention it in suggested_fix.
- "analyst_learnings" are root causes and fixes that ANALYSTS CONFIRMED for earlier, similar problems. Treat them as the strongest guidance for root cause patterns, suggested fix and verify steps — but the suspect bug and quotes must still come from THIS failure's evidence. If you used one, list its feedback_id in "learnings_used".
- "rejected_suspects" are bugs that analysts already ruled out for this problem. Never propose them.

Return JSON only, with this shape:
{"verdict": "likely_regression" | "possible_regression" | "insufficient_evidence",
 "suspects": [{"bug": "...", "confidence": "high"|"medium"|"low", "reason": "...",
               "log_line": "L…", "doc_line": "D…"}],
 "root_cause": "...",
 "suggested_fix": "...",
 "verify_steps": ["..."],
 "past_fixes_used": ["..."],
 "learnings_used": [0]}"""


class SuspectOut(BaseModel):
    bug: str
    confidence: Literal["high", "medium", "low"] = "low"
    reason: str = ""
    log_line: str = ""      # cited line number, e.g. "L3"
    doc_line: str = ""      # cited line number, e.g. "D5"
    log_quote: str = ""     # filled in from log_line by the guardrail (exact text)
    doc_quote: str = ""     # filled in from doc_line by the guardrail (exact text)
    quotes_verified: bool = False


class AnalysisOut(BaseModel):
    verdict: Literal["likely_regression", "possible_regression", "insufficient_evidence"]
    suspects: list[SuspectOut] = Field(default_factory=list)
    root_cause: str = ""
    suggested_fix: str = ""
    verify_steps: list[str] = Field(default_factory=list)
    past_fixes_used: list[str] = Field(default_factory=list)
    learnings_used: list[int] = Field(default_factory=list)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _quote_found(quote: str, source: str) -> bool:
    q = _squash(quote).strip(" .\"'")
    return len(q) >= 8 and q in _squash(source)


LINE_REF_RE = re.compile(r"^([LD]\d+): ?(.*)$")


def _number_lines(text: str, prefix: str, start: int = 1) -> tuple[str, int]:
    """'L1: …' / 'D1: …' numbering; empty lines dropped. Returns the text and the next free number."""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return "\n".join(f"{prefix}{start + i}: {l}" for i, l in enumerate(lines)), start + len(lines)


def _line_refs(numbered: str) -> dict[str, str]:
    """'L3: text' lines → {'L3': 'text'}."""
    return {m.group(1): m.group(2) for m in map(LINE_REF_RE.match, (numbered or "").splitlines()) if m}


def _resolve_line(ref: str, quote: str, refs: dict[str, str]) -> str | None:
    """The cited line's exact text. Falls back to a retyped quote that matches one line verbatim."""
    ref = (ref or "").strip().upper()
    if ref in refs:
        return refs[ref]
    if quote:
        for text in refs.values():
            if _quote_found(quote, text):
                return text
    return None


def _objects(text: str) -> set[str]:
    return {o.upper() for o in extract_objects(text)} - BACKGROUND_OBJECTS


def _doc_evidence_line(ref: str, refs: dict[str, str], log_text: str) -> str | None:
    """The cited document line must name an object. A heading such as '3. Solution' is not evidence:
    then the next two lines are checked for one that names an object from the cited log line."""
    text = refs.get(ref)
    if text is None or _objects(text):
        return text
    m = re.match(r"D(\d+)$", ref)
    wanted = _objects(log_text)
    for n in range(int(m.group(1)) + 1, int(m.group(1)) + 3) if m else ():
        nxt = refs.get(f"D{n}", "")
        if _objects(nxt) & wanted:
            return nxt
    return ""   # cited a heading with no supporting line after it


def build_evidence(group, image: int | None, log_excerpts: dict[str, str], suspects: list[Suspect],
                   past_fixes: list[dict] | None = None, learnings: list[dict] | None = None,
                   rejected: list[str] | None = None) -> dict:
    # number log lines L1.. across all databases, so a citation is unique
    numbered_logs, next_no = {}, 1
    for db, t in log_excerpts.items():
        numbered_logs[db], next_no = _number_lines(mask(t), "L", next_no)
    return {
        "product": group.group_value,
        "image": image,
        "error": group.errors[0] if group.errors else "",
        "failed_tests": group.count,
        "distinct_test_ids": len(group.test_ids),
        "test_sets": group.test_sets,
        "databases": group.databases,
        "sample_testcase_descriptions": [mask(d) for d in group.descriptions],
        "instance_log_excerpts": numbered_logs,
        "candidate_bugs": [
            {"bug": s.bug.bug,
             "objects_matched_on_error_lines": list(s.error_line_objects or []),
             "objects_matched_in_context_only": [o for o in s.matched_objects
                                                 if o not in (s.error_line_objects or [])],
             "code_change_document": _number_lines(mask(s.bug.text[:DOC_CHARS]), "D")[0]}
            for s in suspects
        ],
        "similar_past_fixes_reference": [
            {"bug": p["bug"], "image": p["image"], "similarity": p["similarity"], "case": p["case"]}
            for p in (past_fixes or [])
        ],
        "analyst_learnings": [
            {"feedback_id": l["feedback_id"], "confirmed_by": l["analyst"], "image": l["image"],
             "confirmed_bug": l["confirmed_bug"], "root_cause": mask(l["root_cause"]), "fix": mask(l["fix"])}
            for l in (learnings or [])
        ],
        "rejected_suspects": rejected or [],
    }


def analyse(group, image: int | None, log_excerpts: dict[str, str], suspects: list[Suspect],
            past_fixes: list[dict] | None = None, learnings: list[dict] | None = None,
            rejected: list[str] | None = None) -> dict:
    """Returns a dict saved on the group. Calls the LLM if an API key is configured."""
    evidence = build_evidence(group, image, log_excerpts, suspects, past_fixes, learnings, rejected)
    ranking = [{"bug": s.bug.bug, "score": s.score, "matched_objects": s.matched_objects} for s in suspects]
    similar = [{k: p[k] for k in ("bug", "image", "title", "similarity")} for p in (past_fixes or [])]
    base = {"ranking": ranking, "similar_past_fixes": similar, "evidence_sent": evidence,
            "model": None, "ai_used": False}

    if not suspects and not log_excerpts:
        return {**base, "verdict": "insufficient_evidence", "suspects": [],
                "root_cause": "", "suggested_fix": "",
                "note": "No instance log and no bug documents found for this product/image."}

    if not config.LLM_API_KEY:
        top = suspects[0] if suspects else None
        return {**base, "verdict": "ai_disabled", "suspects": [], "root_cause": "", "suggested_fix": "",
                "note": ("No LLM API key set — showing rule-based ranking only. "
                         + (f"Top suspect: bug {top.bug.bug} (matched {', '.join(top.matched_objects) or 'keywords only'})."
                            if top else "No suspect bug found."))}

    from openai import BadRequestError, OpenAI

    client = OpenAI(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL)
    request = dict(
        model=config.LLM_MODEL,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(evidence, ensure_ascii=False, indent=1)},
        ],
    )
    try:
        # Low temperature = more consistent answers, where the model allows it
        resp = client.chat.completions.create(temperature=0.1, **request)
    except BadRequestError as e:
        if "temperature" not in str(e):
            raise
        resp = client.chat.completions.create(**request)  # e.g. gpt-6-luna: default temperature only
    raw = resp.choices[0].message.content or "{}"
    try:
        out = AnalysisOut.model_validate_json(raw)
    except ValidationError as e:
        return {**base, "ai_used": True, "model": config.LLM_MODEL, "verdict": "insufficient_evidence",
                "suspects": [], "root_cause": "", "suggested_fix": "",
                "note": f"Model returned invalid output: {e.errors()[:2]}", "raw": raw[:2000]}

    # ── guardrails ──────────────────────────────────────────────────────────
    doc_refs = {c["bug"]: _line_refs(c["code_change_document"]) for c in evidence["candidate_bugs"]}
    log_refs: dict[str, str] = {}
    for numbered in evidence["instance_log_excerpts"].values():
        log_refs.update(_line_refs(numbered))
    kept, dropped = [], []
    for sus in out.suspects:
        if sus.bug not in doc_refs:
            dropped.append({"bug": sus.bug, "reason": "not in the candidate list"})
            continue
        log_text = _resolve_line(sus.log_line, sus.log_quote, log_refs)
        doc_text = _resolve_line(sus.doc_line, sus.doc_quote, doc_refs[sus.bug])
        if doc_text is not None:   # find its number again, then reject headings (lines without objects)
            ref = next((r for r, t in doc_refs[sus.bug].items() if t == doc_text), "")
            doc_text = _doc_evidence_line(ref, doc_refs[sus.bug], log_text or "") if ref else doc_text
        sus.log_quote, sus.doc_quote = log_text or "", doc_text or ""
        if not log_text or doc_text is None:
            dropped.append({"bug": sus.bug, "reason": "cited log or document line not found in the evidence"})
            continue
        if not doc_text:
            dropped.append({"bug": sus.bug, "reason": "cited document line is a heading that names no changed object"})
            continue
        if not ERROR_RE.search(log_text):
            dropped.append({"bug": sus.bug, "reason": f"cited log line is not an error line: {log_text[:120]}"})
            continue
        sus.quotes_verified = True
        kept.append(sus)
    # past fixes are reference only: keep just the ones we actually supplied
    supplied = {p["bug"] for p in similar}
    past_used = [b for b in out.past_fixes_used if b in supplied]
    learn_ids = {l["feedback_id"] for l in (learnings or [])}
    learnings_used = [i for i in out.learnings_used if i in learn_ids]
    kept = [s for s in kept if s.bug not in set(rejected or [])]   # never re-propose a ruled-out bug
    if not kept and out.verdict != "insufficient_evidence":
        out.verdict = "insufficient_evidence"

    usage = getattr(resp, "usage", None)
    return {**base, "ai_used": True, "model": config.LLM_MODEL,
            "tokens": {"prompt": usage.prompt_tokens, "completion": usage.completion_tokens} if usage else None,
            "verdict": out.verdict,
            "suspects": [s.model_dump() for s in kept],
            "dropped_suspects": dropped,
            "root_cause": out.root_cause,
            "suggested_fix": out.suggested_fix,
            "verify_steps": out.verify_steps,
            "past_fixes_used": past_used,
            "learnings_used": learnings_used}
