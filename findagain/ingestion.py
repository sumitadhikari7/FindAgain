import hashlib
import sqlite3
from pathlib import Path

from .extraction import extract_file
from .storage import save_file


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def ingest_local(connection: sqlite3.Connection, path: Path, *, force: bool = False):
    digest = file_digest(path)
    row = connection.execute(
        "SELECT id FROM files JOIN file_fingerprints ON file_id = id WHERE source_path = ? AND digest = ?",
        (str(path), digest),
    ).fetchone()
    if row and not force:
        return None

    kind, entries = extract_file(path)
    if file_digest(path) != digest:
        raise ValueError("The file changed during extraction. Run ingestion again.")
    save_file(connection, path, kind, entries, digest=digest)
    return kind, entries
