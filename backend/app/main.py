from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.db.backups import ensure_scheduled_backups
from app.db.connection import initialize_database
from app.routers.imports import router as imports_router
from app.routers.portfolio import router as portfolio_router
from app.routers.taxonomy import router as taxonomy_router
from app.routers.template import router as template_router
from app.routers.transactions import router as transactions_router
from app.security import localhost_security_middleware

FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    initialize_database()
    ensure_scheduled_backups()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Expense Tracker API",
        version="0.2.0",
        lifespan=lifespan,
    )

    # Localhost-only Host & Origin security middleware (strictly NO CORSMiddleware)
    app.middleware("http")(localhost_security_middleware)

    app.include_router(imports_router)
    app.include_router(portfolio_router)
    app.include_router(transactions_router)
    app.include_router(taxonomy_router)
    app.include_router(template_router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": app.version}

    if FRONTEND_DIST_DIR.is_dir():
        assets_dir = FRONTEND_DIST_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
        def serve_spa(full_path: str) -> FileResponse | JSONResponse:
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"detail": "Not found"})
            candidate = (FRONTEND_DIST_DIR / full_path).resolve()
            if full_path and candidate.is_file() and FRONTEND_DIST_DIR.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST_DIR / "index.html")

    return app


app = create_app()
