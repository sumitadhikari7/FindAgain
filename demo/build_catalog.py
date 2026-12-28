import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pymupdf

from findagain.extraction import extract_file
from findagain.storage import initialize_database, save_file


CORPUS = Path(__file__).with_name("corpus.json")


def build(root: Path, *, embeddings: bool = False) -> Path:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("Use a new empty directory for the synthetic catalog.")
    database = root / "demo.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        initialize_database(connection)
        for name, pages in json.loads(CORPUS.read_text()).items():
            path = root / name
            if path.suffix in {".pdf", ".png"}:
                with pymupdf.open() as document:
                    for content in pages:
                        page = document.new_page(width=630, height=350)
                        remainder = page.insert_textbox(pymupdf.Rect(35, 35, 595, 315), content, fontsize=21)
                        if remainder < 0:
                            raise ValueError(f"Fixture content did not fit on a page of {name}.")
                    if path.suffix == ".pdf":
                        document.save(path)
                    else:
                        document[0].get_pixmap(dpi=170).save(path)
            else:
                path.write_text("\n".join(pages), encoding="utf-8")
            kind, entries = extract_file(path)
            if not any(entry.text.strip() for entry in entries):
                raise ValueError(f"No readable text extracted from {name}.")
            save_file(connection, path, kind, entries)
        if embeddings:
            from findagain.semantic import index_passages

            index_passages(connection, connection.execute("SELECT id, text FROM extracted_text ORDER BY id").fetchall())
    return database


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the isolated synthetic demo or evaluation catalog.")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--embeddings", action="store_true")
    options = parser.parse_args()
    print(build(options.directory, embeddings=options.embeddings))
