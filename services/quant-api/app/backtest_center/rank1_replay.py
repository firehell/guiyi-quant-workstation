"""Replay historical main-contract selections from completed physical market facts."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

from .codec import digest


REPLAY_POLICY = "completed_physical_minutes_incumbent_then_volume_v1"
CFFEX_REPLAY_POLICY = "cffex_preannounced_expiry_excluded_completed_minutes_v1"
CFFEX_REPLAY_INDEX_SHA256 = "03cde09241bff24762de45b6fda91d52596e5e2a4eb9388d42b568567ea16d07"
REPLAY_INDEX = "rank1-replay-index.json"
_CONTRACT = re.compile(r"([A-Z]{1,8})[0-9]{4}")
_SHA256 = re.compile(r"[a-f0-9]{64}")


@dataclass(frozen=True, slots=True)
class Rank1Candidate:
    contract: str
    volume: int
    open_interest: int
    source_sha256: str

    def __post_init__(self):
        if (not _CONTRACT.fullmatch(self.contract) or not _SHA256.fullmatch(self.source_sha256)
                or type(self.volume) is not int or self.volume < 0
                or type(self.open_interest) is not int or self.open_interest < 0):
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")


@dataclass(frozen=True, slots=True)
class PriorMarket:
    product: str
    trading_day: date
    closes_at: datetime
    candidates: tuple[Rank1Candidate, ...]
    available_at: datetime | None = None
    availability_sha256: str | None = None
    source_sessions_sha256: str | None = None

    def __post_init__(self):
        contracts = tuple(row.contract for row in self.candidates)
        if (self.closes_at.utcoffset() is None or not contracts
                or contracts != tuple(sorted(set(contracts)))
                or any(code[:-4].lower() != self.product for code in contracts)
                or (self.source_sessions_sha256 is not None and not _SHA256.fullmatch(self.source_sessions_sha256))):
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
        if self.available_at is not None:
            if (self.available_at.utcoffset() is None or self.closes_at > self.available_at
                    or not _SHA256.fullmatch(self.availability_sha256 or "")):
                raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
        elif self.availability_sha256 is not None:
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")


def reconstruct(facts: PriorMarket, opening: datetime, *, incumbent: str | None) -> str | None:
    if opening.utcoffset() is None or (facts.available_at or facts.closes_at) >= opening:
        return None
    volume = max(row.volume for row in facts.candidates)
    interest = max(row.open_interest for row in facts.candidates)
    volume_leaders = [row.contract for row in facts.candidates if row.volume == volume]
    interest_leaders = [row.contract for row in facts.candidates if row.open_interest == interest]
    if len(volume_leaders) != 1 or len(interest_leaders) != 1:
        return None
    if volume_leaders == interest_leaders:
        return volume_leaders[0]
    if incumbent is None:
        return None
    return incumbent if incumbent in (volume_leaders[0], interest_leaders[0]) else volume_leaders[0]


@dataclass(frozen=True, slots=True)
class Rank1Reconstruction:
    trading_day: date
    contract: str
    source_day: date
    source_closed_at: datetime
    first_session_open: datetime
    evidence_sha256: str
    source_available_at: datetime | None = None
    predecessor: Rank1Reconstruction | None = None
    source_sessions_sha256: str | None = None
    policy: str = REPLAY_POLICY


def replay_day(facts: PriorMarket, trading_day: date, opening: datetime,
               prior: Rank1Reconstruction | None, *, expiries: dict[str, date] | None = None) -> Rank1Reconstruction | None:
    if facts.trading_day >= trading_day:
        return None
    state = prior if (prior is not None and prior.trading_day == facts.trading_day
                      and prior.first_session_open < facts.closes_at) else None
    policy = REPLAY_POLICY
    eligible = facts
    excluded = {}
    if expiries is not None:
        policy = CFFEX_REPLAY_POLICY
        excluded = {row.contract: expiries[row.contract].isoformat() for row in facts.candidates
                    if expiries[row.contract] <= trading_day}
        candidates = tuple(row for row in facts.candidates if row.contract not in excluded)
        if not candidates or facts.closes_at + timedelta(minutes=1) >= opening:
            return None
        eligible = replace(facts, candidates=candidates)
    selected = reconstruct(eligible, opening, incumbent=None)
    predecessor = None
    if selected is None and state is not None:
        selected = reconstruct(eligible, opening, incumbent=state.contract)
        predecessor = state.evidence_sha256
    if selected is None:
        return None
    identity = digest({
        "policy": policy,
        **({"removed_on_target_day": excluded} if expiries is not None else {}),
        "product": facts.product,
        "source_day": facts.trading_day.isoformat(),
        "source_closed_at": facts.closes_at.astimezone(UTC).isoformat(),
        "source_sessions_sha256": facts.source_sessions_sha256,
        "settled_available_at": facts.available_at.astimezone(UTC).isoformat() if facts.available_at else None,
        "settled_availability_sha256": facts.availability_sha256,
        "trading_day": trading_day.isoformat(),
        "first_session_open": opening.astimezone(UTC).isoformat(),
        "source": [(row.contract, row.volume, row.open_interest, row.source_sha256) for row in facts.candidates],
        "prior_reconstruction_sha256": predecessor,
        "contract": selected,
    })
    return Rank1Reconstruction(trading_day, selected, facts.trading_day, facts.closes_at, opening,
                               identity, facts.available_at, state if predecessor is not None else None,
                               facts.source_sessions_sha256, policy)


def read_reconstructions(path: Path, product: str, *, expected_sha256: str | None = None,
                         policy: str = REPLAY_POLICY) -> dict[date, Rank1Reconstruction]:
    """Read server-managed market evidence and replay it without any dated rank1 answers."""
    data = path.read_bytes()
    if expected_sha256 is not None and sha256(data).hexdigest() != expected_sha256:
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    raw = json.loads(data)
    if (raw.get("policy") != policy or raw.get("product") != product
            or policy not in {REPLAY_POLICY, CFFEX_REPLAY_POLICY}
            or (policy == CFFEX_REPLAY_POLICY and product not in {"ic", "im"})):
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    lifetimes = {}
    for contract, start, end in raw["universe"]:
        if (not _CONTRACT.fullmatch(contract) or contract[:-4].lower() != product or contract in lifetimes):
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
        bounds = date.fromisoformat(start), date.fromisoformat(end)
        if bounds[0] >= bounds[1]:
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
        lifetimes[contract] = bounds
    expiries = {code: bounds[1] for code, bounds in lifetimes.items()} if policy == CFFEX_REPLAY_POLICY else None
    records = {}
    previous = None
    previous_day = date.min
    for item in raw["days"]:
        trading_day = date.fromisoformat(item["trading_day"])
        source_day = date.fromisoformat(item["source_day"])
        if not previous_day < trading_day or not source_day < trading_day:
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
        previous_day = trading_day
        last_close = datetime.fromisoformat(item["source_closed_at"])
        first_open = datetime.fromisoformat(item["first_session_open"])
        facts = PriorMarket(product, source_day, last_close,
                            tuple(Rank1Candidate(*entry) for entry in item["candidates"]),
                            datetime.fromisoformat(item["source_available_at"]) if "source_available_at" in item else None,
                            item.get("availability_sha256"), item["source_sessions_sha256"])
        expected = {contract for contract, (start, end) in lifetimes.items() if start <= source_day <= end}
        if {row.contract for row in facts.candidates} != expected:
            raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
        previous = replay_day(facts, trading_day, first_open, previous, expiries=expiries)
        if previous is not None:
            records[trading_day] = previous
    return records


_CFFEX_INDEX_PINS = frozenset({
    CFFEX_REPLAY_INDEX_SHA256,
    "467d78d0eea545aa03f5ee11715c7058763083d3024e868fa6e4e82a77f04ab3",
})


def approved_index_digest(root: Path) -> str:
    if not root.is_absolute():
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    checksum = sha256((root / REPLAY_INDEX).read_bytes()).hexdigest()
    if checksum not in _CFFEX_INDEX_PINS:
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    return checksum


def read_approved_reconstructions(root: Path, index_sha256: str, product: str) -> dict[date, Rank1Reconstruction]:
    if not root.is_absolute() or not _SHA256.fullmatch(index_sha256) or not re.fullmatch(r"[a-z]{1,8}", product):
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    index_data = (root / REPLAY_INDEX).read_bytes()
    if sha256(index_data).hexdigest() != index_sha256:
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    index = json.loads(index_data)
    if (index["policy"] != REPLAY_POLICY
            and (index["policy"] != CFFEX_REPLAY_POLICY or product not in {"ic", "im"}
                 or index_sha256 not in _CFFEX_INDEX_PINS)):
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    checksum = index["products"].get(product)
    if checksum is None:
        return {}
    if not _SHA256.fullmatch(checksum):
        raise ValueError("BACKTEST_RANK1_REPLAY_INVALID")
    return read_reconstructions(root / f"{product}.json", product, expected_sha256=checksum, policy=index["policy"])
