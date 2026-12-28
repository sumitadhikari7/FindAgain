import hashlib
import json
import sqlite3
from collections.abc import Callable

import numpy as np


def passage_vectors(
    connection: sqlite3.Connection,
    cache_key: str,
    entries: list[tuple[int, str]],
    split: Callable[[str], list[str]],
    encode: Callable[[list[str]], np.ndarray],
) -> dict[int, tuple[list[str], np.ndarray]]:
    """Cache normalized float32 vectors per entry and pipeline revision."""
    result = {}
    missing = {}
    for entry_id, text in entries:
        digest = hashlib.sha256(text.encode()).hexdigest()
        row = connection.execute(
            "SELECT passages_json, vectors FROM passage_embeddings "
            "WHERE entry_id = ? AND cache_key = ? AND text_digest = ?",
            (entry_id, cache_key, digest),
        ).fetchone()
        if row:
            passages = json.loads(row[0])
            vectors = np.frombuffer(row[1], dtype="<f4").reshape(len(passages), 384)
            result[entry_id] = passages, vectors
        else:
            missing[entry_id] = (text, digest, split(text))

    if not missing:
        return result

    batch = [passage for _, _, passages in missing.values() for passage in passages]
    encoded = np.asarray(encode(batch), dtype="<f4") if batch else np.empty((0, 384), dtype="<f4")
    if encoded.shape != (len(batch), 384):
        raise ValueError("Unexpected embedding dimensions.")
    writes = []
    offset = 0
    for entry_id, (text, digest, passages) in missing.items():
        vectors = encoded[offset:offset + len(passages)]
        offset += len(passages)
        result[entry_id] = passages, vectors
        writes.append((entry_id, cache_key, digest, json.dumps(passages), vectors.tobytes(), entry_id, text))

    # An upload can be removed or reindexed while inference is running.
    # Publish only while the original row still contains the same text.
    connection.executemany("""
        INSERT INTO passage_embeddings (entry_id, cache_key, text_digest, passages_json, vectors)
        SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM extracted_text WHERE id = ? AND text = ?)
        ON CONFLICT(entry_id, cache_key) DO UPDATE SET
            text_digest = excluded.text_digest,
            passages_json = excluded.passages_json,
            vectors = excluded.vectors
    """, writes)
    return result
