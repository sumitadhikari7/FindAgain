import subprocess
from dataclasses import dataclass
from pathlib import Path

import pymupdf


@dataclass(frozen=True)
class ExtractedText:
    text: str
    page_number: int | None = None


def recognize_text(image: bytes) -> str:
    """Read English text from image bytes with Tesseract OCR."""
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng"],
            input=image,
            capture_output=True,
            check=True,
            timeout=60,
        )
    except FileNotFoundError as error:
        raise ValueError("Install Tesseract and its English language data to run OCR.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError("Tesseract OCR timed out after 60 seconds.") from error
    except subprocess.CalledProcessError as error:
        details = error.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"Tesseract could not read the image. {details}") from error

    return result.stdout.decode("utf-8").strip()


def extract_pdf(path: Path) -> list[ExtractedText]:
    pages = []
    with pymupdf.open(path) as document:
        if not document.is_pdf:
            raise ValueError("The file is not a PDF.")
        if document.needs_pass:
            raise ValueError("The PDF requires a password.")

        for page_number, page in enumerate(document, start=1):
            text = page.get_text(sort=True).strip()
            if not text and page.get_image_info():
                # OCR needs pixels, so render an image-only page before passing it to Tesseract.
                image = page.get_pixmap(dpi=200).tobytes("png")
                try:
                    text = recognize_text(image)
                except ValueError as error:
                    raise ValueError(f"Page {page_number} OCR failed. {error}") from error
            pages.append(ExtractedText(text, page_number))

    return pages


def extract_file(path: Path) -> tuple[str, list[ExtractedText]]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "pdf", extract_pdf(path)
    if suffix in {".png", ".jpg", ".jpeg"}:
        return "image", [ExtractedText(recognize_text(path.read_bytes()))]
    if suffix in {".txt", ".md"}:
        return "text", [ExtractedText(path.read_text(encoding="utf-8-sig"))]

    raise ValueError("Choose a PDF, PNG, JPG, JPEG, TXT, or Markdown file.")
