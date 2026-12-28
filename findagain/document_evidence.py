import re
import sqlite3
from functools import lru_cache

from .search import SearchResult


PAGE_SCAN_LIMIT = 28
MAX_SOURCE_DOCUMENTS = 2


def _section_title(text: str) -> bool:
    return "\n" not in text and 1 <= len(text.split()) <= 12 and not text.endswith((".", "!", "?", ":"))


@lru_cache(maxsize=2)
def _document_passages(pages: tuple[tuple[int, str], ...]):
    from .semantic import load_model, split_passages

    model = load_model()
    passages = []
    section = ""
    section_page = 0
    for page, raw in pages:
        text = raw.strip()
        if not text:
            continue
        if _section_title(text):
            section = text
            section_page = page
            continue

        for passage in split_passages(text, model):
            page_section = section if page - section_page <= 12 else ""
            label = f"Section: {page_section}\n" if page_section else ""
            passages.append((page, passage, page_section, label + passage))

    if not passages:
        return (), None
    vectors = model.encode([context for _, _, _, context in passages], normalize_embeddings=True, show_progress_bar=False)
    return tuple(passages), vectors


def scan_documents(connection: sqlite3.Connection, question: str, hits: list[SearchResult]) -> list[SearchResult]:
    """Find relevant passages anywhere in the most relevant PDFs."""
    import numpy as np

    from .hybrid import MIN_RELEVANCE, relevance_scores
    from .semantic import load_model

    anchors = {}
    for hit in hits:
        if hit.page_number is not None:
            anchors.setdefault(hit.file_id, hit)
        if len(anchors) == MAX_SOURCE_DOCUMENTS:
            break
    if not anchors:
        return []

    inquiry = load_model().encode(question, normalize_embeddings=True, show_progress_bar=False)
    shortlist = []
    for file_id, anchor in anchors.items():
        pages = tuple(connection.execute(
            "SELECT page_number, text FROM extracted_text WHERE file_id = ? AND page_number IS NOT NULL ORDER BY page_number",
            (file_id,),
        ))
        if len(pages) <= 2:
            continue
        passages, vectors = _document_passages(pages)
        if vectors is None:
            continue
        scores = vectors @ inquiry
        for index in np.argsort(-scores, kind="stable")[:PAGE_SCAN_LIMIT]:
            page, passage, section, context = passages[index]
            shortlist.append((anchor, page, passage, section, context))

    if not shortlist:
        return []
    scores = relevance_scores(question, [context for _, _, _, _, context in shortlist])
    results = []
    seen = set()
    for score, (anchor, page, passage, section, _) in sorted(zip(scores, shortlist), key=lambda item: item[0], reverse=True):
        key = (anchor.file_id, page)
        if score < MIN_RELEVANCE or key in seen:
            continue
        results.append(SearchResult(anchor.name, anchor.source_path, page, passage, float(score), anchor.file_id, passage, section))
        seen.add(key)
    return results
