"""Content identity verified by both the workstation and the Plus interpreter."""

from hashlib import sha256
from pathlib import Path

from .codec import digest

_EXECUTION_FILES = (
    "codec.py", "errors.py", "incremental.py", "native_plus.py", "plus_costs.py", "plus_entry.py", "plus_inputs.py",
    "plus_reconcile.py", "provenance.py",
)


def code_digest(strategy_id: str = "newow_trend") -> str:
    import guiyi_quant

    adapter = Path(__file__).resolve().parent
    core = Path(guiyi_quant.__file__).resolve().parent
    names = _EXECUTION_FILES
    if strategy_id == "bd_dual_tranche":
        names += ("bd_account.py", "bd_inputs.py", "bd_native.py")
    files = {
        **{f"adapter/{name}": adapter / name for name in names},
        **{f"quant_core/{path.relative_to(core).as_posix()}": path for path in core.rglob("*.py")},
    }
    return digest({name: sha256(path.read_bytes()).hexdigest() for name, path in files.items()})
