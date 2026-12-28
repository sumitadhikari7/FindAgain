import sqlite3
from functools import cache
from textwrap import shorten

import numpy as np
from sentence_transformers import SentenceTransformer

from .search import SearchResult


MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


@cache
def load_model() -> SentenceTransformer:
    return SentenceTransformer(MODEL_NAME, device="cpu", cache_folder="data/models")


def split_passages(text: str, model: SentenceTransformer) -> list[str]:
    # Reserve room for the model's special tokens, then use token offsets to slice the original text.
    tokenizer = model.tokenizer
    token_limit = model.max_seq_length - tokenizer.num_special_tokens_to_add()
    offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True, verbose=False)[
        "offset_mapping"
    ]

    passages = []
    for start in range(0, len(offsets), token_limit - 32):
        end = min(start + token_limit, len(offsets))
        passages.append(text[offsets[start][0] : offsets[end - 1][1]])
        if end == len(offsets):
            break
    return passages


def semantic_search(connection: sqlite3.Connection, query: str, *, limit: int = 10) -> list[SearchResult]:
    """Rank notes, screenshots, and PDF pages by their best passage's cosine similarity."""
    if not any(character.isalnum() for character in query):
        raise ValueError("Enter at least one search word.")

    entries = connection.execute(
        """
        SELECT files.name, files.source_path, extracted_text.page_number, extracted_text.text, files.id
        FROM extracted_text
        JOIN files ON files.id = extracted_text.file_id
        ORDER BY extracted_text.id
        """
    ).fetchall()
    if not any(entry[3].strip() for entry in entries):
        return []

    model = load_model()
    passages = []
    entry_indices = []
    for index, (_, _, _, text, _) in enumerate(entries):
        for passage in split_passages(text, model):
            passages.append(passage)
            entry_indices.append(index)

    if not passages:
        return []

    query_vector = model.encode(query, normalize_embeddings=True)
    passage_vectors = model.encode(passages, normalize_embeddings=True, show_progress_bar=False)
    # With unit-length vectors, a dot product gives cosine similarity.
    scores = passage_vectors @ query_vector

    results = []
    seen = set()
    for passage_index in np.argsort(-scores, kind="stable"):
        entry_index = entry_indices[passage_index]
        if entry_index in seen:
            continue

        name, source_path, page_number, _, file_id = entries[entry_index]
        passage = passages[passage_index]
        snippet = shorten(passage, width=240, placeholder="…")
        results.append(
            SearchResult(name, source_path, page_number, snippet, float(scores[passage_index]), file_id, passage)
        )
        seen.add(entry_index)
        if len(results) == limit:
            break

    return results
