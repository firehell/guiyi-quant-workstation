"""Content identity verified by both the workstation and the Plus interpreter."""

from hashlib import sha256
from pathlib import Path

from .codec import digest

_EXECUTION_FILES = (
    "ao_delivery.py", "ao_execution.py", "ao_listing.py", "codec.py", "ec_reviewed.py",
    "ec_transition.py", "errors.py", "execution_ticks.py",
    "historical_plus_costs.py", "incremental.py", "native_plus.py",
    "plus_costs.py", "plus_entry.py",
    "plus_inputs.py", "plus_reconcile.py", "provenance.py", "native_products.py", "native_signal_bars.py", "native_strategy.py",
    "verified_physical_close.py",
    "sc_weekly_warmup.py",
)


def code_digest(strategy_id: str = "newow_trend") -> str:
    import guiyi_quant

    adapter = Path(__file__).resolve().parent
    core = Path(guiyi_quant.__file__).resolve().parent
    names = _EXECUTION_FILES
    if strategy_id == "bd_dual_tranche":
        names += ("bd_account.py", "bd_inputs.py", "bd_native.py")
    if strategy_id == "bd_luyao":
        names += ("bd_luyao_native.py", "bd_luyao_terms.py")
    if strategy_id in ("luyao_mechanical", "bd_luyao"):
        names += ("luyao_native.py", "bd_account.py", "bd_native.py")
    files = {
        **{f"adapter/{name}": adapter / name for name in names},
        **{f"market_data/{name}": adapter.parent / "market_data" / name for name in ("aggregation.py", "domain.py")},
        **{f"quant_core/{path.relative_to(core).as_posix()}": path for path in core.rglob("*.py")},
    }
    return digest({name: sha256(path.read_bytes()).hexdigest() for name, path in files.items()})


def signal_authority_digest() -> str:
    """Bind the publication verifier without changing the legacy intraday identity."""
    root = Path(__file__).resolve().parents[1]
    files = (
        "backtest_center/native_published_signals.py", "market_data/after_market.py",
        "market_data/after_market_history.py", "market_data/market_archive.py",
        "market_data/market_data_service.py", "market_data/storage.py",
    )
    return digest({name: sha256((root / name).read_bytes()).hexdigest() for name in files})
