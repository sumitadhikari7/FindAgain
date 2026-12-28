import re
import sqlite3
from dataclasses import dataclass


JOINED_IDENTIFIER = re.compile(r"\b[A-Za-z]{3,}[A-Za-z0-9]*\d[A-Za-z0-9]*\b")
NUMBERED_LABEL = re.compile(r"\b([A-Za-z]{3,})\s+([A-Za-z]\d+[A-Za-z]?)\b")
NON_LABEL_WORDS = {
    "about", "and", "between", "compare", "comparing", "does", "for", "from", "how",
    "the", "than", "what", "when", "where", "which", "with", "without",
}


def resolve_identifiers(connection: sqlite3.Connection, question: str) -> tuple[str, set[str]]:
    """Keep explicit model qualifiers and split joined forms only with index evidence."""
    def indexed(phrase: str) -> bool:
        return connection.execute("SELECT 1 FROM text_search WHERE text_search MATCH ? LIMIT 1",
                                  (f'"{phrase}"',)).fetchone() is not None

    subjects = set()

    def split(match: re.Match) -> str:
        token = match[0]
        if len(token) > 50 or indexed(token):
            return token
        options = []
        for index in range(3, len(token)):
            left, right = token[:index], token[index:]
            if not left.isalpha() or not re.fullmatch(r"[A-Za-z]?\d+[A-Za-z]?", right):
                continue
            phrase = f"{left} {right}"
            if indexed(phrase):
                options.append(phrase)
        if len(options) == 1:
            subjects.add(options[0].casefold())
            return options[0]
        return token

    resolved = JOINED_IDENTIFIER.sub(split, question)
    for match in NUMBERED_LABEL.finditer(resolved):
        phrase = " ".join(match.groups())
        if match[1].casefold() not in NON_LABEL_WORDS:
            subjects.add(phrase.casefold())
    return resolved, subjects


@dataclass(frozen=True)
class SearchResult:
    name: str
    source_path: str
    page_number: int | None
    snippet: str
    score: float
    file_id: int
    passage: str | None = None
    section: str = ""


def query_terms(query: str) -> list[str]:
    terms = re.findall(r"[^\W_]+", query)
    if not terms:
        raise ValueError("Enter at least one search word.")
    return terms


def keyword_search(connection: sqlite3.Connection, query: str) -> list[SearchResult]:
    """Find the top entries that contain every term in the query."""
    match_query = " AND ".join(f'"{term}"' for term in query_terms(query))
    return search_fts(connection, match_query, limit=10)


def search_fts(
    connection: sqlite3.Connection, match_query: str, *, limit: int, snippet_words: int = 20,
) -> list[SearchResult]:
    rows = connection.execute(
        """
        SELECT files.name, files.source_path, extracted_text.page_number,
               snippet(text_search, 0, '', '', '…', ?), bm25(text_search) AS score, files.id
        FROM text_search
        JOIN extracted_text ON extracted_text.id = text_search.rowid
        JOIN files ON files.id = extracted_text.file_id
        WHERE text_search MATCH ?
        ORDER BY score, extracted_text.id
        LIMIT ?
        """,
        (snippet_words, match_query, limit),
    )
    return [SearchResult(*row) for row in rows]
