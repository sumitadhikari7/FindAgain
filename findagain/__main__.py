import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from textwrap import shorten

import pymupdf

from .ingestion import ingest_local
from .search import keyword_search
from .storage import DEFAULT_DATABASE, initialize_database


def run_search(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m findagain search", description="Search extracted text.")
    parser.add_argument("query", help="Put multiple words in quotes.")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--semantic", action="store_true", help="Rank text by meaning using local embeddings.")
    modes.add_argument("--hybrid", action="store_true", help="Combine keyword and semantic ranks.")
    args = parser.parse_args(arguments)

    if not args.database.is_file():
        print(f"{args.database}: Database not found. Ingest at least one file first.", file=sys.stderr)
        return 1

    try:
        with closing(sqlite3.connect(args.database)) as connection:
            initialize_database(connection)
            if args.hybrid:
                from .hybrid import hybrid_search

                results = hybrid_search(connection, args.query)
            elif args.semantic:
                from .semantic import semantic_search

                results = semantic_search(connection, args.query)
            else:
                results = keyword_search(connection, args.query)
    except ImportError as error:
        print(f"Semantic search needs the dependencies in requirements-semantic.txt. {error}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError) as error:
        print(error, file=sys.stderr)
        return 1

    for result in results:
        page = f" · page {result.page_number}" if result.page_number is not None else ""
        score = f" · similarity {result.score:.3f}" if args.semantic else ""
        print(f"{result.name}{page}{score} ({result.source_path})")
        print(f"  {' '.join(result.snippet.split())}")

    if not results:
        print("No matches found.")

    return 0


def warm_index(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m findagain warm-index",
        description="Prepare embeddings in batches and report indexing progress.",
    )
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args(arguments)
    if not args.database.is_file():
        print(f"{args.database}: Database not found. Ingest at least one file first.", file=sys.stderr)
        return 1

    try:
        from .semantic import index_passages

        with closing(sqlite3.connect(args.database, timeout=30)) as connection:
            initialize_database(connection)
            last_id, total = connection.execute("SELECT MAX(id), COUNT(*) FROM extracted_text").fetchone()
            previous, processed = 0, 0
            while processed < total:
                entries = connection.execute(
                    "SELECT id, text FROM extracted_text WHERE id > ? AND id <= ? ORDER BY id LIMIT 32",
                    (previous, last_id),
                ).fetchall()
                if not entries:
                    break
                index_passages(connection, entries)
                previous = entries[-1][0]
                processed += len(entries)
                print(f"Checked {processed} of {total} entries", flush=True)
            print(f"Embedding index checked for {processed} entries.")
    except (ImportError, OSError, sqlite3.Error, ValueError) as error:
        print(f"Could not warm the embedding index: {error}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    if sys.argv[1:2] == ["search"]:
        return run_search(sys.argv[2:])
    if sys.argv[1:2] == ["warm-index"]:
        return warm_index(sys.argv[2:])

    parser = argparse.ArgumentParser(
        description="Extract and store text from local files.",
        epilog='To search, run python -m findagain search "your query".',
    )
    parser.add_argument("files", metavar="FILE", nargs="+", type=Path)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--force", action="store_true", help="Re-extract even if the file is unchanged.")
    args = parser.parse_args()

    exit_code = 0
    try:
        args.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.database)) as connection:
            initialize_database(connection)
            for file in args.files:
                try:
                    path = file.expanduser().resolve(strict=True)
                    result = ingest_local(connection, path, force=args.force)
                    if result is None:
                        print(f"{path.name} (unchanged)")
                        continue
                    kind, entries = result
                except (OSError, ValueError, pymupdf.FileDataError, pymupdf.FileNotFoundError) as error:
                    print(f"{file}: {error}", file=sys.stderr)
                    exit_code = 1
                    continue

                print(f"{path.name} ({kind})")
                for entry in entries:
                    label = f"Page {entry.page_number}" if entry.page_number is not None else "Text"
                    preview = shorten(entry.text, width=120, placeholder="…") or "[no text found]"
                    print(f"  {label}: {preview}")
    except (OSError, sqlite3.Error) as error:
        print(f"{args.database}: {error}", file=sys.stderr)
        return 1

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
