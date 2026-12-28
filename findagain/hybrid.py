import sqlite3
from dataclasses import replace
from functools import cache

from sentence_transformers import CrossEncoder
from torch.nn import Identity

from .search import SearchResult, query_terms, search_fts
from .semantic import model_cache_folder, semantic_search


COMMON_WORDS = frozenset(
    "a an and are can do does for from how i in is it of on or that the to was were what when where which who why with".split()
)
CANDIDATE_LIMIT = 30
RANK_OFFSET = 20
RERANK_LIMIT = 20
RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
# The model returns raw logits. These cutoffs are initial ranking heuristics.
MIN_RELEVANCE = -6.0
MAX_BELOW_BEST = 5.0


@cache
def load_reranker() -> CrossEncoder:
    return CrossEncoder(
        RERANKER_MODEL,
        device="cpu",
        cache_folder=model_cache_folder(),
        model_kwargs={"use_safetensors": True},
    )


def relevance_scores(query: str, passages: list[str]):
    return load_reranker().predict(
        [(query, passage) for passage in passages], activation_fn=Identity(), batch_size=8, show_progress_bar=False,
    )


def hybrid_candidates(connection: sqlite3.Connection, query: str) -> list[SearchResult]:
    terms = list(dict.fromkeys(term.lower() for term in query_terms(query)))
    terms = [term for term in terms if term not in COMMON_WORDS] or terms
    # Prefixes let a topic such as “vitamin” also match “vitamins”.
    match_query = " OR ".join(f'"{term}"*' if len(term) >= 4 else f'"{term}"' for term in terms)
    keyword_hits = search_fts(connection, match_query, limit=CANDIDATE_LIMIT, snippet_words=40)
    semantic_hits = semantic_search(connection, query, limit=CANDIDATE_LIMIT)

    results = {}
    scores = {}
    # Fuse ranks because BM25 and cosine similarity use different scales.
    for hits, weight in ((semantic_hits, 2), (keyword_hits, 1)):
        for rank, hit in enumerate(hits, start=1):
            key = (hit.file_id, hit.page_number)
            results.setdefault(key, hit)
            scores[key] = scores.get(key, 0.0) + weight / (RANK_OFFSET + rank)

    for key, hit in results.items():
        # A heading can be very similar to the query while offering little text to read.
        if hit.page_number is not None and len(hit.snippet.split()) < 6:
            scores[key] *= 0.75

    top_keys = sorted(scores, key=scores.__getitem__, reverse=True)[:RERANK_LIMIT]
    return [results[key] for key in top_keys]


def ranked_hybrid_candidates(connection: sqlite3.Connection, query: str) -> list[SearchResult]:
    candidates = hybrid_candidates(connection, query)
    if not candidates:
        return []

    scores = relevance_scores(query, [hit.passage or hit.snippet for hit in candidates])
    return sorted(
        (replace(hit, score=float(score)) for score, hit in zip(scores, candidates)),
        key=lambda hit: hit.score,
        reverse=True,
    )


def hybrid_search(connection: sqlite3.Connection, query: str) -> list[SearchResult]:
    ranked = ranked_hybrid_candidates(connection, query)
    if not ranked:
        return []
    # A result needs enough relevance on its own and must be close enough to the best match.
    cutoff = max(MIN_RELEVANCE, ranked[0].score - MAX_BELOW_BEST)
    return [hit for hit in ranked if hit.score >= cutoff][:10]
