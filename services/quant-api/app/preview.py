"""Explicit, local candidate reader. Never compose the normal application."""

from collections.abc import Callable, Generator
from datetime import UTC, datetime
import os
import re
import subprocess
from urllib.parse import parse_qsl, urlencode

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.env import PROJECT_ROOT
from app.db.readonly import readonly_transaction
from app.market_data.newow.product_release import (
    HOURLY_PRODUCT_PREVIEW_SYMBOLS,
    INTRADAY_BATCH_PREVIEW_SYMBOLS,
    INTRADAY_SINGLE_PREVIEW_SYMBOLS,
    PD_PT_HOURLY_PREVIEW_SYMBOLS,
)


PREVIEW_PATHS = frozenset(
    {
        "/api/preview/identity",
        "/api/v1/market/bars/page",
        "/api/v1/market/minute-session",
        "/api/v1/market/dominants",
        "/api/v1/market/product-directory",
        "/api/v1/market/research/home-overview",
    }
)
_LOCAL_CANDIDATE_ORIGIN = re.compile(r"^http://127\.0\.0\.1:801[012]$")
DEFAULT_CANDIDATE_ORIGIN = "http://127.0.0.1:8010"
DEFAULT_STATUS_ORIGIN = "http://127.0.0.1:8000"


def _preview_path_allowed(path: str) -> bool:
    return path in PREVIEW_PATHS


def _instant(value: str | None) -> datetime:
    try:
        parsed = datetime.fromisoformat(value or "")
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(UTC)
    except (ValueError, TypeError):
        raise ValueError("PREVIEW_CUTOFF_INVALID") from None


def _code_sha() -> str:
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        raise ValueError("PREVIEW_CODE_IDENTITY_UNAVAILABLE") from None
    if re.fullmatch(r"[0-9a-f]{40}", sha) is None:
        raise ValueError("PREVIEW_CODE_IDENTITY_UNAVAILABLE")
    return sha


def _hourly_preview_products() -> frozenset[str] | None:
    raw = os.getenv("GUIYI_HOURLY_PREVIEW_PRODUCTS", "")
    items = frozenset(
        part.strip().lower()
        for part in raw.split(",")
        if re.fullmatch(r"[a-z]{1,8}", part.strip().lower() or "")
    ) & HOURLY_PRODUCT_PREVIEW_SYMBOLS
    if items & PD_PT_HOURLY_PREVIEW_SYMBOLS and items != PD_PT_HOURLY_PREVIEW_SYMBOLS:
        raise ValueError("PREVIEW_SCOPE_INVALID")
    return items or None


def _intraday_preview_products() -> frozenset[str] | None:
    """Explicit batch allowlist; reject malformed or expanded scopes in full."""
    raw = os.getenv("GUIYI_INTRADAY_PREVIEW_PRODUCTS")
    legacy = os.getenv("GUIYI_INTRADAY_PREVIEW_PRODUCT")
    if raw is None:
        if legacy is None:
            return None
        if legacy != "rb":
            raise ValueError("PREVIEW_SCOPE_INVALID")
        return frozenset({"rb"})
    parts = [part.strip().lower() for part in raw.split(",")]
    items = frozenset(parts)
    if (not all(parts) or len(items) != len(parts)
        or not (items <= INTRADAY_BATCH_PREVIEW_SYMBOLS
                or (len(items) == 1 and items <= INTRADAY_SINGLE_PREVIEW_SYMBOLS))
        or (legacy is not None and (legacy != "rb" or items != {"rb"}))):
        raise ValueError("PREVIEW_SCOPE_INVALID")
    return items


def _candidate_origin() -> str:
    raw = os.getenv("GUIYI_PREVIEW_CANDIDATE_ORIGIN") or DEFAULT_CANDIDATE_ORIGIN
    if _LOCAL_CANDIDATE_ORIGIN.fullmatch(raw) is None:
        raise ValueError("PREVIEW_CANDIDATE_ORIGIN_INVALID")
    return raw


def create_preview_app(
    *,
    enabled: bool | None = None,
    as_of: str | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> FastAPI:
    """Default off; fixed cutoff or explicit wall-clock W1 preview only."""
    if not (
        enabled if enabled is not None else os.getenv("GUIYI_CANDIDATE_PREVIEW") == "1"
    ):
        raise ValueError("PREVIEW_DISABLED")
    default_weekly = os.getenv("GUIYI_PREVIEW_DEFAULT_WEEKLY") == "1"
    configured_as_of = as_of if as_of is not None else os.getenv("GUIYI_PREVIEW_AS_OF")
    if default_weekly and configured_as_of:
        raise ValueError("PREVIEW_CUTOFF_INVALID")
    cutoff = None if default_weekly else _instant(configured_as_of)
    if cutoff is not None and cutoff > datetime.now(UTC):
        raise ValueError("PREVIEW_CUTOFF_INVALID")
    code_sha = _code_sha()
    candidate_origin = _candidate_origin()

    from app.api import market
    from app.db.session import SessionLocal, get_db

    factory = session_factory or SessionLocal
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def readonly_db() -> Generator[Session]:
        with factory() as session, readonly_transaction(session):
            yield session

    app.dependency_overrides[get_db] = readonly_db

    @app.middleware("http")
    async def enforce_preview(request: Request, call_next):
        raw_path = request.scope.get("raw_path", b"").decode("ascii", errors="replace")
        if request.method != "GET" or not _preview_path_allowed(raw_path):
            return JSONResponse(
                status_code=403, content={"detail": {"code": "PREVIEW_ROUTE_FORBIDDEN"}}
            )
        try:
            query = parse_qsl(
                request.scope["query_string"].decode("ascii"), keep_blank_values=True
            )
            if len({key for key, value in query}) != len(query):
                raise ValueError
            values = dict(query)
            intraday_products = _intraday_preview_products()
            hourly_products = _hourly_preview_products()
            au_period_preview = (
                os.getenv("GUIYI_AU_PERIOD_PREVIEW") == "1" and hourly_products is None
            )
            if raw_path == "/api/v1/market/minute-session":
                products = intraday_products or hourly_products or ({"au"} if au_period_preview else None)
                if products and values.get("symbol", "") not in products:
                    return JSONResponse(status_code=403, content={"detail": {"code": "PREVIEW_PRODUCT_OUT_OF_SCOPE"}})
            if intraday_products and raw_path == "/api/v1/market/bars/page":
                if (values.get("symbol", "").lower() not in intraday_products
                    or values.get("series_kind") != "actual_dominant"
                    or values.get("contract") is not None):
                    return JSONResponse(status_code=403, content={"detail": {"code": "PREVIEW_PRODUCT_OUT_OF_SCOPE"}})
            if raw_path == "/api/v1/market/bars/page":
                request_cutoff = cutoff or datetime.now(UTC)
                requested = _instant(values["before"]) if "before" in values else request_cutoff
                values["before"] = min(requested, request_cutoff).isoformat()
                request.scope["query_string"] = urlencode(values).encode("ascii")
            request.state.candidate_preview_as_of = cutoff or datetime.now(UTC)
            request.state.au_period_preview = au_period_preview
            request.state.hourly_preview_products = hourly_products
        except (ValueError, UnicodeError):
            return JSONResponse(
                status_code=422, content={"detail": {"code": "PREVIEW_QUERY_INVALID"}}
            )
        try:
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response
        except Exception:
            return JSONResponse(
                status_code=503,
                content={"detail": {"code": "PREVIEW_QUERY_UNAVAILABLE"}},
            )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _error):
        return JSONResponse(
            status_code=422, content={"detail": {"code": "PREVIEW_QUERY_INVALID"}}
        )

    @app.get("/api/preview/identity")
    def identity():
        return {
            "mode": "local_candidate_readonly",
            "code_sha": code_sha,
            "as_of": cutoff.isoformat() if cutoff is not None else None,
            "default_weekly": default_weekly,
            "realtime": False,
            "candidate_origin": candidate_origin,
            "status_origin": DEFAULT_STATUS_ORIGIN,
            "cutoff_scope": "bars; home_projection_and_dominants_have_own_timestamps",
        }

    app.include_router(market.router)
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_preview_app(), host="127.0.0.1", port=8010, access_log=False)
