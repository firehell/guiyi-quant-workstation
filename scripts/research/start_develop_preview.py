"""Own the isolated backtest and research services for the develop Web preview."""
from contextlib import ExitStack, closing, contextmanager
import io
import json
import os
from pathlib import Path
from select import select
import signal
import socket
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".run/research-preview"
BACKTEST_ARCHIVE = ROOT / ".run/backtest-preview/runs.sqlite3"
# This revision supplied both the preview API and the current research Web pages.
REVISION = "163fd9539219e7e75fca0c7890329fdd54ea7cbe"
PREVIEW_DATABASE = "postgresql+psycopg://postgres@127.0.0.1:15478/guiyi_research_preview"
CONTAINER = "guiyi-research-preview-d12c"
DATABASE_VOLUME = "guiyi-research-preview-data"
DOCKER = ("/usr/local/bin/docker", "--host", f"unix://{Path.home() / '.docker/run/docker.sock'}")
stopping = False


def request_stop(_signal, _frame):
    global stopping
    stopping = True


def check_stopping():
    if stopping:
        raise SystemExit(0)


def docker(*args):
    return subprocess.check_output(
        [*DOCKER, *args], text=True, stderr=subprocess.DEVNULL, timeout=15,
    ).strip()


@contextmanager
def research_database():
    result = docker("inspect", "--type", "container", "--format",
                    "{{.Id}}\n{{.Config.Image}}\n{{json .HostConfig.PortBindings}}\n"
                    "{{json .Mounts}}\n{{.HostConfig.AutoRemove}}\n{{.State.Running}}", CONTAINER)
    identity, image, ports, mounts, auto_remove, running = result.splitlines()
    if (image != "postgres:16-alpine" or auto_remove != "false"
            or json.loads(ports) != {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "15478"}]}
            or not any(mount["Type"] == "volume" and mount["Name"] == DATABASE_VOLUME
                       and mount["Destination"] == "/var/lib/postgresql/data"
                       for mount in json.loads(mounts))):
        raise ValueError("DEVELOP_RESEARCH_CONTAINER_IDENTITY_INVALID")
    owned = running == "false"
    if owned:
        docker("start", identity)
    try:
        engine = create_engine(PREVIEW_DATABASE, connect_args={"connect_timeout": 2})
        try:
            deadline = time.monotonic() + 15
            while True:
                check_stopping()
                try:
                    with engine.connect() as connection:
                        if connection.scalar(text("SELECT to_regclass('statistics_research_tasks')")) is None:
                            raise ValueError("DEVELOP_RESEARCH_INDEX_MISSING")
                    break
                except OperationalError:
                    if time.monotonic() >= deadline:
                        raise ValueError("DEVELOP_RESEARCH_DATABASE_NOT_READY") from None
                    time.sleep(0.2)
        finally:
            engine.dispose()
        yield
    finally:
        if owned:
            docker("stop", "--timeout", "8", identity)


@contextmanager
def backtest_process():
    with subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "backtest"],
        stdout=subprocess.PIPE, start_new_session=True,
    ) as child:
        try:
            deadline = time.monotonic() + 18
            while time.monotonic() < deadline:
                check_stopping()
                if not select([child.stdout], [], [], 0.2)[0]:
                    continue
                line = child.stdout.readline()
                if line == b"RESEARCH_DEVELOP_READY=8002\n":
                    break
                if not line:
                    raise ValueError("DEVELOP_RESEARCH_BACKTEST_START_FAILED")
            else:
                raise ValueError("DEVELOP_RESEARCH_BACKTEST_START_TIMEOUT")
            yield
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=16)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def preview_source():
    source = STATE / REVISION
    if source.is_dir():
        return source
    paths = ("scripts/research/serve_center_preview.py", "services/quant-api",
             "services/research-worker", "packages/quant-core")
    archive = subprocess.check_output(
        ["git", "archive", REVISION, *paths], cwd=ROOT, stderr=subprocess.DEVNULL,
    )
    with TemporaryDirectory(dir=STATE, prefix="source-") as temporary:
        staging = Path(temporary) / "checkout"
        with tarfile.open(fileobj=io.BytesIO(archive)) as files:
            files.extractall(staging, filter="data")
        staging.rename(source)
    return source


def dependency_settings(source):
    sys.path[:0] = [str(source / path) for path in (
        "services/quant-api", "packages/quant-core", "scripts/research",
    )]
    from app.db.url import normalize_database_url
    from app.private_settings import load_private_readonly_settings, read_only_dependency_environment

    values, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    deps = read_only_dependency_environment(values)
    catalog = make_url(normalize_database_url(deps["DATABASE_URL"])).update_query_dict({
        "options": "-c default_transaction_read_only=on",
    })
    os.environ.update(
        DATABASE_URL=catalog.render_as_string(hide_password=False),
        REDIS_URL=deps["REDIS_URL"],
        GUIYI_CANONICAL_DATA_ROOT=deps["GUIYI_CANONICAL_DATA_ROOT"],
    )
    return catalog


def create_preview():
    catalog = dependency_settings(preview_source())
    os.environ.update(
        GUIYI_RESEARCH_PREVIEW_DATABASE_URL=PREVIEW_DATABASE,
        GUIYI_RESEARCH_PREVIEW_STATE=str(STATE),
        GUIYI_RESEARCH_PREVIEW_NATIVE_READ_PORT="8002",
    )
    with closing(create_engine(catalog).connect()) as connection:
        if connection.scalar(text("SHOW default_transaction_read_only")) != "on":
            raise ValueError("DEVELOP_RESEARCH_CATALOG_READ_ONLY_REQUIRED")
    from serve_center_preview import create_app
    return create_app()


def create_backtest_preview():
    dependency_settings(ROOT)
    from fastapi import FastAPI

    from app.api.backtest_center import router as backtests, workstation_lifespan
    from app.api.backtest_experiments import router as experiments
    from app.api.workstation_settings import PLUS, profile

    settings, _ = profile(Path.home() / "Library/Application Support/GuiyiQuant/workstation-api.json")
    os.environ.update({key: settings[key] for key in PLUS if key in settings})
    os.environ["GUIYI_BACKTEST_STORE"] = str(BACKTEST_ARCHIVE)
    app = FastAPI(lifespan=workstation_lifespan)
    app.include_router(backtests)
    app.include_router(experiments)
    return app


class PreviewServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            print(f"RESEARCH_DEVELOP_READY={self.config.port}", flush=True)


def serve(port, factory):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        app = factory()
        check_stopping()
        PreviewServer(uvicorn.Config(
            app, host="127.0.0.1", port=port, access_log=False, timeout_graceful_shutdown=5,
        )).run(
            sockets=[listener],
        )


if __name__ == "__main__":
    try:
        if not BACKTEST_ARCHIVE.is_file():
            raise ValueError("DEVELOP_RESEARCH_BACKTEST_ARCHIVE_MISSING")
        if sys.argv[1:] == ["backtest"]:
            serve(8002, create_backtest_preview)
        else:
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, request_stop)
            with ExitStack() as dependencies:
                dependencies.enter_context(research_database())
                dependencies.enter_context(backtest_process())
                serve(8013, create_preview)
    except Exception as error:
        code = str(error) if isinstance(error, ValueError) and str(error).startswith("DEVELOP_RESEARCH_") else type(error).__name__
        if isinstance(error, OSError):
            code = f"{code} errno={error.errno}"
        raise SystemExit(f"DEVELOP_RESEARCH_START_FAILED: {code}") from None
