"""Local-only, explicitly requested HTDY research. No SimNow calls or activation."""

import os
import re
import subprocess
import sys
from threading import Lock, Thread
from typing import Annotated

from app.api.local_write import require_workstation_origin
from app.api.workstation_settings import PLUS, PROFILE, profile
from app.backtest_center.codec import digest, encode
from app.core.env import PROJECT_ROOT
from app.research_center.htdy_portfolios import (
    ARCHIVE,
    NATIVE,
    NATIVE_POLICY,
    OUTPUT,
    PRODUCTS,
    READ_ERRORS,
    PortfolioConfig,
    frozen_bundle,
    publish,
    reports,
    require,
)
from app.research_result_files import safe_result_root
from app.runtime_handover import runtime_directory
from fastapi import APIRouter, HTTPException, Request
from fastapi import Path as Parameter

router = APIRouter(
    prefix="/api/v1/statistics-research/htdy-portfolios", tags=["statistics-research"]
)
RUNNER = PROJECT_ROOT / "scripts/research/htdy_portfolio.py"
_guard = Lock()
_jobs: dict[str, dict] = {}


def can_create():
    # Only a local checkout with the frozen data and the dedicated Plus wrapper.
    try:
        frozen_bundle(OUTPUT)
        safe_result_root(OUTPUT / NATIVE)
        root = safe_result_root(OUTPUT / ARCHIVE).parent
        archive = safe_result_root(OUTPUT / "htdy60-43-3y-20261215")
        paths = [
            RUNNER,
            RUNNER.with_name("htdy_portfolio_native.py"),
            RUNNER.with_name("htdy_portfolio_risk.py"),
            archive / "archive_cost.py",
        ]
        paths.extend(
            safe_result_root(root / freq) / (p + ".json")
            for freq in ("5m", "15m", "30m", "60m")
            for p in PRODUCTS
        )
        if not all(path.is_file() and path.resolve() == path for path in paths):
            return False
        settings, _ = profile(runtime_directory() / PROFILE)
        return PLUS <= settings.keys()

    except READ_ERRORS:
        return False


def execute(config):
    env = {
        key: os.environ[key]
        for key in ("HOME", "PATH", "LANG", "TMPDIR", "TZ")
        if key in os.environ
    }
    env.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        PYTHONPATH=os.pathsep.join(
            str(PROJECT_ROOT / s)
            for s in (
                ".",
                "services/quant-api",
                "packages/quant-core",
                "scripts/research",
            )
        ),
    )
    result = subprocess.run(
        [sys.executable, "-B", str(RUNNER), "--config", encode(config)],
        cwd=PROJECT_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=True,
        timeout=1800,
    )
    match = re.fullmatch(
        r"DONE (U[123]) ([0-9a-f]{64})", result.stdout.strip().splitlines()[-1]
    )
    require(match and match[1] == "U" + str(config["slip"]))
    label, uid = match.groups()
    publish(OUTPUT, label, uid, NATIVE, config)
    return uid


def _worker(key, config):
    try:
        update = dict(status="completed", run_id=execute(config), error=None)
    except subprocess.TimeoutExpired:
        update = dict(status="failed", error="HTDY_PORTFOLIO_TIMEOUT")
    except subprocess.CalledProcessError:
        update = dict(status="failed", error="HTDY_PORTFOLIO_EXECUTION_FAILED")
    except Exception:
        # Never forward the local process output or a private filesystem path.
        update = dict(status="failed", error="HTDY_PORTFOLIO_UNVERIFIED")
    with _guard:
        _jobs[key].update(**update)


@router.get("")
def index():
    try:
        items, unavailable = reports(OUTPUT)
    except READ_ERRORS:
        raise HTTPException(409, detail={"code": "HTDY_ARCHIVE_UNSAFE"}) from None
    with _guard:
        jobs = [dict(row) for row in _jobs.values()]
    return dict(
        items=items, unavailable=unavailable, jobs=jobs, can_create=can_create()
    )


@router.get("/{run_id}")
def report(run_id: Annotated[str, Parameter(pattern="^[0-9a-f]{64}$")]):
    try:
        items, unavailable = reports(OUTPUT, run_id)
        require(not unavailable)
    except READ_ERRORS:
        raise HTTPException(409, detail={"code": "HTDY_PORTFOLIO_UNVERIFIED"}) from None
    if not items:
        raise HTTPException(404, detail={"code": "HTDY_PORTFOLIO_NOT_FOUND"})
    return items[0]


@router.post("", status_code=202)
def submit(request: Request, body: PortfolioConfig):
    require_workstation_origin(request, "HTDY_ORIGIN_DENIED")
    if not request.client or request.client.host not in (
        "localhost",
        "127.0.0.1",
        "::1",
    ):
        raise HTTPException(403, detail={"code": "LOCAL_RESEARCH_ONLY"})
    if not can_create():
        raise HTTPException(409, detail={"code": "HTDY_INPUTS_UNAVAILABLE"})
    config = body.model_dump()
    key = digest([NATIVE_POLICY, config])
    with _guard:
        if (prior := _jobs.get(key)) and prior["status"] == "running":
            return dict(prior)
        if any(row["status"] == "running" for row in _jobs.values()):
            raise HTTPException(409, detail={"code": "HTDY_PORTFOLIO_BUSY"})
        job = dict(job_id=key, status="running", config=config, run_id=None, error=None)
        _jobs[key] = job
        try:
            Thread(
                target=_worker,
                args=(key, config),
                name="htdy-plus-research",
                daemon=False,
            ).start()
        except RuntimeError:
            del _jobs[key]
            raise HTTPException(
                503, detail={"code": "HTDY_WORKER_UNAVAILABLE"}
            ) from None
        return dict(job)
