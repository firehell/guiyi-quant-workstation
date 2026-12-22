"""Isolated, local historical research."""

BACKTEST_CENTER_VERSION = "0.1.30"


def _admit_offline_script():
    """Native Plus may start directly, without the development interpreter."""
    import sys
    from pathlib import Path

    if not sys.argv or not sys.argv[0].endswith(".py"):
        return
    script = Path(sys.argv[0]).resolve()
    if script.parent == Path(__file__).resolve().parents[4] / "scripts/research":
        from app.offline_research import admit_direct

        admit_direct(native=True)


_admit_offline_script()
