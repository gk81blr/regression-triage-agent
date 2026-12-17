"""
Bug Knowledge Index — what changed in each image, per product.

Reads the shared folder  <BUGS_ROOT>/pi<image>/<product>/<bug>/codechange.*
once per document (re-read only if the file changes) and stores the changed
object names (records, fields, formulas, variables, sections, SQRs, ...).
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import config, store
from .docreader import WordReader
from .instance_log import ERROR_RE

# PeopleSoft-style object names: GPIN_TDS_RULE, TDS_ADJ_AMT, GPCAT4XM, GPPDPRUN ...
OBJECT_RE = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9]\b|\bGP[A-Z0-9]{4,}\b")
WORD_RE = re.compile(r"[a-z][a-z0-9_]{3,}")
STOPWORDS = set("""this that with from have been will into when were also only than then them they
their there which while what where after before under over about above below such each other
these those does done here more most some very used uses using added change changed changes
document code bug fix title product description objects object type name note error
global payroll image peoplesoft""".split())
# Engine names appear in every GPPDRun log, so a match on them says nothing about which bug caused it.
BACKGROUND_OBJECTS = {"GPPDPRUN", "GPPDRUN"}
# An object named on an error line is strong evidence; one only in a header/context line
# (e.g. "Process List: GPIN_REG_PL") is weak evidence.
ERROR_LINE_WEIGHT = 10
CONTEXT_LINE_WEIGHT = 3


@dataclass
class BugDoc:
    bug: str
    product: str
    image: int
    doc_path: str
    objects: list[str]
    text: str


def extract_objects(text: str) -> set[str]:
    return set(OBJECT_RE.findall(text or ""))


def keywords(text: str) -> set[str]:
    return {w for w in WORD_RE.findall((text or "").lower()) if w not in STOPWORDS}


def _find_child(parent: Path, name: str) -> Path | None:
    """Case-insensitive folder lookup (shared folder is lowercase, Excel is Title Case)."""
    if not parent.is_dir():
        return None
    target = name.strip().lower()
    for child in parent.iterdir():
        if child.is_dir() and child.name.strip().lower() == target:
            return child
    return None


def _find_doc(bug_dir: Path) -> Path | None:
    for pattern in ("codechange.doc", "codechange.docx", "codechange.*", "*.doc", "*.docx", "*.txt"):
        hits = sorted(bug_dir.glob(pattern))
        if hits:
            return hits[0]
    return None


def index_product(image: int, product: str) -> tuple[list[BugDoc], dict]:
    """Return all bug docs for (image, product), reading only new or changed documents."""
    stats = {"folder": None, "bugs": 0, "read": 0, "cached": 0, "errors": []}
    img_dir = _find_child(config.BUGS_ROOT, f"pi{image}")
    prod_dir = _find_child(img_dir, product) if img_dir else None
    if not prod_dir:
        stats["errors"].append(f"No folder for pi{image}/{product} under {config.BUGS_ROOT}")
        return [], stats
    stats["folder"] = str(prod_dir)

    docs: list[BugDoc] = []
    with store.connect() as conn, WordReader() as reader:
        cached = {r["bug"]: r for r in conn.execute(
            "SELECT * FROM bug_index WHERE image=? AND product=?", (image, product.lower()))}
        for bug_dir in sorted(p for p in prod_dir.iterdir() if p.is_dir()):
            bug = bug_dir.name
            doc_path = _find_doc(bug_dir)
            if not doc_path:
                stats["errors"].append(f"Bug {bug}: no code change document")
                continue
            mtime = doc_path.stat().st_mtime
            row = cached.get(bug)
            if row and row["doc_path"] == str(doc_path) and row["doc_mtime"] == mtime:
                text, objects = row["text"], json.loads(row["objects"])
                stats["cached"] += 1
            else:
                try:
                    text = reader.read(doc_path)
                except Exception as e:  # noqa: BLE001
                    stats["errors"].append(f"Bug {bug}: could not read {doc_path.name}: {e}")
                    continue
                objects = sorted(extract_objects(text))
                conn.execute(
                    "INSERT OR REPLACE INTO bug_index VALUES (?,?,?,?,?,?,?,?)",
                    (image, product.lower(), bug, str(doc_path), mtime, store.dumps(objects), text, store.now()))
                stats["read"] += 1
            docs.append(BugDoc(bug, product, image, str(doc_path), objects, text))
    stats["bugs"] = len(docs)
    return docs, stats


@dataclass
class Suspect:
    bug: BugDoc
    score: float
    matched_objects: list[str]
    matched_keywords: list[str]
    error_line_objects: list[str] | None = None   # subset of matched_objects seen on log ERROR lines


def rank_suspects(docs: list[BugDoc], evidence_text: str, limit: int = config.MAX_SUSPECTS) -> list[Suspect]:
    """Score each bug: object names matched on ERROR lines weigh most, objects only seen in header or
    context lines weigh less, engine names (GPPDPRUN) not at all, then shared keywords."""
    ev_objects = {o.upper() for o in extract_objects(evidence_text)} - BACKGROUND_OBJECTS
    error_objects = {o.upper() for line in (evidence_text or "").splitlines() if ERROR_RE.search(line)
                     for o in extract_objects(line)} - BACKGROUND_OBJECTS
    ev_words = keywords(evidence_text)
    ranked = []
    for d in docs:
        objs = sorted(ev_objects & {o.upper() for o in d.objects})
        strong = [o for o in objs if o in error_objects]
        words = sorted(ev_words & keywords(d.text))
        score = ERROR_LINE_WEIGHT * len(strong) + CONTEXT_LINE_WEIGHT * (len(objs) - len(strong)) + len(words)
        ranked.append(Suspect(d, score, objs, words[:10], strong))
    ranked.sort(key=lambda s: s.score, reverse=True)
    return [s for s in ranked if s.score > 0][:limit]
