"""Fixed-corpus public demo. Run independently of the private API."""
from contextlib import asynccontextmanager
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from demo.build_catalog import build
from demo.limits import DemoLimits
from demo.prepare import prepare_catalog

from findagain.api import app as private_application


@asynccontextmanager
async def demo_catalog(app):
    app.state.read_only = True
    if directory := environ.get("FINDAGAIN_DEMO_CATALOG_DIR"):
        app.state.database = await run_in_threadpool(prepare_catalog, Path(directory))
        yield
        return
    with TemporaryDirectory(prefix="findagain-public-") as directory:
        app.state.database = await run_in_threadpool(build, Path(directory), embeddings=True)
        yield


application = FastAPI(
    title="FindAgain demo", lifespan=demo_catalog, docs_url=None, redoc_url=None, openapi_url=None,
    middleware=private_application.user_middleware,
)
application.router.routes.extend(
    route for route in private_application.routes if getattr(route, "path", "").startswith("/api/")
)


@application.get("/healthz")
def health():
    # Uvicorn starts serving only after the catalog lifespan completes.
    return {"status": "ok"}


application.mount("/", StaticFiles(directory=Path(__file__).resolve().parents[1] / "frontend/dist", html=True))


app = DemoLimits(application)
