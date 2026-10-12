"""Main application server entry point for the Custom CrewAI Platform.

Serves the unified API, static single-page frontend, background scheduler loop,
and health check routes for Render Web Services.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from server.api.auth import router as auth_router
from server.api.execute import router as execute_router
from server.api.mcp_bridge import router as mcp_router
from server.api.preview import router as preview_router
from server.api.scheduler import router as scheduler_router, scheduler_engine
from server.api.skills import router as skills_router
from server.core.config import HOST, PORT

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
_logger = logging.getLogger("crewai_platform")

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "web" / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager to start and stop background services."""
    _logger.info("Initializing Signals Team Platform...")
    scheduler_engine.start()
    yield
    _logger.info("Shutting down Signals Team Platform...")
    scheduler_engine.stop()


app = FastAPI(
    title="Signals Team Platform",
    description="Signals Team - Browser-accessible, secure agent platform with hybrid local/cloud models and multi-repository skill evaluation.",
    version="1.0.0",
    lifespan=lifespan,
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API Routers
app.include_router(auth_router)
app.include_router(skills_router)
app.include_router(scheduler_router)
app.include_router(mcp_router)
app.include_router(execute_router)
app.include_router(preview_router)


# Health Check for Render
@app.get("/health")
async def health_check():
    """Render health check endpoint."""
    return {"status": "healthy", "service": "signals-team"}


# Serve Frontend
STATIC_DIR.mkdir(parents=True, exist_ok=True)
index_html = STATIC_DIR / "index.html"

if not index_html.exists():
    _logger.info("Static frontend index.html will be generated")

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/{full_path:path}")
async def serve_spa(request: Request, full_path: str):
    """Serve single page application for all non-API routes."""
    if full_path.startswith("api/"):
        return HTMLResponse(status_code=404, content="API Route Not Found")

    target_file = STATIC_DIR / full_path
    if target_file.is_file():
        return FileResponse(target_file)

    if index_html.exists():
        return FileResponse(index_html)

    return HTMLResponse(
        "<h1>Custom CrewAI Platform</h1><p>Frontend assets initializing...</p>"
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server.main:app", host=HOST, port=PORT, reload=False)
