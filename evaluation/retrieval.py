import argparse
import json
import math
import platform
import resource
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from statistics import mean
from time import perf_counter

from demo.build_catalog import build
from findagain.hybrid import hybrid_candidates, hybrid_search, load_reranker
from findagain.search import keyword_search, resolve_identifiers
from findagain.semantic import index_passages, semantic_search


QUERY_FILE = Path(__file__).with_name("queries.jsonl")
METHODS = {
    "bm25": keyword_search,
    "semantic": semantic_search,
    "hybrid_rrf": lambda db, q: hybrid_candidates(db, q)[:10],
    "hybrid_reranked": hybrid_search,
}


def load_queries(split):
    return [item for line in QUERY_FILE.read_text().splitlines()
            if (item := json.loads(line))["split"] == split]


def percentiles(values):
    values = sorted(values)
    return {f"p{p}_ms": round(values[math.ceil(len(values) * p / 100) - 1], 2) for p in (50, 95)}


def metrics(relevant, results):
    gains = [int(key in relevant) for key in results[:10]]
    dcg = sum(gain / math.log2(rank + 2) for rank, gain in enumerate(gains))
    ideal = sum(1 / math.log2(rank + 2) for rank in range(min(len(relevant), 10)))
    return {
        **{f"recall@{k}": sum(gains[:k]) / len(relevant) for k in (1, 5, 10)},
        "mrr@10": next((1 / (rank + 1) for rank, gain in enumerate(gains) if gain), 0),
        "ndcg@10": dcg / ideal,
        "precision@5": sum(gains[:5]) / 5,
    }


def run(split):
    queries = load_queries(split)
    with tempfile.TemporaryDirectory(prefix="findagain-retrieval-") as directory:
        start = perf_counter()
        catalog = build(Path(directory))
        ingest = perf_counter() - start
        with closing(sqlite3.connect(catalog)) as db:
            sample = next(item["query"] for item in queries if item["relevant"])
            start = perf_counter()
            keyword_search(db, sample)
            first_bm25 = perf_counter() - start
            start = perf_counter()
            index_passages(db, db.execute("SELECT id, text FROM extracted_text ORDER BY id").fetchall())
            cold_embeddings = perf_counter() - start
            start = perf_counter()
            semantic_search(db, sample)
            first_cached = perf_counter() - start
            start = perf_counter()
            load_reranker()
            reranker_load = perf_counter() - start
            output = {}
            for name, method in METHODS.items():
                times, scores, per_query = [], [], []
                for item in queries:
                    start = perf_counter()
                    q, _ = resolve_identifiers(db, item["query"])
                    hits = [(hit.name, hit.page_number) for hit in method(db, q)]
                    times.append((perf_counter() - start) * 1000)
                    relevant = {tuple(key) for key in item["relevant"]}
                    if relevant:
                        scores.append(metrics(relevant, hits))
                    per_query.append({"id": item["id"], "hits": hits, "ms": round(times[-1], 2)})
                empty = [row for row, item in zip(per_query, queries) if not item["relevant"]]
                output[name] = {
                    **{key: round(mean(score[key] for score in scores), 4) for key in scores[0]},
                    **percentiles(times),
                    "empty_on_negative": round(mean(not row["hits"] for row in empty), 4),
                    "process_peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
                    "queries": per_query,
                }
            return {
                "platform": platform.platform(), "machine": platform.machine(),
                "processor": platform.processor(), "split": split, "queries": len(queries),
                "answerable": sum(bool(item["relevant"]) for item in queries),
                "extraction_and_index_s": round(ingest, 3), "cold_model_and_embedding_index_s": round(cold_embeddings, 3),
                "first_bm25_ms": round(first_bm25 * 1000, 2), "first_cached_semantic_ms": round(first_cached * 1000, 2),
                "reranker_load_s": round(reranker_load, 3), "catalog_bytes": catalog.stat().st_size, "methods": output,
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("tune", "test"), default="test")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.split), indent=2) + "\n")
