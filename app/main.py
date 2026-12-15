"""FastAPI application entry point."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .api import routes_auth, routes_reports, routes_tablet, routes_workbench
from .config import db_path
from .db import connect, init_schema
from .errors import DomainError
from .seed import seed_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    target = db_path()
    if not target.exists():
        conn = connect(target)
        try:
            init_schema(conn)
            seed_database(conn)
        finally:
            conn.close()
    yield


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

app = FastAPI(title="Unit-2 Downtime Log", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def require_same_origin_header(request: Request, call_next):
    if (
        request.method in ("POST", "PUT", "PATCH", "DELETE")
        and request.url.path.startswith("/api/")
        and request.url.path != "/api/auth/login"
    ):
        if request.headers.get("x-requested-with") != "downtime-log":
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "code": "missing_client_header",
                    "detail": "This action needs the X-Requested-With: downtime-log header.",
                },
            )
    return await call_next(request)


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    return JSONResponse(
        status_code=exc.status,
        content={
            "ok": False,
            "code": exc.code,
            "detail": exc.message,
            "details": exc.details,
        },
    )


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "unit2-downtime-log", "time": int(time.time())}


def _page(request: Request, name: str):
    return templates.TemplateResponse(request=request, name=name)


@app.get("/")
def root():
    return RedirectResponse("/login", status_code=307)


@app.get("/login")
def login_page(request: Request):
    return _page(request, "login.html")


@app.get("/tablet")
def tablet_page(request: Request):
    return _page(request, "tablet.html")


@app.get("/supervisor")
def supervisor_page(request: Request):
    return _page(request, "supervisor.html")


@app.get("/live")
def live_page(request: Request):
    return _page(request, "live.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/sw.js")
def service_worker():
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


app.include_router(routes_auth.router)
app.include_router(routes_tablet.router)
app.include_router(routes_workbench.router)
app.include_router(routes_reports.router)
