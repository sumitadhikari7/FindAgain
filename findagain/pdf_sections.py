import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .search import query_terms, search_fts


IDENTIFIER = re.compile(
    r"\b(vitamin|model|type|grade|group|class|version|plan|option|tier|section|chapter)\s+"
    r"([a-z]\d{0,3}|\d+(?:\.\d+)*)\b", re.IGNORECASE,
)
QUESTION_WORDS = {"a", "an", "and", "are", "does", "for", "give", "is", "me", "of", "on", "show", "the", "what"}


def named_subjects(question: str) -> set[str]:
    return {f"{match[1].lower()} {match[2].lower()}" for match in IDENTIFIER.finditer(question)}


def has_subject(text: str, subject: str) -> bool:
    return re.search(r"\b" + r"[\s-]+".join(map(re.escape, subject.split())) + r"\b", text, re.IGNORECASE) is not None


@dataclass(frozen=True)
class LabeledEvidence:
    file_id: int
    name: str
    page: int
    title: str
    label: str
    body: str
    quote: str | None = None


def read_labeled_section(page: pymupdf.Page, subject: str, requested: set[str]) -> tuple[str, str, str] | None:
    blocks = [
        (pymupdf.Rect(line["bbox"]), "".join(span["text"] for span in line["spans"]).strip())
        for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"] if block["type"] == 0
        for line in block["lines"]
    ]
    blocks.sort(key=lambda item: (item[0].y0, item[0].x0))
    if not blocks:
        return None
    _, title = blocks[0]
    if len(title.split()) > 12 or not has_subject(title, subject) or named_subjects(title) - {subject}:
        return None

    labels = [(rect, text) for rect, text in blocks[1:]
              if text.endswith(":") and any(char.isalnum() for char in text) and len(text.split()) <= 5]
    for rect, label in labels:
        if requested != set(query_terms(label.lower())):
            continue
        peers = sorted((other for other, _ in labels if abs(other.y0 - rect.y0) <= rect.height / 2),
                       key=lambda other: other.x0)
        position = peers.index(rect)
        left = (peers[position - 1].x1 + rect.x0) / 2 if position else page.rect.x0
        right = (rect.x1 + peers[position + 1].x0) / 2 if position + 1 < len(peers) else page.rect.x1
        bottom = min((other.y0 for other, _ in labels if other.y0 >= rect.y1 and left <= other.x0 < right),
                     default=page.rect.y1)
        content = []
        for block, text in blocks:
            if not (rect.y1 - 1 <= block.y0 < bottom and left <= (block.x0 + block.x1) / 2 < right):
                continue
            if block.x0 < left or block.x1 > right:
                return None
            content.append(text)
        if content:
            return title, label, "\n".join(content)
    return None


def find_labeled_evidence(connection: sqlite3.Connection, question: str,
                          resolved_subjects: set[str] | None = None) -> LabeledEvidence | None:
    subjects = named_subjects(question) | (resolved_subjects or set())
    if len(subjects) != 1:
        return None
    subject = next(iter(subjects))
    requested = set(query_terms(question.lower())) - QUESTION_WORDS - set(subject.split())
    if not requested:
        return None

    terms = " OR ".join(f'"{term}"' for term in sorted(requested))
    for hit in search_fts(connection, f'"{subject}" AND ({terms})', limit=16):
        if hit.page_number is None:
            continue
        path = Path(hit.source_path)
        try:
            if path.suffix.lower() != ".pdf" or path.resolve() != path:
                continue
            with pymupdf.open(path) as document:
                if document.needs_pass or hit.page_number > len(document):
                    continue
                page = document[hit.page_number - 1]
                section = read_labeled_section(page, subject, requested)
                if not section and requested == {"sources"}:
                    for line in page.get_text().splitlines():
                        match = re.fullmatch(r"\s*Sources of (.+?)\s+[-–—]\s*([^;]+)(?:;.*)?", line, re.IGNORECASE)
                        if match and " ".join(match[1].casefold().split()) == subject:
                            return LabeledEvidence(hit.file_id, hit.name, hit.page_number, match[1],
                                                   "Sources", match[2].strip(), match[0].split(";", 1)[0].strip())
        except (OSError, pymupdf.FileDataError, pymupdf.FileNotFoundError):
            continue
        if section:
            return LabeledEvidence(hit.file_id, hit.name, hit.page_number, *section)
    return None
