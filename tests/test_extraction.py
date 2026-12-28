import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import pymupdf

from findagain.ingestion import ingest_local
from findagain.search import keyword_search
from findagain.storage import initialize_database


class DocumentExtractionTests(unittest.TestCase):
    def test_selectable_and_scanned_pdf_pages_are_searchable_at_their_original_locations(self):
        if not shutil.which("tesseract"):
            self.skipTest("Tesseract is required to exercise scanned PDF extraction")
        languages = subprocess.check_output(["tesseract", "--list-langs"], text=True, timeout=10)
        if "eng" not in languages.splitlines():
            self.skipTest("English Tesseract data is required")

        with tempfile.TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            path = Path(directory) / "workshop.pdf"
            with pymupdf.open() as original:
                page = original.new_page(width=420, height=180)
                page.insert_text((25, 56), "Emergency exit is near the loading ramp.", fontsize=18)
                scan = page.get_pixmap(dpi=170).tobytes("png")
            with pymupdf.open() as document:
                document.new_page().insert_text((25, 56), "Meet at the workshop entrance.")
                second = document.new_page(width=420, height=180)
                second.insert_image(second.rect, stream=scan)
                self.assertFalse(second.get_text().strip())
                document.save(path)

            initialize_database(db)
            kind, entries = ingest_local(db, path)
            self.assertEqual(kind, "pdf")
            self.assertEqual([entry.page_number for entry in entries], [1, 2])
            self.assertEqual([hit.page_number for hit in keyword_search(db, "workshop entrance")], [1])
            self.assertEqual([hit.page_number for hit in keyword_search(db, "loading ramp")], [2])
