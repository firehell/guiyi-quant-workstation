"""Read-only checks before the supervised Paper process opens an owner lock."""

from app.private_settings import read_private_settings_content
from app.subing_portfolio_paths import STATE_ROOT


def require_minute_profile():
    raw = read_private_settings_content(STATE_ROOT.parent / "market-minute.env")
    markers = [line for line in raw.splitlines() if line.lstrip().startswith(b"# guiyi-market-source:")]
    if markers != [b"# guiyi-market-source: rqdata_minute"]:
        raise ValueError("PORTFOLIO_FORMAL_MARKET_SETTINGS_UNPROVEN")


if __name__ == "__main__":
    try:
        require_minute_profile()
    except ValueError:
        raise SystemExit("PORTFOLIO_FORMAL_MARKET_SETTINGS_UNPROVEN") from None


# Exact reviewed successor of the interrupted 15-product run.
GAP_WRITER = "5436c9eab0ea772267609b5bbbfd003d623bffe2fbaf022495074095f5b6eb1d"
NIGHT_WRITER = "2fb46e2bdae78eb4b02a84c2c30ef2d9c8a01d2657d57ef13da7605a86a314c1"
