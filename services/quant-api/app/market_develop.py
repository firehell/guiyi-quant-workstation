"""Local market reader owned by the develop Web process, using this checkout's API."""
import os
from pathlib import Path
import socket
import sys


def main():
    if sys.argv[1:] != ["serve"]:
        from app.private_settings import load_private_readonly_settings, read_only_dependency_environment

        directory = Path.home() / 'Library/Application Support/GuiyiQuant'
        market_profile = directory / 'market-minute.env'
        # Before a formal minute profile is installed, the existing authoritative
        # Catalog still supplies historical reads. The minute Redis fence excludes
        # the predecessor's observations.
        values, _ = load_private_readonly_settings(market_profile if market_profile.is_file() else directory / 'project.env')
        dependencies = read_only_dependency_environment(values)
        env = {**os.environ, **{k: dependencies[k] for k in (
            "DATABASE_URL", "REDIS_URL", "GUIYI_CANONICAL_DATA_ROOT", "PGOPTIONS",
        )}, "GUIYI_MARKET_SOURCE": "rqdata_minute"}
        # The settings parser imports provider types. Import all DB/Redis singletons
        # in a fresh interpreter after installing the read-only dependency settings.
        os.execve(sys.executable, [sys.executable, "-m", "app.market_develop", "serve"], env)

    import asyncio
    import uvicorn
    from sqlalchemy import text
    from app.db.session import engine
    from app.main import app

    with engine.connect() as connection:
        if connection.scalar(text("SHOW default_transaction_read_only")) != "on":
            raise SystemExit("DEVELOP_MARKET_READ_ONLY_REQUIRED")

    # Keep the native middleware, session factories, WebSocket binding and read
    # contracts. Worker lifespans and write routes belong to their existing owners.
    roots = ("/api/market/", "/api/v1/market/", "/api/v1/reference-trading/", "/api/v1/newow/backtests/")
    from starlette.responses import Response

    async def read_market(scope, receive, send):
        path = scope.get("path", "")
        if ((path.startswith(roots) or path == "/api/v1/trade-journal/observations")
                and (scope["type"] == "websocket" or scope.get("method") in {"GET", "HEAD"})):
            await app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await Response(status_code=404)(scope, receive, send)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        print(f"MARKET_DEVELOP_PORT={listener.getsockname()[1]}", flush=True)
        server = uvicorn.Server(uvicorn.Config(read_market, lifespan="off", access_log=False))
        asyncio.run(server.serve(sockets=[listener]))


if __name__ == "__main__":
    main()
