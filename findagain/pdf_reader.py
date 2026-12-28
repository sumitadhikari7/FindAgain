import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def passage_rectangles(page: pymupdf.Page, passage: str) -> list[pymupdf.Rect]:
    target = tokens(passage)
    if not target:
        return []

    text_page = None
    if not page.get_text("words") and page.get_image_info():
        try:
            text_page = page.get_textpage_ocr(language="eng", dpi=200, full=True)
        except RuntimeError:
            # The page can still be read when OCR is unavailable.
            return []
    matches = [match_rectangles(page.get_text("words", textpage=text_page, sort=sort), target) for sort in (True, False)]
    count, rectangles = max(matches, key=lambda item: item[0])
    return rectangles if count >= min(len(target), max(3, len(target) // 2)) else []


def match_rectangles(words, target: list[str]) -> tuple[int, list[pymupdf.Rect]]:
    page_tokens = []
    word_indices = []
    for index, word in enumerate(words):
        word_tokens = tokens(word[4])
        page_tokens.extend(word_tokens)
        word_indices.extend([index] * len(word_tokens))

    match = SequenceMatcher(None, target, page_tokens, autojunk=False).find_longest_match()
    if not match.size:
        return 0, []

    first = word_indices[match.b]
    last = word_indices[match.b + match.size - 1]
    lines = {}
    for word in words[first : last + 1]:
        line = (word[5], word[6])
        rect = pymupdf.Rect(word[:4])
        lines[line] = lines[line] | rect if line in lines else rect
    return match.size, list(lines.values())


def render_pdf_page(path: Path, number: int, passage: str) -> tuple[bytes, int, float | None]:
    with pymupdf.open(path) as document:
        if not document.is_pdf or document.needs_pass:
            raise ValueError("This PDF cannot be opened.")
        if not 1 <= number <= document.page_count:
            raise IndexError("Page not found in this PDF.")

        page = document[number - 1]
        rectangles = passage_rectangles(page, passage)
        match_top = None
        if rectangles:
            underline = page.add_underline_annot(rectangles)
            underline.set_colors(stroke=(0.7, 0.1, 0.2))
            underline.update()
            match_top = min((rect * page.rotation_matrix).y0 for rect in rectangles) / page.rect.height
            match_top = min(1.0, max(0.0, match_top))

        # Cap the longest edge for PDFs with unusually large page dimensions.
        scale = min(2, 2200 / max(page.rect.width, page.rect.height))
        image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
        return image, document.page_count, match_top
