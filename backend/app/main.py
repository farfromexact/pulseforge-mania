from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config
from .api import router
from .jobs import get_job_manager, reset_job_manager
from .storage import ensure_roots


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_roots()
    get_job_manager()
    try:
        yield
    finally:
        # The supervisor terminates and joins the DSP child; completed atomic
        # checkpoints remain available when the interrupted job is resubmitted.
        reset_job_manager(wait=False)


def create_app(*, frontend_dist: Path | None = None) -> FastAPI:
    application = FastAPI(
        title=config.APP_NAME,
        version=config.GENERATOR_VERSION,
        description="Local-first deterministic osu!mania draft chart generator",
        lifespan=lifespan,
    )
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?$",
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "OPTIONS"],
        allow_headers=["Accept", "Content-Type"],
    )
    application.include_router(router)

    static_root = Path(frontend_dist or config.FRONTEND_DIST)
    if static_root.is_dir() and (static_root / "index.html").is_file():
        application.mount(
            "/",
            StaticFiles(directory=static_root, html=True),
            name="frontend",
        )
    else:
        @application.get("/", include_in_schema=False)
        def backend_only_root() -> JSONResponse:
            return JSONResponse(
                {
                    "app": config.APP_NAME,
                    "status": "ok",
                    "message": "Frontend build not found. API is available under /api.",
                }
            )
    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8765, reload=False)
