"""Local develop API for read-only chart queries; no Runtime switch."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from app.services.newow_reference_mode import after_market_only, market_foundation_isolated
from app.private_settings import PrivateSettingsError, load_private_readonly_settings


def _validate_market_foundation_preview():
    from sqlalchemy.engine import make_url

    from app.db.url import normalize_database_url
    from app.market_data.market_archive import require_isolated_archive

    try:
        require_isolated_archive(
            make_url(normalize_database_url(os.environ["DATABASE_URL"])),
            os.environ["REDIS_URL"],
            Path(os.environ["GUIYI_CANONICAL_DATA_ROOT"]),
        )
    except (OSError, ValueError, KeyError):
        raise SystemExit("MARKET_FOUNDATION_ISOLATION_REQUIRED") from None


def create_develop_app():
    if market_foundation_isolated():
        _validate_market_foundation_preview()
    from app.main import app
    if after_market_only():
        return app
    app.state.develop_canonical_chart_readonly = True
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('api',))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    if market_foundation_isolated():
        if args.command != 'api':
            raise SystemExit("MARKET_FOUNDATION_AFTER_MARKET_ONLY")
        _validate_market_foundation_preview()
        import uvicorn
        uvicorn.run('app.develop_preview:create_develop_app', factory=True,
                    host='127.0.0.1', port=8002, workers=1)
        return
    try:
        settings, _ = load_private_readonly_settings(
            Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    except PrivateSettingsError:
        raise SystemExit('DEVELOP_PRIVATE_SETTINGS_UNAVAILABLE') from None
    # Same dependency URL normalization as the existing local service launcher.
    redis_url = settings.get('REDIS_URL', '')
    if not redis_url or redis_url == 'redis://127.0.0.1:6379/0':
        password = settings.get('REDIS_PASSWORD') or settings.get('POSTGRES_PASSWORD')
        if not password:
            raise SystemExit('DEVELOP_REDIS_SETTINGS_UNAVAILABLE')
        redis_url = f'redis://:{password}@127.0.0.1:6379/0'
    os.environ.update({key: settings[key] for key in (
        'DATABASE_URL', 'GUIYI_CANONICAL_DATA_ROOT')})
    os.environ['REDIS_URL'] = redis_url
    os.environ['GUIYI_SUBING_DECISION_RESULTS_ROOT'] = str(root / 'output/subing-workbench-20261104/registered')
    from app.market_data.rqdata_adapter import RQDATA_PROVIDER_SETTINGS
    os.environ.update({key: settings[key] for key in RQDATA_PROVIDER_SETTINGS if key in settings})
    import uvicorn
    uvicorn.run('app.develop_preview:create_develop_app', factory=True,
                host='127.0.0.1', port=8002, workers=1)


if __name__ == '__main__':
    main()
