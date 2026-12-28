import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from findagain.ingestion import ingest_local
from findagain.storage import initialize_database


class IncrementalIngestionTests(unittest.TestCase):
    def test_unchanged_file_skips_extraction_and_changes_replace_text(self):
        with tempfile.TemporaryDirectory() as temp, closing(sqlite3.connect(":memory:")) as connection:
            initialize_database(connection)
            path = Path(temp) / "note.txt"
            path.write_text("alpha")
            self.assertIsNotNone(ingest_local(connection, path))
            with patch("findagain.ingestion.extract_file", side_effect=AssertionError("already indexed")):
                self.assertIsNone(ingest_local(connection, path))
            path.write_text("bravo")
            self.assertIsNotNone(ingest_local(connection, path))
            self.assertEqual(connection.execute("SELECT text FROM extracted_text").fetchall(), [("bravo",)])
            self.assertIsNotNone(ingest_local(connection, path, force=True))
