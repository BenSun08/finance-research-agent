"""Serve the optional Folio workbench from a single loopback origin."""

import argparse
import asyncio
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from typing import Annotated

import uvicorn
from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import HTTPConnection

from finance_research_agent.domain.models import Identifier

from .journal import MAX_RECORDS, Conflict, IntegrityFailure
from .models import Receipt
from .monitor import MonitoredWorkbench
from .views import Frame
from .workbench import Advance, Confirmation, Preview, Ticket, Unavailable, Workbench

HOST = "127.0.0.1"
STORAGE_ERRORS = (OSError, sqlite3.Error, IntegrityFailure)


def _failure(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"detail": reason}, status_code=status)


def create_app(desk: Workbench, *, assets: Path, port: int) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not isinstance(desk, MonitoredWorkbench):
            yield
            return
        shutdown = Event()
        worker = asyncio.create_task(asyncio.to_thread(desk.run, shutdown))
        try:
            yield
        finally:
            shutdown.set()
            await worker

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
    host = f"{HOST}:{port}"
    origin = f"http://{host}"
    cookie = f"folio_{port}"
    session = secrets.token_urlsafe(32)

    def local(conn: HTTPConnection, *, require_origin: bool, bootstrap: bool = False) -> bool:
        headers = conn.headers
        return (
            conn.client is not None
            and conn.client.host == HOST
            and headers.getlist("host") == [host]
            and headers.get("sec-fetch-site") in (None, "none", "same-origin")
            and (
                headers.getlist("origin") == [origin]
                or (not require_origin and "origin" not in headers)
            )
            and (bootstrap or conn.cookies.get(cookie) == session)
        )

    @app.middleware("http")
    async def protect(request: Request, call_next: RequestResponseEndpoint) -> Response:
        bootstrap = request.method == "GET" and request.url.path == "/"
        write = request.method == "POST"
        if not local(request, require_origin=write, bootstrap=bootstrap):
            return _failure(403, "SESSION_REQUIRED")
        if write:
            if (
                request.headers.get("x-folio-request") != "1"
                or request.headers.get("content-type") != "application/json"
            ):
                return _failure(403, "SAME_ORIGIN_JSON_REQUIRED")
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 4 or int(length) > 2048:
                return _failure(413, "INVALID_BODY_SIZE")
        try:
            response = await call_next(request)
        except STORAGE_ERRORS:
            return _failure(503, "JOURNAL_UNAVAILABLE")
        except Conflict:
            return _failure(409, "IDEMPOTENCY_CONFLICT")
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": (
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                    f"connect-src 'self' ws://{host}; frame-ancestors 'none'; "
                    "base-uri 'none'; object-src 'none'; form-action 'none'"
                ),
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _failure(422, "INVALID_INPUT")

    @app.exception_handler(Unavailable)
    async def unavailable(request: Request, exc: Unavailable) -> JSONResponse:
        code = str(exc)
        return _failure(404 if code.endswith("_NOT_FOUND") else 409, code)

    @app.get("/")
    def index() -> FileResponse:
        response = FileResponse(assets / "index.html")
        response.set_cookie(cookie, session, httponly=True, samesite="strict")
        return response

    @app.get("/api/frame")
    def frame(at: Annotated[int | None, Query(ge=1, le=MAX_RECORDS)] = None) -> Frame:
        return desk.frame(at=at)

    @app.get("/api/receipts/{command_id}")
    def receipt(command_id: Identifier) -> Receipt:
        return desk.receipt(command_id)

    @app.post("/api/preview")
    def preview(ticket: Ticket) -> Preview:
        return desk.preview(ticket)

    @app.post("/api/confirm")
    def confirm(confirmation: Confirmation) -> Receipt:
        return desk.confirm(confirmation.command_id)

    @app.post("/api/advance")
    def advance(step: Advance) -> Receipt:
        return desk.advance(step)

    @app.websocket("/api/updates")
    async def updates(socket: WebSocket) -> None:
        if not local(socket, require_origin=True):
            await socket.close(code=1008)
            return
        await socket.accept()
        try:
            while True:
                update = await run_in_threadpool(desk.update)
                await socket.send_json(update.model_dump(mode="json"))
                try:
                    message = await asyncio.wait_for(
                        socket.receive(), timeout=1 if update.monitor else 2
                    )
                except TimeoutError:
                    continue
                if message["type"] != "websocket.disconnect":
                    await socket.close(code=1008)
                return
        except WebSocketDisconnect:
            return
        except STORAGE_ERRORS:
            await socket.close(code=1011)

    @app.get("/folio.svg")
    def logo() -> FileResponse:
        return FileResponse(assets / "folio.svg")

    app.mount("/assets", StaticFiles(directory=assets / "assets"))
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--monitor-demo", action="store_true", help="Offline disconnect drill")
    sources.add_argument("--iex-profile", type=Path, help="Private IEX simulation configuration")
    args = parser.parse_args()
    folder = "folio-drill" if args.monitor_demo else "folio-iex" if args.iex_profile else "folio"
    root = args.data_dir or Path("local-data") / folder
    assets = Path("web/dist").resolve()
    if not (1024 <= args.port <= 65535):
        parser.error("Use an unprivileged port between 1024 and 65535.")
    if not (assets / "index.html").is_file() or not (assets / "assets").is_dir():
        parser.error("Build the client with 'npm --prefix web run build' from the checkout root.")
    if root.resolve().is_relative_to(assets) or (
        args.iex_profile and args.iex_profile.resolve().is_relative_to(assets)
    ):
        parser.error("Keep the private journal outside the web build directory.")
    desk: Workbench
    try:
        if args.monitor_demo:
            from .drill import open_drill

            desk = open_drill(root)
        elif args.iex_profile:
            from .iex import open_iex

            desk = open_iex(root, args.iex_profile)
        else:
            desk = Workbench.open(root)
    except STORAGE_ERRORS:
        parser.error("Cannot verify the private journal or profile. Check paths and permissions.")
    except (ValueError, RuntimeError):
        parser.error("Invalid IEX simulation configuration, calendar or local settings.")
    app = create_app(desk, assets=assets, port=args.port)
    uvicorn.run(
        app, host=HOST, port=args.port, proxy_headers=False, access_log=False, ws_max_size=2048
    )


if __name__ == "__main__":
    main()
