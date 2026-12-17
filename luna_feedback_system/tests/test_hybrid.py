"""Hybrid past-fix search: BM25 + RRF units, and the fused search on a real ChromaDB with fake embeddings."""

import pytest

from triage import config, hybrid, past_fixes


def test_tokenize_keeps_object_names_whole():
    assert "gpin_tds_rule" in hybrid.tokenize("Error in GPIN_TDS_RULE for payee 12")


def test_bm25_ranks_exact_object_match_first():
    docs = ["TDS amount wrong after GPIN_TDS_RULE change",
            "Leave balance rounding in absence take",
            "Payroll calculation slow for large populations"]
    scores = hybrid.BM25(docs).scores("failure on GPIN_TDS_RULE")
    assert scores.index(max(scores)) == 0
    assert scores[1] == 0 and scores[2] == 0


def test_rrf_rewards_documents_ranked_well_by_both():
    fused = hybrid.rrf([["a", "b", "c"], ["b", "a"]], k=60)
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert max(fused, key=fused.get) in ("a", "b")
    assert fused["c"] < fused["a"]


def _fake_embed(texts):
    """Deterministic 'meaning' vectors: one axis per topic word, so wording matters, object names do not."""
    topics = ["tax", "leave", "slow", "deduction"]
    return [[1.0 if t in s.lower() else 0.0 for t in topics] + [0.01] for s in texts]


@pytest.fixture
def collection(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CHROMA_DIR", tmp_path / "chroma")
    monkeypatch.setattr(config, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(past_fixes, "_embed", _fake_embed)
    col = past_fixes._collection()
    cases = {
        "pi55:x:1": "Title: Deduction wrong\nWrong deduction amount computed by GPIN_TDS_RULE",
        "pi55:x:2": "Title: Tax issue\nIncome tax not deducted for new joiners",
        "pi55:x:3": "Title: Leave\nLeave balance rounding",
    }
    col.upsert(ids=list(cases), documents=list(cases.values()), embeddings=_fake_embed(list(cases.values())),
               metadatas=[{"image": 55, "product": "x", "bug": k[-1], "title": ""} for k in cases])
    return col


def test_hybrid_finds_keyword_only_match_that_vector_search_misses(collection, monkeypatch):
    monkeypatch.setattr(config, "PAST_FIXES_MIN_SIMILARITY", 0.9)
    where = {"$and": [{"product": "x"}, {"image": {"$lt": 56}}]}
    # Query shares no topic word with case 1, only the object name.
    matches = past_fixes._hybrid_search(collection, where, "ERROR at GPIN_TDS_RULE step 3")
    bugs = {m["bug"]: m for m in matches}
    assert "1" in bugs
    assert bugs["1"]["retrieval"] == "keyword"
    assert bugs["1"]["shared_objects"] == ["GPIN_TDS_RULE"]
    assert "3" not in bugs   # unrelated: no meaning match, no shared object


def test_hybrid_keeps_semantic_match_without_shared_words(collection, monkeypatch):
    monkeypatch.setattr(config, "PAST_FIXES_MIN_SIMILARITY", 0.9)
    where = {"$and": [{"product": "x"}, {"image": {"$lt": 56}}]}
    matches = past_fixes._hybrid_search(collection, where, "tax")
    assert matches[0]["bug"] == "2"
    assert matches[0]["retrieval"] in ("semantic", "semantic+keyword")
