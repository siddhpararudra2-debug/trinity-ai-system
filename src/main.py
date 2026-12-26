from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError as FastAPIValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api.routes import router
from src.core.config import (
    ensure_storage_layout,
    resolve_cors_origins,
    settings,
    validate_production_secrets,
)
from src.core.data_schema import apply_data_schema
from src.core.errors import TrinityError
from src.core.logging_config import configure_logging, get_logger
from src.db.database import init_db
from src.engines.registry import bootstrap_engines, registry

configure_logging()
log = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # QA-001.1: fail fast in production on missing/dummy secrets (no-op in dev).
    validate_production_secrets()
    ensure_storage_layout()
    # M17: refuse a storage root written by a newer Trinity before the
    # database is touched; migration 0 -> 1 then applies the v1 schema.
    apply_data_schema()
    # Still idempotent on every start: a marker at the current version
    # with a missing DB file is recreated rather than failing later.
    init_db()
    bootstrap_engines()
    log.info(
        "trinity started",
        extra={"ctx": {"engines": [e["name"] for e in registry.list()]}},
    )
    yield


app = FastAPI(title=settings.api_title, version=settings.api_version, lifespan=lifespan)

# V1 dev CORS: the local frontend needs cross-origin access with zero setup.
# Gate (src/core/config.py: resolve_cors_origins): development may use the
# wildcard; TRINITY_ENV=production refuses wildcard/empty origins at startup
# unless TRINITY_CORS_ORIGINS lists explicit domains.
app.add_middleware(
    CORSMiddleware,
    allow_origins=resolve_cors_origins(settings.environment, settings.cors_origins),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(TrinityError)
def trinity_error_handler(request: Request, exc: TrinityError) -> JSONResponse:
    status_map = {
        "request_validation_error": 422,
        "engine_not_found": 404,
        "job_not_found": 404,
        "artifact_not_found": 404,
        "geometry_validation_error": 422,
        "engine_execution_error": 400,
        "capability_unavailable": 501,
        "not_implemented": 501,
        # M30 accounts: auth failures are the caller's fault, conflicts
        # are 409, and a locked account is 423 (Locked) with retry_after.
        "auth_error": 401,
        "account_conflict": 409,
        "account_locked": 423,
        # M32 billing: a webhook whose signature fails is the sender's
        # fault and must not leak whether the secret is set.
        "webhook_signature": 400,
        "billing_unavailable": 503,
        # M33 limits: over a plan limit is a billing state, not a rate
        # limit — 402 with a message naming the plan and the limit.
        "plan_limit_exceeded": 402,
    }
    status_code = status_map.get(exc.code, 500)
    log.info(
        "trinity error", extra={"ctx": {"path": request.url.path, **exc.to_dict()}}
    )
    return JSONResponse(
        status_code=status_code, content={"success": False, "errors": [exc.to_dict()]}
    )


@app.exception_handler(FastAPIValidationError)
def fastapi_validation_handler(request: Request, exc: FastAPIValidationError) -> JSONResponse:
    err = {"code": "request_validation_error", "message": str(exc), "details": {"errors": exc.errors()}}
    return JSONResponse(status_code=422, content={"success": False, "errors": [err]})


@app.exception_handler(StarletteHTTPException)
def http_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    if (
        isinstance(exc.detail, dict)
        and "field" in exc.detail
        and "allowed_range" in exc.detail
        and "value_received" in exc.detail
    ):
        return JSONResponse(status_code=exc.status_code, content=exc.detail)
    err = {"code": "http_error", "message": str(exc.detail), "details": {"status_code": exc.status_code}}
    return JSONResponse(status_code=exc.status_code, content={"success": False, "errors": [err]})


app.include_router(router)

# M30 accounts: signup/verify/login/refresh/logout/reset/me under
# /api/accounts/*; /api/login itself stays in routes.py for path
# stability and delegates to the same implementation.
from src.api.accounts import router as accounts_router  # noqa: E402

app.include_router(accounts_router)

# M31 trust pages: the four policies from config, honestly draft.
from src.api.trust import router as trust_router  # noqa: E402

app.include_router(trust_router)

# M32 billing: plans from config, five-state machine, signed webhooks.
from src.api.billing import router as billing_router  # noqa: E402

app.include_router(billing_router)

# Chat UI: the standalone interface from chat-ui/ is the front door at "/".
# Only its HTML and compiled script are exposed; baseline screenshots, docs
# and TypeScript sources stay private. The directory can be overridden for a
# packaged bundle with TRINITY_CHAT_UI_DIR.
_chat_ui_dir = Path(
    os.getenv(
        "TRINITY_CHAT_UI_DIR",
        str(Path(__file__).resolve().parent.parent / "chat-ui"),
    )
)
_chat_ui_html = _chat_ui_dir / "chatbot.ui.html"
_chat_ui_js = _chat_ui_dir / "chatbot.ui.js"
if _chat_ui_html.is_file() and _chat_ui_js.is_file():
    from fastapi.responses import FileResponse

    @app.get("/", include_in_schema=False)
    def chat_ui() -> FileResponse:
        return FileResponse(str(_chat_ui_html), media_type="text/html")

    @app.get("/chatbot.ui.js", include_in_schema=False)
    def chat_ui_script() -> FileResponse:
        return FileResponse(str(_chat_ui_js), media_type="text/javascript")

    log.info("chat ui served", extra={"ctx": {"dir": str(_chat_ui_dir)}})

# Packaged mode: TRINITY_UI_DIR points at the Next.js static export
# (frontend `out/`), which this process then serves under "/app". That makes
# the shipped application a single Python process -- no Node runtime,
# no second port, and the UI's same-origin /api base just works. The
# mount is registered after the router so every API route keeps
# priority, and it is skipped when unset or the directory is missing
# (development never serves a half-present UI dir).
_ui_dir = os.getenv("TRINITY_UI_DIR", "")
if _ui_dir and Path(_ui_dir).is_dir():
    from fastapi.staticfiles import StaticFiles

    class _StaticHtml(StaticFiles):
        """StaticFiles(html=True) serves directory/index.html and, when
        404.html exists (Next.js exports one), returns a 404 FileResponse
        for unknown paths — it never maps /chat to chat.html, and Next.js
        exports every page as a standalone .html file. So inspect the
        produced response: on a 404 for an extensionless path, retry with
        the .html suffix and take it only when it succeeds."""

        async def get_response(self, path, scope):
            response = await super().get_response(path, scope)
            if response.status_code == 404 and path and not path.endswith(".html"):
                retry = await super().get_response(path + ".html", scope)
                if retry.status_code == 200:
                    return retry
            return response

    app.mount("/app", _StaticHtml(directory=_ui_dir, html=True), name="ui")
    log.info("static ui served", extra={"ctx": {"dir": _ui_dir, "path": "/app"}})
