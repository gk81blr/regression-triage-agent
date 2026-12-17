"""
Similar past fixes — vector search over OLDER images' code change documents (ChromaDB).

Why a vector DB here (and not for suspects): past problems are described in different words
and with different object names, so we search by meaning, not by exact names.

  Index:   <BUGS_ROOT>/pi<N>/<product>/<bug>/codechange.*   for every image older than the event's
           → one "case" per bug (title + problem + root cause + solution + objects)
           → masked → embedded → ChromaDB, with metadata {image, product, bug, mtime}
           Only new or changed documents are embedded (modified-time check), like bug_index.
  Search:  error + instance-log error lines + test descriptions → embed → nearest cases,
           filtered to the same product and to images older than the current one.

Results are REFERENCE material: they may shape the suggested fix, never the root-cause evidence.
"""

import re
from pathlib import Path

from . import config
from .bug_index import _find_child, _find_doc
from .docreader import WordReader
from .masking import mask

CASE_CHARS = 2500
IMAGE_DIR_RE = re.compile(r"^pi(\d+)$", re.IGNORECASE)


# ── embeddings ───────────────────────────────────────────────────────────────
def _embed(texts: list[str]) -> list[list[float]]:
    if config.EMBEDDING_PROVIDER == "local":
        from chromadb.utils import embedding_functions  # downloads a small model on first use
        return [list(map(float, v)) for v in embedding_functions.DefaultEmbeddingFunction()(texts)]
    from openai import OpenAI
    client = OpenAI(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL)
    resp = client.embeddings.create(model=config.EMBEDDING_MODEL, input=texts)
    return [d.embedding for d in resp.data]


def _collection():
    import logging

    import chromadb
    from chromadb.config import Settings

    # Telemetry is disabled, but chromadb 1.1 still calls posthog with the v5 signature; posthog 7
    # (pulled in by DeepEval) rejects the call and chromadb logs an error. Nothing is sent — silence it.
    logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)

    # anonymized_telemetry=False: no usage data leaves the machine (and avoids a posthog version clash)
    client = chromadb.PersistentClient(path=str(config.CHROMA_DIR), settings=Settings(anonymized_telemetry=False))
    model = "local" if config.EMBEDDING_PROVIDER == "local" else config.EMBEDDING_MODEL
    name = "past_fixes_" + re.sub(r"[^a-zA-Z0-9]+", "_", model).strip("_")
    # We pass our own vectors, so no embedding function is attached to the collection.
    return client.get_or_create_collection(name=name, embedding_function=None,
                                           metadata={"hnsw:space": "cosine"})


# ── turning a code change document into one searchable "case" ────────────────
def case_text(doc_text: str) -> str:
    """Title + problem + root cause + solution + objects. Falls back to the start of the document."""
    t = re.sub(r"[ \t]+", " ", doc_text)
    title = re.search(r"Title\s+(.+)", t)
    start = re.search(r"Problem Description", t, re.IGNORECASE)
    end = re.search(r"\n\s*5\.\s*Code Changes|Code Changes", t[start.end():] if start else "", re.IGNORECASE)
    if start:
        body = t[start.start(): start.end() + end.start()] if end else t[start.start():]
    else:
        body = t
    head = f"Title: {title.group(1).strip()}\n" if title else ""
    return (head + body.strip())[:CASE_CHARS]


def _title(doc_text: str) -> str:
    m = re.search(r"Title\s+(.+)", doc_text)
    return m.group(1).strip()[:150] if m else ""


# ── index ────────────────────────────────────────────────────────────────────
def ensure_indexed(product: str, below_image: int) -> dict:
    """Embed new/changed documents for this product in all images older than below_image."""
    stats = {"images": [], "embedded": 0, "cached": 0, "errors": []}
    root = config.BUGS_ROOT
    if not root.is_dir():
        stats["errors"].append(f"BUGS_ROOT not found: {root}")
        return stats
    col = _collection()
    pending: list[tuple[str, str, dict]] = []
    with WordReader() as reader:
        for img_dir in sorted(p for p in root.iterdir() if p.is_dir() and IMAGE_DIR_RE.match(p.name)):
            image = int(IMAGE_DIR_RE.match(img_dir.name).group(1))
            if image >= below_image:
                continue
            prod_dir = _find_child(img_dir, product)
            if not prod_dir:
                continue
            stats["images"].append(image)
            for bug_dir in sorted(p for p in prod_dir.iterdir() if p.is_dir()):
                doc = _find_doc(bug_dir)
                if not doc:
                    continue
                doc_id = f"pi{image}:{product.lower()}:{bug_dir.name}"
                mtime = doc.stat().st_mtime
                existing = col.get(ids=[doc_id], include=["metadatas"])
                if existing["ids"] and existing["metadatas"][0].get("mtime") == mtime:
                    stats["cached"] += 1
                    continue
                try:
                    text = reader.read(doc)
                except Exception as e:  # noqa: BLE001
                    stats["errors"].append(f"{doc_id}: {e}")
                    continue
                meta = {"image": image, "product": product.lower(), "bug": bug_dir.name,
                        "mtime": mtime, "title": _title(text), "path": str(doc)}
                pending.append((doc_id, mask(case_text(text)), meta))
    if pending:
        vectors = _embed([p[1] for p in pending])
        col.upsert(ids=[p[0] for p in pending], documents=[p[1] for p in pending],
                   metadatas=[p[2] for p in pending], embeddings=vectors)
        stats["embedded"] = len(pending)
    return stats


# ── search ───────────────────────────────────────────────────────────────────
def find_similar(image: int | None, product: str, query_text: str) -> dict:
    """Returns {"matches": [...], "stats": {...}, "note": str|None}. Never raises."""
    out = {"matches": [], "stats": {}, "note": None}
    if not config.PAST_FIXES_ENABLED:
        out["note"] = "Past-fix search disabled (PAST_FIXES_ENABLED=false)."
        return out
    if image is None:
        out["note"] = "No image number in the event name."
        return out
    if config.EMBEDDING_PROVIDER != "local" and not config.LLM_API_KEY:
        out["note"] = "No API key for embeddings — past-fix search skipped."
        return out
    try:
        out["stats"] = ensure_indexed(product, image)
        col = _collection()
        where = {"$and": [{"product": product.lower()}, {"image": {"$lt": image}}]}
        if col.count() == 0:
            out["note"] = "No older-image documents to search."
            return out
        res = col.query(query_embeddings=_embed([mask(query_text)[:6000]]),
                        n_results=config.PAST_FIXES_TOP_K, where=where,
                        include=["documents", "metadatas", "distances"])
        for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
            similarity = round(1 - dist, 3)
            if similarity >= config.PAST_FIXES_MIN_SIMILARITY:
                out["matches"].append({"bug": meta["bug"], "image": meta["image"], "title": meta.get("title", ""),
                                       "similarity": similarity, "case": doc})
        if not out["matches"]:
            out["note"] = "No sufficiently similar past fix found."
    except Exception as e:  # noqa: BLE001 — reference material must never break the triage
        out["note"] = f"Past-fix search failed: {type(e).__name__}: {e}"
    return out
