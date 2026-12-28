import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from time import perf_counter

from demo.build_catalog import build
from findagain.semantic import load_model, semantic_search

from .retrieval import percentiles


def run():
    query = "Where do I return borrowed gear?"
    with tempfile.TemporaryDirectory(prefix="findagain-cache-") as directory:
        catalog = build(Path(directory))
        start = perf_counter()
        load_model()
        model_load_ms = (perf_counter() - start) * 1000
        timings = {"cache_miss_with_write": [], "persistent_cache_hit": []}
        results = None
        for _ in range(15):
            for mode, samples in timings.items():
                # Each query uses a fresh connection. Both modes reuse the same loaded model.
                with closing(sqlite3.connect(catalog)) as db:
                    if mode == "cache_miss_with_write":
                        with db:
                            db.execute("DELETE FROM passage_embeddings")
                    start = perf_counter()
                    hits = semantic_search(db, query)
                    samples.append((perf_counter() - start) * 1000)
                    ranked = [(hit.file_id, hit.page_number, hit.score) for hit in hits]
                    if results is not None and ranked != results:
                        raise RuntimeError("Embeddings changed the ranking between cache runs.")
                    results = ranked

        with closing(sqlite3.connect(catalog)) as db:
            entries, bytes_used = db.execute(
                "SELECT COUNT(*), SUM(length(vectors)) FROM passage_embeddings",
            ).fetchone()
        return {
            "cache_entries": entries,
            "vector_blob_bytes": bytes_used,
            "model_load_ms": round(model_load_ms, 2),
            "samples": {mode: len(values) for mode, values in timings.items()},
            "timings": {mode: percentiles(values) for mode, values in timings.items()},
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(), indent=2) + "\n")
