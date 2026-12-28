import sqlite3
from pathlib import Path

from .extraction import ExtractedText


DEFAULT_DATABASE = Path("data/findagain.sqlite3")


def initialize_database(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = ON")
    with connection:
        connection.executescript(
            """
            BEGIN IMMEDIATE;

            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY,
                source_path TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS extracted_text (
                id INTEGER PRIMARY KEY,
                file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                page_number INTEGER,
                text TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS extracted_text_file_id ON extracted_text(file_id);

            CREATE VIRTUAL TABLE IF NOT EXISTS text_search USING fts5(
                text, content='extracted_text', content_rowid='id'
            );

            CREATE TRIGGER IF NOT EXISTS text_search_insert AFTER INSERT ON extracted_text BEGIN
                INSERT INTO text_search(rowid, text) VALUES (new.id, new.text);
            END;

            CREATE TRIGGER IF NOT EXISTS text_search_delete AFTER DELETE ON extracted_text BEGIN
                INSERT INTO text_search(text_search, rowid, text) VALUES ('delete', old.id, old.text);
            END;

            CREATE TRIGGER IF NOT EXISTS text_search_update AFTER UPDATE ON extracted_text BEGIN
                INSERT INTO text_search(text_search, rowid, text) VALUES ('delete', old.id, old.text);
                INSERT INTO text_search(rowid, text) VALUES (new.id, new.text);
            END;
            """
        )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS passage_embeddings (
                entry_id INTEGER NOT NULL REFERENCES extracted_text(id) ON DELETE CASCADE,
                cache_key TEXT NOT NULL,
                text_digest TEXT NOT NULL,
                passages_json TEXT NOT NULL,
                vectors BLOB NOT NULL,
                PRIMARY KEY (entry_id, cache_key)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS file_fingerprints (
                file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
                digest TEXT NOT NULL
            )
        """)
        # Databases from step 1 already contain text. Index those rows once.
        if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
            connection.execute("INSERT INTO text_search(text_search) VALUES ('rebuild')")
            connection.execute("PRAGMA user_version = 1")


def save_file(
    connection: sqlite3.Connection,
    path: Path,
    kind: str,
    entries: list[ExtractedText],
    *,
    digest: str | None = None,
) -> int:
    # Replace the previous extraction in one transaction so re-ingestion cannot leave partial text.
    with connection:
        file_id = connection.execute(
            """
            INSERT INTO files (source_path, name, kind) VALUES (?, ?, ?)
            ON CONFLICT(source_path) DO UPDATE SET name = excluded.name, kind = excluded.kind
            RETURNING id
            """,
            (str(path), path.name, kind),
        ).fetchone()[0]
        connection.execute("DELETE FROM extracted_text WHERE file_id = ?", (file_id,))
        connection.executemany(
            "INSERT INTO extracted_text (file_id, page_number, text) VALUES (?, ?, ?)",
            [(file_id, entry.page_number, entry.text) for entry in entries],
        )
        if digest is None:
            connection.execute("DELETE FROM file_fingerprints WHERE file_id = ?", (file_id,))
        else:
            connection.execute(
                "INSERT INTO file_fingerprints VALUES (?, ?) "
                "ON CONFLICT(file_id) DO UPDATE SET digest = excluded.digest",
                (file_id, digest),
            )
    return file_id
