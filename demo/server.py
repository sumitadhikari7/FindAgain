"""Fixed-corpus public demo. Run independently of the private API."""
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from demo.build_catalog import build
from demo.limits import DemoLimits

from findagain.api import app as private_application


@asynccontextmanager
async def demo_catalog(app):
    with TemporaryDirectory(prefix="findagain-public-") as directory:
        app.state.database = build(Path(directory), embeddings=True)
        app.state.read_only = True
        yield


application = FastAPI(
    title="FindAgain demo", lifespan=demo_catalog, docs_url=None, redoc_url=None, openapi_url=None,
    middleware=private_application.user_middleware,
)
application.router.routes.extend(
    route for route in private_application.routes if getattr(route, "path", "").startswith("/api/")
)
application.mount("/", StaticFiles(directory=Path(__file__).resolve().parents[1] / "frontend/dist", html=True))


app = DemoLimits(application)
