"""Local read-only API owned by the develop Web process."""
import os
from pathlib import Path
import socket
import sys
from urllib.parse import urlsplit


LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1'}


def validate_readers(readers):
    """Validate each local profile in its consumer's format, without opening a connection."""
    from psycopg import ProgrammingError
    from psycopg.conninfo import conninfo_to_dict
    from app.api.workstation_settings import READER, ARCHIVE_READER
    from app.services.newow_backtest_results import ResultStore, ResultStoreError

    try:
        if READER in readers:
            connection = conninfo_to_dict(readers[READER])
            if (connection.get('host') not in LOCAL_HOSTS
                    or connection.get('hostaddr', connection['host']) not in LOCAL_HOSTS
                    or 'service' in connection):
                raise SystemExit('DEVELOP_LOCAL_READER_REQUIRED')
        if ARCHIVE_READER in readers:
            ResultStore(readers[ARCHIVE_READER]).close()
    except (ProgrammingError, ResultStoreError, ValueError, TypeError):
        raise SystemExit('DEVELOP_LOCAL_READER_REQUIRED') from None


def main():
    if sys.argv[1:] != ["serve"]:
        from sqlalchemy.engine import make_url
        from app.api.workstation_settings import READERS, PROFILE, api_profile
        from app.private_settings import load_private_readonly_settings, read_only_dependency_environment

        directory = Path.home() / 'Library/Application Support/GuiyiQuant'
        market_profile = directory / 'market-minute.env'
        # Before a formal minute profile is installed, the existing authoritative
        # Catalog still supplies historical reads. The minute Redis fence excludes
        # the predecessor's observations.
        values, _ = load_private_readonly_settings(market_profile if market_profile.is_file() else directory / 'project.env')
        dependencies = read_only_dependency_environment(values)
        database = make_url(dependencies['DATABASE_URL'])
        redis = urlsplit(dependencies['REDIS_URL'])
        if (database.host not in LOCAL_HOSTS or {'host', 'hostaddr', 'service'} & database.query.keys()
                or redis.scheme not in {'redis', 'rediss'} or redis.hostname not in LOCAL_HOSTS
                or redis.query):
            raise SystemExit('DEVELOP_LOCAL_DATA_REQUIRED')
        readers = api_profile(directory)[0] if (directory / PROFILE).is_file() else {}
        validate_readers(readers)
        env = {**os.environ, **{k: dependencies[k] for k in (
            "DATABASE_URL", "REDIS_URL", "GUIYI_CANONICAL_DATA_ROOT", "PGOPTIONS",
        )}, "GUIYI_MARKET_SOURCE": "rqdata_minute"}
        for key in READERS:
            env[key] = readers.get(key, '')
        env['GUIYI_BACKTEST_STORE'] = str(Path(__file__).resolve().parents[3] / '.run/backtest-preview/runs.sqlite3')
        # The settings parser imports provider types. Import all DB/Redis singletons
        # in a fresh interpreter after installing the read-only dependency settings.
        os.execve(sys.executable, [sys.executable, "-m", "app.market_develop", "serve"], env)

    import asyncio
    import uvicorn
    from sqlalchemy import text
    from app.db.session import engine
    from app.main import app

    app.state.develop_readonly = True

    with engine.connect() as connection:
        if connection.scalar(text("SHOW default_transaction_read_only")) != "on":
            raise SystemExit("DEVELOP_MARKET_READ_ONLY_REQUIRED")

    # Use the checkout's routers without starting workers or admitting writes.
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse, Response
    from pyarrow import ArrowException
    from app.market_data.develop_night_repair import read_night_repair

    repair_path = Path(__file__).resolve().parents[3] / '.run/develop-night-repair/current.parquet'

    async def read_market(scope, receive, send):
        path = scope.get("path", "")
        if scope['type'] == 'websocket':
            await app(scope, receive, send)
            return

        async def send_local(message):
            if message['type'] == 'http.response.start':
                message['headers'] = [*message.get('headers', ()), (b'x-guiyi-api-source', b'develop-local')]
            await send(message)

        if scope.get('method') not in {'GET', 'HEAD'}:
            response = JSONResponse({'code': 'DEVELOP_READ_ONLY'}, status_code=405, headers={'Allow': 'GET, HEAD'})
        elif path == '/api/v1/market/develop/night-repair':
            try:
                snapshot = await run_in_threadpool(read_night_repair, repair_path)
                response = JSONResponse(snapshot, headers={'Cache-Control': 'no-store'})
            except FileNotFoundError:
                response = JSONResponse({'code': 'DEVELOP_NIGHT_REPAIR_UNAVAILABLE'}, status_code=404)
            except (ArrowException, OSError, TypeError, ValueError):
                response = JSONResponse({'code': 'DEVELOP_NIGHT_REPAIR_INVALID'}, status_code=422)
        elif path in {'/api/health', '/healthz'}:
            response = JSONResponse({'version': app.version, 'status': 'ok', 'service': 'guiyi-quant-api',
                                     'readonly': True, 'preview': True,
                                     'checkout_commit': os.getenv('GUIYI_DEVELOP_CHECKOUT_COMMIT')})
        elif path.startswith('/api/'):
            await app(scope, receive, send_local)
            return
        else:
            response = Response(status_code=404)
        await response(scope, receive, send_local)

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", int(os.getenv("GUIYI_DEVELOP_MARKET_PORT", "0"))))
        listener.listen()
        print(f"MARKET_DEVELOP_PORT={listener.getsockname()[1]}", flush=True)
        server = uvicorn.Server(uvicorn.Config(
            read_market, lifespan="off", access_log=False, timeout_graceful_shutdown=3,
        ))
        asyncio.run(server.serve(sockets=[listener]))


if __name__ == "__main__":
    main()
