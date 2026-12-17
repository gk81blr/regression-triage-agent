"""
Similar past fixes — vector search over OLDER images' code change documents (ChromaDB).

Why a vector DB here (and not for suspects): past problems are described in different words
and with different object names, so we search by meaning, not by exact names.

  Index:   <BUGS_ROOT>/pi<N>/<product>/<bug>/codechange.*   for every image older than the event's
           → one "case" per bug (title + problem + root cause + solution + objects)
           → masked → embedded → ChromaDB, with metadata {image, product, bug, mtime}
           Only new or changed documents are embedded (modified-time check), like bug_index.
  Search:  error + instance-log error lines + test descriptions, filtered to the same product and
           to images older than the current one. Hybrid by default (PAST_FIXES_HYBRID): vector
           ranking + BM25 keyword ranking, fused with Reciprocal Rank Fusion (see hybrid.py).

Results are REFERENCE material: they may shape the suggested fix, never the root-cause evidence.
"""

import re
from pathlib import Path

from . import config, hybrid
from .bug_index import _find_child, _find_doc, extract_objects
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
        query = mask(query_text)[:6000]
        if config.PAST_FIXES_HYBRID:
            out["matches"] = _hybrid_search(col, where, query)
        else:
            res = col.query(query_embeddings=_embed([query]),
                            n_results=config.PAST_FIXES_TOP_K, where=where,
                            include=["documents", "metadatas", "distances"])
            for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
                similarity = round(1 - dist, 3)
                if similarity >= config.PAST_FIXES_MIN_SIMILARITY:
                    out["matches"].append({"bug": meta["bug"], "image": meta["image"], "title": meta.get("title", ""),
                                           "similarity": similarity, "case": doc, "retrieval": "semantic"})
        if not out["matches"]:
            out["note"] = "No sufficiently similar past fix found."
    except Exception as e:  # noqa: BLE001 — reference material must never break the triage
        out["note"] = f"Past-fix search failed: {type(e).__name__}: {e}"
    return out


def _hybrid_search(col, where: dict, query: str) -> list[dict]:
    """Semantic ranking + BM25 ranking over the same filtered cases, fused with RRF.

    A case is kept if its vector similarity clears PAST_FIXES_MIN_SIMILARITY, or if BM25 ranks it
    on a shared object name (e.g. GPIN_TDS_RULE): an exact object match is strong evidence even
    when the wording differs. Common words alone never let a case through.
    """
    pool = col.get(where=where, include=["documents", "metadatas"])
    if not pool["ids"]:
        return []
    docs = dict(zip(pool["ids"], pool["documents"]))
    metas = dict(zip(pool["ids"], pool["metadatas"]))

    # 1) semantic: rank every candidate by cosine similarity
    res = col.query(query_embeddings=_embed([query]), n_results=len(pool["ids"]), where=where,
                    include=["distances"])
    similarity = {i: round(1 - d, 3) for i, d in zip(res["ids"][0], res["distances"][0])}
    semantic_rank = sorted(similarity, key=similarity.get, reverse=True)

    # 2) keyword: BM25 over the same cases
    ids = list(docs)
    bm25_scores = dict(zip(ids, hybrid.BM25([docs[i] for i in ids]).scores(query)))
    keyword_rank = [i for i in sorted(ids, key=bm25_scores.get, reverse=True) if bm25_scores[i] > 0]

    # 3) fuse by rank position
    fused = hybrid.rrf([semantic_rank, keyword_rank], k=config.RRF_K)

    query_objects = {o.upper() for o in extract_objects(query)}
    matches = []
    for doc_id in sorted(fused, key=fused.get, reverse=True):
        sim = similarity.get(doc_id, 0.0)
        shared = sorted(query_objects & {o.upper() for o in extract_objects(docs[doc_id])})
        semantic_ok = sim >= config.PAST_FIXES_MIN_SIMILARITY
        keyword_ok = bool(shared) and doc_id in keyword_rank
        if not (semantic_ok or keyword_ok):
            continue
        meta = metas[doc_id]
        matches.append({"bug": meta["bug"], "image": meta["image"], "title": meta.get("title", ""),
                        "similarity": sim, "bm25": round(bm25_scores[doc_id], 3), "rrf": round(fused[doc_id], 4),
                        "shared_objects": shared[:10],
                        "retrieval": "semantic+keyword" if semantic_ok and keyword_ok
                        else ("semantic" if semantic_ok else "keyword"),
                        "case": docs[doc_id]})
        if len(matches) >= config.PAST_FIXES_TOP_K:
            break
    return matches
