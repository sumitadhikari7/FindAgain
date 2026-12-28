"""Prepare a versioned, read-only demo catalog and its model cache."""
import argparse
import fcntl
import hashlib
import shutil
from pathlib import Path

from .build_catalog import CORPUS, build


def prepare_catalog(root: Path) -> Path:
    from findagain.semantic import PASSAGE_CACHE_KEY

    # Increment the revision when extraction, schema or fixture generation changes.
    revision = hashlib.sha256(b"catalog-v1\0" + PASSAGE_CACHE_KEY.encode() + b"\0" + CORPUS.read_bytes())
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = root / revision.hexdigest()
    database = directory / "demo.sqlite3"
    marker = directory / ".ready"
    with (root / ".catalog.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if marker.is_file() and database.is_file():
            return database
        if directory.exists():
            shutil.rmtree(directory)
        build(directory, embeddings=True)
        marker.touch()
    return database


if __name__ == "__main__":
    from findagain.answer_evidence import load_verifier
    from findagain.hybrid import load_reranker

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    options = parser.parse_args()
    catalog = prepare_catalog(options.directory)
    load_reranker()
    load_verifier()
    print(f"Demo catalog and model cache ready: {catalog}", flush=True)
