import logging
import os
import shutil
import sqlite3
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp
from typing import Annotated, Literal

import pymupdf
from fastapi import Body, FastAPI, File, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi import Path as PathParameter
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .answer import Answer, AnswerUnavailable, answer_labeled_section, generate_answer
from .answer_evidence import VerifierUnavailable, retrieve_evidence
from .extraction import extract_file
from .pdf_reader import render_pdf_page
from .pdf_sections import find_labeled_evidence
from .search import keyword_search, resolve_identifiers
from .storage import DEFAULT_DATABASE, initialize_database, save_file


logger = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
FileId = Annotated[int, PathParameter(ge=1, le=2**63 - 1)]
FILE_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain",
    ".md": "text/plain",
}
IMAGE_SIGNATURES = {
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
}


@dataclass(frozen=True)
class IndexedFile:
    id: int
    name: str
    kind: str
    uploaded: bool = False


def uploaded_path(database: Path, source: str) -> bool:
    path = Path(source)
    return path.parent.parent == database.parent / "uploads" and path.resolve() == path


@dataclass(frozen=True)
class SearchHit:
    name: str
    page_number: int | None
    snippet: str
    similarity: float | None
    file_id: int


@asynccontextmanager
async def lifespan(app: FastAPI):
    database = Path(os.environ.get("FINDAGAIN_DATABASE", str(DEFAULT_DATABASE))).resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        initialize_database(connection)
    app.state.database = database
    yield


app = FastAPI(title="FindAgain", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


def open_catalog(request: Request) -> sqlite3.Connection:
    database = request.app.state.database
    if getattr(request.app.state, "read_only", False):
        return sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    return sqlite3.connect(database)


@app.get("/api/config")
def browser_config(request: Request) -> dict[str, bool]:
    return {"read_only": getattr(request.app.state, "read_only", False)}


@app.get("/api/files")
def list_files(request: Request, response: Response) -> list[IndexedFile]:
    with closing(open_catalog(request)) as connection:
        rows = connection.execute("SELECT id, name, kind, source_path FROM files ORDER BY name COLLATE NOCASE, id")
        files = [IndexedFile(id, name, kind, uploaded_path(request.app.state.database, path))
                 for id, name, kind, path in rows]
    response.headers["Cache-Control"] = "no-store"
    return files


@app.post("/api/files", status_code=201)
def upload_file(
    request: Request,
    file: Annotated[UploadFile, File()],
    x_findagain_upload: Annotated[Literal["1"], Header()],
) -> IndexedFile:
    name = Path((file.filename or "").replace("\\", "/")).name
    if Path(name).suffix.lower() not in FILE_TYPES or any(ord(char) < 32 for char in name):
        raise HTTPException(status_code=415, detail="Choose a PDF, PNG, JPEG, TXT, or Markdown file.")
    if file.size is not None and file.size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Choose a file no larger than 25 MB.")

    signature = IMAGE_SIGNATURES.get(Path(name).suffix.lower())
    if signature:
        valid_image = file.file.read(len(signature)) == signature
        file.file.seek(0)
        if not valid_image:
            raise HTTPException(status_code=415, detail="The image contents do not match its extension.")

    database = request.app.state.database
    uploads = database.parent / "uploads"
    folder = None
    saved = False
    try:
        uploads.mkdir(exist_ok=True)
        folder = Path(mkdtemp(dir=uploads))
        path = folder / name
        with path.open("xb") as destination:
            shutil.copyfileobj(file.file, destination)

        kind, entries = extract_file(path)
        if not any(entry.text.strip() for entry in entries):
            raise ValueError("No readable text was found in this file.")

        with closing(sqlite3.connect(database)) as connection:
            # Each SQLite connection has its own foreign-key setting.
            connection.execute("PRAGMA foreign_keys = ON")
            file_id = save_file(connection, path.resolve(), kind, entries)
        saved = True
    except (UnicodeDecodeError, pymupdf.FileDataError) as error:
        raise HTTPException(status_code=422, detail="The uploaded file could not be decoded.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (OSError, sqlite3.Error) as error:
        logger.exception("Upload failed")
        raise HTTPException(status_code=500, detail="Could not save the upload. Check the FastAPI terminal.") from error
    finally:
        if folder is not None and not saved:
            shutil.rmtree(folder, ignore_errors=True)

    return IndexedFile(file_id, name, kind, True)


def get_upload(connection: sqlite3.Connection, database: Path, file_id: int) -> tuple[str, str]:
    row = connection.execute("SELECT source_path, kind FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="File not found.")
    if not uploaded_path(database, row[0]):
        raise HTTPException(status_code=403, detail="Only browser uploads can be managed here.")
    return row


@app.patch("/api/files/{file_id}")
def rename_upload(request: Request, file_id: FileId, name: Annotated[str, Body(embed=True, max_length=200)],
                  x_findagain_upload: Annotated[Literal["1"], Header()]) -> IndexedFile:
    name = name.strip()
    if not name or name in {".", ".."} or any(char in "/\\" or ord(char) < 32 for char in name):
        raise HTTPException(status_code=422, detail="Enter a valid filename.")
    database = request.app.state.database
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        source, kind = get_upload(connection, database, file_id)
        extension = Path(source).suffix
        if not name.lower().endswith(extension.lower()):
            name += extension
        connection.execute("UPDATE files SET name = ? WHERE id = ?", (name, file_id))
    return IndexedFile(file_id, name, kind, True)


@app.delete("/api/files/{file_id}", status_code=204)
def delete_upload(request: Request, file_id: FileId,
                  x_findagain_upload: Annotated[Literal["1"], Header()]) -> Response:
    database = request.app.state.database
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        source, _ = get_upload(connection, database, file_id)
        connection.execute("DELETE FROM files WHERE id = ?", (file_id,))
        Path(source).unlink(missing_ok=True)
    try:
        Path(source).parent.rmdir()
    except OSError:
        pass
    return Response(status_code=204)


def find_original(request: Request, file_id: int) -> tuple[Path, str, str]:
    with closing(open_catalog(request)) as connection:
        row = connection.execute("SELECT source_path, name FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="File not found in the collection.")

    path = Path(row[0])
    media_type = FILE_TYPES.get(path.suffix.lower())
    if media_type is None or not path.is_file() or path.resolve() != path:
        raise HTTPException(status_code=404, detail="The original file is unavailable.")
    return path, row[1], media_type


@app.get("/api/files/{file_id}", response_class=FileResponse)
def original_file(request: Request, file_id: FileId) -> FileResponse:
    path, name, media_type = find_original(request, file_id)

    return FileResponse(
        path,
        media_type=media_type,
        filename=name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/files/{file_id}/pages/{page_number}", response_class=Response)
def pdf_page(
    request: Request,
    file_id: FileId,
    page_number: Annotated[int, PathParameter(ge=1)],
    passage: Annotated[str, Query(max_length=2000)] = "",
) -> Response:
    path, _, media_type = find_original(request, file_id)
    if media_type != "application/pdf":
        raise HTTPException(status_code=415, detail="The reader accepts PDF files.")

    try:
        image, count, match_top = render_pdf_page(path, page_number, passage)
    except IndexError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (ValueError, pymupdf.FileDataError, pymupdf.FileNotFoundError) as error:
        raise HTTPException(status_code=422, detail="This PDF page could not be opened.") from error

    headers = {"Cache-Control": "no-store", "X-PDF-Page-Count": str(count)}
    if match_top is not None:
        headers["X-PDF-Match-Top"] = str(match_top)
    return Response(image, media_type="image/png", headers=headers)


@app.get("/api/search")
def search(
    request: Request,
    response: Response,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    mode: Literal["keyword", "semantic", "hybrid"] | None = None,
) -> list[SearchHit]:
    if not any(character.isalnum() for character in q):
        raise HTTPException(status_code=422, detail="Enter at least one search word.")
    if mode is None:
        mode = "semantic" if getattr(request.app.state, "read_only", False) else "keyword"

    try:
        with closing(open_catalog(request)) as connection:
            q, _ = resolve_identifiers(connection, q)
            if mode == "hybrid":
                from .hybrid import hybrid_search

                results = hybrid_search(connection, q)
            elif mode == "semantic":
                from .semantic import semantic_search

                results = semantic_search(connection, q)
            else:
                results = keyword_search(connection, q)
    except ImportError as error:
        logger.exception("Semantic search dependencies could not be loaded")
        raise HTTPException(status_code=503, detail="Install the semantic search dependencies first.") from error
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        logger.exception("Search failed")
        raise HTTPException(status_code=500, detail="Search failed. Check the FastAPI terminal for details.") from error

    response.headers["Cache-Control"] = "no-store"
    return [
        SearchHit(result.name, result.page_number, result.snippet, result.score if mode == "semantic" else None,
                  result.file_id)
        for result in results
    ]


@app.post("/api/answer")
def answer(
    request: Request,
    response: Response,
    q: Annotated[str, Body(embed=True, min_length=1, max_length=500)],
) -> Answer:
    if not any(character.isalnum() for character in q):
        raise HTTPException(status_code=422, detail="Enter a question about your files.")

    try:
        with closing(open_catalog(request)) as connection:
            q, subjects = resolve_identifiers(connection, q)
            labeled = find_labeled_evidence(connection, q, subjects)
            hits = [] if labeled else retrieve_evidence(connection, q)
        result = answer_labeled_section(labeled) if labeled else generate_answer(q, hits, subjects)
    except (AnswerUnavailable, VerifierUnavailable) as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ImportError as error:
        logger.exception("Answer retrieval dependencies could not be loaded")
        raise HTTPException(status_code=503, detail="Install the semantic search dependencies first.") from error
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        logger.exception("Could not answer question")
        raise HTTPException(status_code=500, detail="Could not answer the question. Check the FastAPI terminal.") from error

    response.headers["Cache-Control"] = "no-store"
    return result


# Register the frontend last so API and documentation routes take precedence.
if frontend_directory := os.environ.get("FINDAGAIN_FRONTEND_DIR"):
    app.mount("/", StaticFiles(directory=frontend_directory, html=True), name="frontend")
