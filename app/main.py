"""FastAPI application entry point."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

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


app = FastAPI(title="Unit-2 Downtime Log", version="1.0.0", lifespan=lifespan)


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


@app.get("/")
def root():
    return {
        "service": "Unit-2 Downtime Log",
        "status": "backend ready",
        "health": "/healthz",
        "docs": "/docs",
    }


app.include_router(routes_auth.router)
app.include_router(routes_tablet.router)
app.include_router(routes_workbench.router)
app.include_router(routes_reports.router)
