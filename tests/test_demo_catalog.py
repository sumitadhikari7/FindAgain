import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from demo.prepare import prepare_catalog


class PersistentDemoCatalogTests(unittest.TestCase):
    def test_reuses_complete_catalog_and_recovers_interrupted_preparation(self):
        def create(directory, *, embeddings):
            self.assertTrue(embeddings)
            directory.mkdir()
            with closing(sqlite3.connect(directory / "demo.sqlite3")) as connection:
                connection.execute("CREATE TABLE example (id INTEGER)")

        with tempfile.TemporaryDirectory() as directory, patch("demo.prepare.build", side_effect=create) as build:
            root = Path(directory)
            catalog = prepare_catalog(root)
            self.assertEqual(prepare_catalog(root), catalog)
            build.assert_called_once()

            (catalog.parent / ".ready").unlink()
            self.assertEqual(prepare_catalog(root), catalog)
            self.assertEqual(build.call_count, 2)
