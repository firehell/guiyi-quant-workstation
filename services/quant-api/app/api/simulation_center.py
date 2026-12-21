"""Read-only SimNow and local Paper evidence. Account hosts run separately."""

import os
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import AwareDatetime
import psycopg

from app.simulation_center import SIMULATION_CENTER_VERSION
from app.simulation_center.config import ACCOUNT_ALIAS
from app.simulation_center.htdy_daily import read_comparison
from app.simulation_center.htdy_paper import read_paper
from app.simulation_center.readback import ReadbackError
from app.simulation_center.store import SOURCE, read_workstation
from app.services.simulation_evidence import read_fill_sample, read_sample

router = APIRouter(prefix="/api/v1/simulations", tags=["simulation-center"])

Alias = Annotated[str | None, Query(pattern=ACCOUNT_ALIAS)]
Cursor = Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}:[A-Z]+:[0-9A-Za-z_-]{1,32}$")]


@router.get("")
def workstation(account: Alias = None, before: Cursor = None, days: Literal["5", "20"] | None = None):
    dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
    if before and account is None:
        raise HTTPException(422, detail={"code": "ACCOUNT_REQUIRED_FOR_CURSOR"})
    if not dsn:
        return {"version": SIMULATION_CENTER_VERSION, "source": SOURCE, "status": "NOT_CONFIGURED",
                "accounts": [], "selected": None,
                "readback": None, "equity": [], "fills": [], "next_fill": None,
                **({"daily_equity": []} if days is not None else {})}
    try:
        options = {} if days is None else {"days": int(days)}
        return {"version": SIMULATION_CENTER_VERSION, **read_workstation(dsn, account, before, **options)}
    except LookupError:
        raise HTTPException(404, detail={"code": "SIMULATION_ACCOUNT_NOT_FOUND"}) from None
    except psycopg.Error:
        raise HTTPException(503, detail={"code": "SIMULATION_READ_UNAVAILABLE"}) from None


@router.get("/option-paper")
def option_accounts():
    from app.simulation_center.option_workspace import read_options

    try:
        return {"version": SIMULATION_CENTER_VERSION, **read_options()}
    except FileNotFoundError:
        raise HTTPException(404, detail={"code": "OPTION_PAPER_NOT_FOUND"}) from None
    except (OSError, sqlite3.Error, ArithmeticError, ValueError, TypeError, LookupError, AttributeError):
        raise HTTPException(503, detail={"code": "OPTION_PAPER_UNVERIFIED"}) from None


@router.get("/htdy-paper/FOUR644/comparison")
def four_comparison():
    try:
        return {"version": SIMULATION_CENTER_VERSION, **read_comparison()}
    except (OSError, sqlite3.Error, ArithmeticError, ValueError, TypeError, LookupError, AttributeError):
        raise HTTPException(503, detail={"code": "HTDY_COMPARISON_UNVERIFIED"}) from None


@router.get("/htdy-paper/{group}")
def paper_account(group: Literal["FOUR644"], before: Annotated[int | None, Query(gt=0)] = None,
                  include_example: bool = False):
    try:
        return {"version": SIMULATION_CENTER_VERSION, **read_paper(group, before, include_example=include_example)}
    except FileNotFoundError:
        raise HTTPException(404, detail={"code": "HTDY_PAPER_NOT_FOUND"}) from None
    except (OSError, sqlite3.Error, ArithmeticError, ValueError, TypeError, LookupError, AttributeError):
        raise HTTPException(503, detail={"code": "HTDY_PAPER_UNVERIFIED"}) from None


@router.get("/samples/{account}")
def sample(account: Annotated[str, Path(pattern=ACCOUNT_ALIAS)], observed_at: AwareDatetime):
    return _exact_sample(read_sample, account, observed_at)


@router.get("/fills/{account}/sample")
def fill_sample(account: Annotated[str, Path(pattern=ACCOUNT_ALIAS)], fill: Cursor):
    if fill is None:
        raise HTTPException(422, detail={"code": "SIMULATION_FILL_REQUIRED"})
    return _exact_sample(read_fill_sample, account, fill)


def _exact_sample(read, account, identity):
    dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
    if not dsn:
        raise HTTPException(503, detail={"code": "SIMULATION_READER_NOT_CONFIGURED"})
    try:
        return read(dsn, account, identity)
    except KeyError:
        raise HTTPException(409, detail={"code": "SIMULATION_SAMPLE_UNVERIFIED"}) from None
    except LookupError:
        raise HTTPException(404, detail={"code": "SIMULATION_SAMPLE_NOT_FOUND"}) from None
    except ReadbackError as exc:
        code = "SIMULATION_FILL_LINK_UNVERIFIED" if str(exc) == "SIMULATION_FILL_LINK_UNVERIFIED" else "SIMULATION_SAMPLE_UNVERIFIED"
        raise HTTPException(409, detail={"code": code}) from None
    except (ValueError, TypeError, psycopg.Error):
        raise HTTPException(503, detail={"code": "SIMULATION_SAMPLE_UNVERIFIED"}) from None
