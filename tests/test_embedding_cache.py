import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from findagain.embedding_cache import passage_vectors
from findagain.extraction import ExtractedText
from findagain.storage import initialize_database, save_file


class EmbeddingCacheTests(unittest.TestCase):
    def test_reuse_invalidation_and_deletion(self):
        split = Mock(side_effect=lambda text: [text])
        encode = Mock(side_effect=lambda passages: np.ones((len(passages), 384)))
        with closing(sqlite3.connect(":memory:")) as connection:
            initialize_database(connection)
            file_id = save_file(connection, Path("/note.txt"), "text", [ExtractedText("first")])
            for _ in range(2):
                with connection:
                    passage_vectors(connection, "v1", [(1, "first")], split, encode)
            encode.assert_called_once_with(["first"])
            with connection:
                passage_vectors(connection, "v2", [(1, "first")], split, encode)
            self.assertEqual(encode.call_count, 2)
            save_file(connection, Path("/note.txt"), "text", [ExtractedText("changed")])
            with connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM passage_embeddings").fetchone()[0], 0)
                passage_vectors(connection, "v1", [(1, "changed")], split, encode)
                connection.execute("DELETE FROM files WHERE id = ?", (file_id,))
            self.assertEqual(connection.execute("SELECT count(*) FROM passage_embeddings").fetchone()[0], 0)

    def test_replaced_row_cannot_receive_old_embedding(self):
        with closing(sqlite3.connect(":memory:")) as connection:
            initialize_database(connection)
            path = Path("/note.txt")
            save_file(connection, path, "text", [ExtractedText("old")])

            def encode(passages):
                save_file(connection, path, "text", [ExtractedText("new")])
                return np.zeros((len(passages), 384))

            with connection:
                passage_vectors(connection, "v1", [(1, "old")], lambda text: [text], encode)
            self.assertEqual(connection.execute("SELECT count(*) FROM passage_embeddings").fetchone()[0], 0)
