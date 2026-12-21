"""Exact reservations approved to cross a Market writer handoff as unknown."""

from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path


# This ledger and these full reservation digests are the reviewed scope.
# Digest each persisted (identity, frequency, unit), including the attempt history.
RETAINED_BINDING_ID = "9e15bfbca93cbf8abd3474c7128ed27c53a711efab67f2f77221237486b3bd30"
# The running inspector updates checked_at every 15 minutes. Bind the entire
# reservation including history, budget and quality reason, excluding only that
# observation clock. The release plan separately locks the unmodified file SHA.
EG2702_DAILY = "f3e4e7072ae9b94a23c7737cba90b440f662a323ddb1952df7a09e8263c608dd"
EG2702_REVIEWED_AT = datetime(2026, 12, 19, 1, 13, 16, 458233, tzinfo=UTC)
EB2702_DAILY = "592de8d149aeacaa109642eac239da3b8ebdb58ee69e8527e0b5f3a47c9cdeba"
EB2702_REVIEWED_AT = datetime(2026, 12, 21, 13, 9, 9, 723014, tzinfo=UTC)
RETAINED_RESERVATIONS = frozenset({
    EB2702_DAILY,
    EG2702_DAILY,
    "75d541fc79f2a2bc188c9f6bb1692af60477860ef51c69e6a5c829b1097bf59b",  # A2701 60m
    "a3e04b2007b2976afdf10bea830cbe52a20c2a44ec551913caac06db82ccc0a3",  # AG2702 5m
    "4634e38d87de23c6a7f0721d0c941a88641b68cace28d770b2e2c4c0649b39b3",  # BZ2612 1d
    "f8b221c53f6904eaf8a7055256f4f570c171368fdd89ccd07b46f489ad7ec861",  # BZ2701 1d
    "2907ebbc88d18575d98472e2217ee3ba41f9e2c70b1e65c50901d88c31b89e77",  # BZ2701 5m
    "b39fa80ea66094c24cade90cf97a59cae919c7aa71f0b5110b28c7d3f6db4750",  # NI2701 5m
    "b0c4e89a2c7d8d6e74d76b82edcdf6ebca719e7ac51b053de7136f2305d486f8",  # PD2702 1d
    "13264d74ae25f3917f2439243190f8e249370ab1d9758aca4eb2de06e2debc62",  # PF2701 1d
    "178e7eb62f4ff3e997e89ec24c24df2a045dd2b9323c65112540ded6746fb052",  # PF2701 30m
    "1508da3ff8beba90616bdefbb17fc86714fc6139275990dc6fe3806e2724bb81",  # PG2701 15m
    "d9dfa71b696bad278972fea1bd21fdf52f57c607909edc11ef482fbe55657599",  # PG2701 1d
    "1a45769e3c7ea7b58bc63e3ea05a7f2e9783e66ef9569c53d036f6d7f8efd724",  # SC2701 15m
    "6144ca779f11885892b18cc423c75d4b90c1cac1eb05ba202bed2753eeced9ce",  # SN2701 1d
    "6bea656ea5f01350b2fa80d5693237daf079108439da38e6257e83c49190730f",  # SN2701 5m
    "138e19919be51844d69880410530494db0316009e5740a124375adee7b58f118",  # ZN2701 1w
    "6c87be7d3457fb8f28cca2a283843e21dfb8de446ae494418e9ee835d1456eb9",  # ZN2701 30m
})


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def reservation_digest(identity, frequency, unit):
    return _digest((identity, frequency, unit))


def retained_reservations(state):
    """Return the matched request/frequency pairs, or fail on missing or changed evidence."""
    if state.get("binding_id") != RETAINED_BINDING_ID:
        return frozenset()
    matched = {}
    for key, record in state["requests"].items():
        identity = record["identity"]
        for frequency, unit in record["units"].items():
            if unit["status"] != "READBACK_REQUIRED" or not unit["attempts"]:
                continue
            digest = reservation_digest(identity, frequency, unit)
            daily = {
                "EG2702": (EG2702_DAILY, EG2702_REVIEWED_AT),
                "EB2702": (EB2702_DAILY, EB2702_REVIEWED_AT),
            }.get(identity.get("contract"))
            if (daily and frequency == "1d" and reservation_digest(
                    identity, frequency, {k: v for k, v in unit.items() if k != "checked_at"}) == daily[0]):
                expected, reviewed_at = daily
                if not isinstance(unit.get("checked_at"), str):
                    raise ValueError("CONTRACT_PREPARATION_RETENTION_UNPROVEN")
                checked = datetime.fromisoformat(unit["checked_at"])
                if (checked.tzinfo != UTC or checked.isoformat() != unit["checked_at"]
                        or not reviewed_at <= checked <= datetime.now(UTC)):
                    raise ValueError("CONTRACT_PREPARATION_RETENTION_UNPROVEN")
                digest = expected
            if digest in RETAINED_RESERVATIONS:
                expected_key = _digest({field: value for field, value in identity.items()
                                        if field != "trading_day"})
                if key != expected_key or digest in matched:
                    raise ValueError("CONTRACT_PREPARATION_RETENTION_UNPROVEN")
                matched[digest] = (key, frequency)
    if matched.keys() != RETAINED_RESERVATIONS:
        raise ValueError("CONTRACT_PREPARATION_RETENTION_UNPROVEN")
    return frozenset(matched.values())


def verify_retention_candidate(candidate_root):
    """Require the target to use the same reservation proof and native retry guards."""
    local = Path(__file__).resolve().parent
    if candidate_root is None:
        raise ValueError("CONTRACT_PREPARATION_RETENTION_UNPROVEN")
    target = Path(candidate_root) / "services/quant-api/app/market_data"
    for name in (Path(__file__).name, "contract_preparation.py", "contract_preparation_runtime.py"):
        path = target / name
        if path.resolve(strict=True) != path or path.read_bytes() != (local / name).read_bytes():
            raise ValueError("CONTRACT_PREPARATION_RETENTION_UNPROVEN")


def unique_json_fields(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("CONTRACT_PREPARATION_STATE_INVALID")
    return value
