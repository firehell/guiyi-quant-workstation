"""Pin the additional native execution code independently of physical runs."""

from hashlib import sha256
from pathlib import Path

from .codec import digest
from .native_products import registered_product

POLICY = "fu_native_flat_then_fresh_build_v1"
SHFE_POLICY = "shfe_native_flat_then_fresh_build_v1"
INE_POLICY = "ine_native_flat_then_fresh_build_v1"
DCE_POLICY = "dce_native_flat_then_fresh_build_v1"
CZCE_POLICY = "czce_native_flat_then_fresh_build_v1"
GFEX_POLICY = "gfex_native_flat_then_fresh_build_v1"
CFFEX_POLICY = "cffex_native_flat_then_fresh_build_with_order_fees_v1"
_ADAPTERS = ("rollover_identity.py", "rollover_entry.py", "rollover_native.py", "rollover_trial.py", "rollover_checkpoint.py")


def product_policy(product: str) -> str:
    if product == "fu":
        return POLICY
    spec = registered_product(product)
    return {"INE": INE_POLICY, "DCE": DCE_POLICY, "CZCE": CZCE_POLICY, "GFEX": GFEX_POLICY, "CFFEX": CFFEX_POLICY}.get(
        spec.exchange if spec else None, SHFE_POLICY,
    )


def rollover_code_digest() -> str:
    root = Path(__file__).resolve().parent
    return digest({name: sha256((root / name).read_bytes()).hexdigest() for name in (*_ADAPTERS, "cffex_reporting.py", "rank1_replay.py")})
