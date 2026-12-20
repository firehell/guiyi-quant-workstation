from contextlib import nullcontext
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import runtime_minute_scope_cutover as cutover
from app.runtime_cohort_errors import CohortError

OLD = date(2026, 12, 10)
NEXT = date(2026, 12, 11)


class ReadOnlyMinuteRedis:
    def __init__(self):
        self.serialized = {"old-journal": b"old entries", "old-index": b"old index", "old-live-cursor": b"1-0"}
        self.terminal = "1-0"
        self.cursor = "1-0"

    def dump(self, key):
        return self.serialized.get(key)

    def xlen(self, key):
        return 1

    def hlen(self, key):
        return 1

    def get(self, key):
        return self.serialized.get(key)

    def scan_iter(self, *, match):
        return (key for key in self.serialized if key.startswith(match.rstrip("*")))

    def exists(self, *keys):
        return sum(key in self.serialized for key in keys)


def stream(client):
    return SimpleNamespace(
        redis=client,
        tail=lambda day: client.terminal,
        cursor=lambda name, day: client.cursor,
        registered_day=lambda name: OLD,
        key=lambda day: "old-journal",
        identity_key=lambda day: "old-index",
        cursor_key=lambda name, day: "old-live-cursor",
    )


def test_retained_proof_tracks_original_stream_index_and_cursor(monkeypatch):
    client = ReadOnlyMinuteRedis()
    monkeypatch.setattr(cutover, "_consumers", lambda value: ("live",))
    before = cutover._proof(stream(client), OLD, ("live",))
    assert set(before["keys"]) == {"old-journal", "old-index", "old-live-cursor"}
    client.serialized["old-index"] = b"changed index at the same tail"
    assert before != cutover._proof(stream(client), OLD, ("live",))
    client.cursor = "0-0"
    with pytest.raises(CohortError, match="MINUTE_RETIREMENT_JOURNAL_UNPROVEN"):
        cutover._proof(stream(client), OLD, ("live",))


@pytest.mark.parametrize("key", [cutover.RedisLiveStore._subscription_key(NEXT), f"live:bars:{NEXT}:rb:1m"])
def test_next_day_conflict_leaves_target_data_untouched(key):
    client = ReadOnlyMinuteRedis()
    cutover._target_empty(client, NEXT)
    client.serialized[key] = b"already frozen"
    with pytest.raises(CohortError, match="MINUTE_RETIREMENT_TARGET_DAY_OCCUPIED"):
        cutover._target_empty(client, NEXT)
    assert client.serialized[key] == b"already frozen"


def test_minute_retirement_stage_and_verify_use_only_retained_readback(monkeypatch):
    host = cutover.RetainedMinuteStartHost()
    calls = []
    monkeypatch.setattr(host, "_check_retained", lambda plan, config: calls.append((plan, config)))
    plan, settings = {"day": NEXT.isoformat()}, {"scope": 43}
    host.stage(plan, settings, may_exist=False)
    host.stage(plan, settings, may_exist=True)
    host.verify_staged(plan, settings)
    assert calls == [(plan, settings)] * 3


@pytest.mark.parametrize(("minutes_until_open", "seconds_since_close", "ready"), [
    (60, 3600, True),
    (60, 59, False),
    (11, 3600, False),
])
def test_same_scope_release_requires_authoritative_quiet_window(monkeypatch, tmp_path,
                                                               minutes_until_open, seconds_since_close, ready):
    now = datetime(2026, 12, 11, 8, tzinfo=cutover.SHANGHAI)
    opening = now + timedelta(minutes=minutes_until_open)
    closing = now - timedelta(seconds=seconds_since_close)
    windows = (SimpleNamespace(start=closing - timedelta(hours=2), end=closing),
               SimpleNamespace(start=opening, end=opening + timedelta(hours=1)))
    host = cutover.RetainedMinuteStartHost(same_scope=True)
    session = SimpleNamespace(scalars=lambda _: SimpleNamespace(all=lambda: ["schema"]))
    monkeypatch.setattr(host, "now", lambda: now)
    monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((session, tmp_path)))
    monkeypatch.setattr(cutover, "load_operational_products", lambda: ("rb",))
    monkeypatch.setattr(cutover, "ScriptDirectory", lambda _: SimpleNamespace(get_heads=lambda: ["schema"]))
    monkeypatch.setattr(cutover, "catalog_day_ready", lambda *_: True)
    monkeypatch.setattr(cutover, "catalog_day_fingerprint", lambda *_: "catalog")
    monkeypatch.setattr(cutover, "MarketPhaseResolver", lambda _: SimpleNamespace(
        resolve=lambda *_: SimpleNamespace(phase=cutover.MarketPhase.CLOSED, current_session=None,
                                           next_session_start=opening, trading_day=NEXT)))
    monkeypatch.setattr(cutover, "MarketDataService", lambda *_: SimpleNamespace(
        session_windows=lambda **_: windows,
        dominant_segment_for_day=lambda *_: SimpleNamespace(contract="RB2701")))

    if ready:
        proof = host._quiet_authority({}, tmp_path, NEXT)
        assert proof["subscriptions"] == {"rb": "RB2701"}
        assert proof["first_session"] == opening.isoformat()
    else:
        with pytest.raises(CohortError, match="MINUTE_RELEASE_QUIET_WINDOW_UNPROVEN"):
            host._quiet_authority({}, tmp_path, NEXT)


@pytest.mark.parametrize("defect", [
    None, "pending", "partial", "tail", "late", "different_day", "trading", "later_session", "wrong_owner", "civil",
])
def test_after_archive_uses_prior_journal_and_next_sessions(monkeypatch, tmp_path, defect):
    from app import runtime_market_direct_start as direct

    now = datetime(2026, 12, 10, 20, tzinfo=cutover.SHANGHAI)
    opens = {"rb": now + timedelta(minutes=11 if defect == "late" else 60), "if": now + timedelta(hours=13, minutes=30)}
    prior_close = now - timedelta(seconds=59 if defect == "tail" else 60)
    products = tuple(opens)
    host = cutover.RetainedMinuteStartHost(same_scope=True, after_archive=True)
    session = SimpleNamespace(scalars=lambda _: SimpleNamespace(all=lambda: ["schema"]))
    monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((session, tmp_path)))
    monkeypatch.setattr(host, "now", lambda: now)
    monkeypatch.setattr(host, "bindings", lambda: None)
    monkeypatch.setattr(host, "_archive_owner", lambda _: ("old", products))

    def resolve(symbol, instant):
        if instant == opens[symbol]:
            return SimpleNamespace(trading_day=OLD if defect == "wrong_owner" else NEXT,
                                   phase=cutover.MarketPhase.TRADING, current_session=SimpleNamespace(start=instant))
        return SimpleNamespace(phase=cutover.MarketPhase.TRADING if defect == "trading" else cutover.MarketPhase.CLOSED,
                               current_session=None, trading_day=NEXT if defect == "civil" else OLD,
                               next_session_start=opens[symbol])

    def windows(*, symbol, trading_day):
        if trading_day == OLD:
            return [SimpleNamespace(start=prior_close - timedelta(hours=1), end=prior_close)]
        assert trading_day == NEXT
        first = opens[symbol] - timedelta(hours=1 if defect == "later_session" else 0)
        return [SimpleNamespace(start=first, end=first + timedelta(hours=1))]

    def dominant(symbol, day):
        assert day == NEXT
        if defect == "pending":
            raise cutover.MarketDataError("MAIN_CONTRACT_MAP_MISSING")
        return SimpleNamespace(contract=symbol.upper() + "2701")

    for module in (cutover, direct):
        monkeypatch.setattr(module, "load_operational_products", lambda: products)
        monkeypatch.setattr(module, "MarketDataService", lambda *_: SimpleNamespace(
            session_windows=windows, dominant_segment_for_day=dominant))
    monkeypatch.setattr(direct, "ScriptDirectory", lambda _: SimpleNamespace(get_heads=lambda: ["schema"]))
    monkeypatch.setattr(direct, "MarketPhaseResolver", lambda _: SimpleNamespace(
        resolve=resolve, completed_observation_trading_day=lambda p, _: (
            NEXT if defect == "different_day" and p == "if" else OLD)))
    monkeypatch.setattr(cutover, "MarketPhaseResolver", direct.MarketPhaseResolver)
    monkeypatch.setattr(cutover, "catalog_day_ready", lambda *_: defect != "partial")
    monkeypatch.setattr(cutover, "catalog_day_fingerprint", lambda *_: "catalog")
    monkeypatch.setattr(cutover, "verify_live_preparation_handoff", lambda root, formal_minute: "prepared")
    if defect:
        reason = ("MINUTE_RELEASE_NEXT_DAY_RANK1_PENDING" if defect in {"pending", "partial"}
                  else cutover._WINDOW if defect in {"tail", "civil"} else "MARKET_DIRECT_START_PREOPEN_UNPROVEN")
        with pytest.raises(CohortError, match=reason):
            host.authority({}, tmp_path, NEXT)
        return

    def retained(self, settings, day, commit, scope, *, target_day):
        assert (day, commit, scope, target_day) == (OLD, "old", products, NEXT)
        return {"archive_commit": commit, "products": list(scope), "archive": "original"}

    monkeypatch.setattr(cutover.RetainedMinuteStartHost, "_retained", retained)
    authority = host.authority({}, tmp_path, NEXT)
    assert authority["scope_change"] == cutover.MINUTE_SAME_SCOPE_RELEASE
    assert authority["prior_day"] == OLD.isoformat()
    assert authority["after_archive"] and authority["preparation_sha256"] == "prepared"
    assert authority["first_session"] == opens["rb"].isoformat()
    assert authority["subscriptions"] == {"rb": "RB2701", "if": "IF2701"}
    plan = {"authority": authority, "day": NEXT.isoformat()}
    resumed = cutover.RetainedMinuteStartHost(plan=plan, same_scope=True)
    assert resumed.after_archive
    resumed.verify_staged(plan, {})
    authority["retained_minute"]["archive"] = "changed"
    with pytest.raises(CohortError, match=cutover._JOURNAL):
        resumed.verify_staged(plan, {})
    del authority["after_archive"]
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(plan=plan, same_scope=True)


def test_after_archive_rejects_other_launch_modes(tmp_path):
    from app import runtime_market_direct_start as direct

    with pytest.raises(SystemExit) as exc:
        direct.main(["plan", "--candidate-root", str(tmp_path), "--tag", "v1", "--commit", "a" * 40,
                     "--trading-day", NEXT.isoformat(), "--after-archive", "--active-session"])
    assert exc.value.code == 2
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(after_archive=True)


def test_cleaned_owners_must_match_day_commit_and_retained_live_cursor():
    authority = {"prior_day": OLD.isoformat(), "retained_minute": {
        "archive_commit": "old", "streams": {"source": {"tail": "1-0"}}}}
    cleaned = {"status": "CLOSED_CLEANED", "trading_day": OLD.isoformat(), "cleanup_verified": True,
               "source_commit": "old", "source_cursor": "1-0"}
    assert cutover._matches_archive({"proof": {"closed_cleaned": cleaned}}, authority)
    assert not cutover._matches_archive({"proof": {"cycle_ok": True}}, authority)
    for field in cleaned:
        assert not cutover._matches_archive({"proof": {"closed_cleaned": {**cleaned, field: None}}}, authority)


def test_after_archive_cannot_restart_after_window():
    host = cutover.RetainedMinuteStartHost(same_scope=True, after_archive=True)
    with pytest.raises(CohortError, match=cutover._WINDOW):
        host.start_new({}, verify_running_only=True)


@pytest.mark.parametrize("defect", [
    None, "break", "grace", "stale", "not_final", "unknown", "different_day",
    "current", "later_start", "no_calendar", "too_late", "past_archive",
])
def test_before_archive_requires_whole_scope_final_close(monkeypatch, tmp_path, defect):
    now = datetime(2026, 12, 11, 15, 10, tzinfo=cutover.SHANGHAI)
    if defect in {"too_late", "past_archive"}:
        now = now.replace(hour=17, minute=54) if defect == "too_late" else now.replace(hour=18, minute=6)
    day = now.date()
    following = day + timedelta(days=3)
    next_starts = {"rb": now.replace(hour=21, minute=0),
                   "if": now.replace(hour=9, minute=30) + timedelta(days=3)}
    host = cutover.RetainedMinuteStartHost(same_scope=True, before_archive=True)
    session = SimpleNamespace(scalars=lambda _: SimpleNamespace(all=lambda: ["schema"]))
    monkeypatch.setattr(host, "now", lambda: now)
    monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((session, tmp_path)))
    monkeypatch.setattr(cutover, "load_operational_products", lambda: tuple(next_starts))
    monkeypatch.setattr(cutover, "ScriptDirectory", lambda _: SimpleNamespace(get_heads=lambda: ["schema"]))
    monkeypatch.setattr(cutover, "catalog_day_ready", lambda *_: True)
    monkeypatch.setattr(cutover, "catalog_day_fingerprint", lambda *_: "catalog")

    def resolve(product, at):
        fault = defect if product == "if" else None
        start = next_starts[product]
        if at == now:
            return SimpleNamespace(phase=cutover.MarketPhase.BREAK if fault == "break" else cutover.MarketPhase.CLOSED,
                                   current_session=None, trading_day=day,
                                   next_session_start=None if fault == "no_calendar" else start)
        assert at == start
        owner = {"current": day, "different_day": following + timedelta(days=1)}.get(fault, following)
        return SimpleNamespace(phase=cutover.MarketPhase.UNKNOWN if fault == "unknown" else cutover.MarketPhase.TRADING,
                               current_session=SimpleNamespace(start=start + timedelta(seconds=int(fault == "later_start"))),
                               trading_day=owner)

    def windows(*, symbol, trading_day):
        assert trading_day == day
        closed = now - timedelta(seconds=59 if defect == "grace" else 60)
        if defect == "not_final":
            closed = now + timedelta(minutes=15)
        return [SimpleNamespace(start=now - timedelta(hours=2), end=closed)]

    monkeypatch.setattr(cutover, "MarketPhaseResolver", lambda _: SimpleNamespace(
        resolve=resolve, completed_observation_trading_day=lambda *_: OLD if defect == "stale" else day))
    monkeypatch.setattr(cutover, "MarketDataService", lambda *_: SimpleNamespace(
        session_windows=windows, dominant_segment_for_day=lambda p, d: SimpleNamespace(contract=p.upper() + "2701")))
    if defect:
        with pytest.raises(CohortError, match=cutover._WINDOW):
            host._quiet_authority({}, tmp_path, day)
        return
    proof = host._quiet_authority({}, tmp_path, day)
    assert proof["before_archive"] and proof["first_session"] == next_starts["rb"].isoformat()
    assert proof["next_sessions"]["if"] == [following.isoformat(), next_starts["if"].isoformat()]
    assert proof["subscriptions"] == {"rb": "RB2701", "if": "IF2701"}
    plan = {"authority": proof, "day": day.isoformat()}
    assert cutover.RetainedMinuteStartHost(same_scope=True, plan=plan).before_archive
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(same_scope=True)._quiet_authority({}, tmp_path, day)
    monkeypatch.setattr(host, "now", lambda: now.replace(hour=18, minute=5))
    with pytest.raises(CohortError, match=cutover._WINDOW):
        host.start_new(plan, verify_running_only=False)


def test_before_archive_preserves_only_unpublished_registered_day(monkeypatch, tmp_path):
    host = cutover.RetainedMinuteStartHost(same_scope=True, before_archive=True)
    monkeypatch.setattr(host, "_quiet_authority", lambda *_: {"subscriptions": {"rb": "RB2701"}})
    monkeypatch.setattr(host, "bindings", lambda: None)
    monkeypatch.setattr(host, "_archive_owner", lambda _: ("original", ("rb",)))
    monkeypatch.setattr(cutover, "formal_archive_root", lambda: tmp_path)
    monkeypatch.setattr(cutover, "current_retained_receipt", lambda *a, **kw: SimpleNamespace(trading_day=NEXT))
    with pytest.raises(CohortError, match=cutover._WINDOW):
        host.authority({}, tmp_path, NEXT)
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(before_archive=True)
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(same_scope=True, before_archive=True, after_archive=True)


@pytest.mark.parametrize("case", [
    "saturday", "sunday", "active_night", "grace", "no_night", "disabled_night",
    "calendar_gap", "missing_rank1", "before_archive", "wrong_opening",
])
def test_same_registered_day_across_nontrading_dates(monkeypatch, tmp_path, case):
    """Resolve a cross-midnight contract alongside a day-only contract from an isolated catalog."""
    from dataclasses import replace
    from datetime import time
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from app.db.base import Base
    from app.models import Contract, Exchange, Instrument, MainContractMap, TradingCalendar, TradingSession

    day = date(2026, 12, 21)
    now = datetime(2026, 12, 19, 2, 31, tzinfo=cutover.SHANGHAI)
    if case == "sunday":
        now += timedelta(days=1)
    if case == "grace":
        now -= timedelta(seconds=1)
    if case == "active_night":
        now -= timedelta(minutes=2)
    host = cutover.RetainedMinuteStartHost(same_scope=True, before_archive=case == "before_archive")
    monkeypatch.setattr(host, "now", lambda: now)
    monkeypatch.setattr(cutover, "load_operational_products", lambda: ("ag", "pk"))
    monkeypatch.setattr(cutover, "ScriptDirectory", lambda _: SimpleNamespace(get_heads=lambda: ["schema"]))
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.execute(text("CREATE TABLE alembic_version (version_num TEXT)"))
        session.execute(text("INSERT INTO alembic_version VALUES ('schema')"))
        monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((session, tmp_path)))
        for symbol, exchange in (("ag", "SHFE"), ("pk", "CZCE")):
            contract = symbol.upper() + "2703"
            session.add_all([
                Exchange(code=exchange, name=exchange),
                Instrument(symbol=symbol, name=symbol, exchange_code=exchange, is_active=True),
                Contract(contract_code=contract, instrument_symbol=symbol, exchange_code=exchange,
                         listed_date=OLD, expired_date=date(2027, 3, 15)),
                TradingSession(exchange_code=exchange, instrument_symbol=symbol, session_name="day",
                               start_time=time(9), end_time=time(10, 15), effective_from=OLD),
            ])
            if not (symbol == "pk" and case == "missing_rank1"):
                session.add(MainContractMap(symbol=symbol, trade_date=day, contract_code=contract))
            for delta in range(4):
                if case == "calendar_gap" and symbol == "pk" and delta == 1:
                    continue
                session.add(TradingCalendar(exchange_code=exchange, trade_date=day - timedelta(days=delta),
                                            is_trading_day=delta in (0, 3), has_night_session=case != "disabled_night"))
        if case != "no_night":
            session.add(TradingSession(exchange_code="SHFE", instrument_symbol="ag", session_name="night",
                                       start_time=time(21), end_time=time(2, 30), crosses_midnight=True,
                                       effective_from=OLD))
        session.commit()
        if case == "wrong_opening":
            resolve = cutover.MarketPhaseResolver.resolve

            def wrong_owner(self, symbol, instant):
                phase = resolve(self, symbol, instant)
                if symbol == "pk" and phase.phase is cutover.MarketPhase.TRADING:
                    return replace(phase, trading_day=OLD)
                return phase

            monkeypatch.setattr(cutover.MarketPhaseResolver, "resolve", wrong_owner)
        if case not in {"saturday", "sunday"}:
            reason = "MINUTE_RELEASE_RANK1_UNPROVEN" if case == "missing_rank1" else cutover._WINDOW
            with pytest.raises(CohortError, match=reason):
                host._quiet_authority({}, tmp_path, day)
            return
        proof = host._quiet_authority({}, tmp_path, day)
        assert proof["prior_day"] == day.isoformat()
        assert proof["subscriptions"] == {"ag": "AG2703", "pk": "PK2703"}
        assert datetime.fromisoformat(proof["first_session"]) == datetime.combine(day, time(9), cutover.SHANGHAI)


@pytest.mark.parametrize("split", [True, False])
def test_joint_release_shares_checkout_but_keeps_market_environment(tmp_path, monkeypatch, split):
    from app import runtime_market_environment as environment
    from app.runtime_bindings import CONTRACTS, ServiceBinding
    from app.runtime_contracts import REQUIRED_SERVICES

    root = tmp_path / "release-v2.0.2" / "guiyi-quant-workstation"
    lock = root / environment.MARKET_PROJECT / "uv.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()
    old = tmp_path / "market" if split else tmp_path
    old.mkdir(exist_ok=True)
    contracts = {key: "b" * 64 for key in CONTRACTS}
    previous = cutover.BindingRegistry(1, {
        name: ServiceBinding(name, str(old if name in cutover.MARKET_SERVICES else tmp_path),
                             "market-foundation/v0.1.1" if name in cutover.MARKET_SERVICES else "v2.0.1",
                             "a" * 40, 7, True, contracts)
        for name in REQUIRED_SERVICES
    })
    host = cutover.RetainedMinuteStartHost(same_scope=True)
    monkeypatch.setattr(host, "_archive_owner", lambda bindings: None)
    verified, commands = [], []
    monkeypatch.setattr(host, "verify_release", lambda *args: verified.append(args))
    monkeypatch.setattr(host, "contracts", lambda path: contracts if path == root else None)
    monkeypatch.setattr(environment.subprocess, "run", lambda cmd, **kw: commands.append((cmd, kw)))
    tag, commit = "market-foundation/v0.1.2", "c" * 40

    def plan(component=(tag, commit)):
        return host.retained_minute_bindings(previous, root, "v2.0.2", commit, contracts, component)

    new = plan()
    assert verified == [(root, tag, commit)]
    assert len(commands) == 1
    assert commands[0][1]["env"] == {"GUIYI_RUNTIME_COMMIT": commit}
    assert commands[0][0] == environment.service_python_command(root, "market-feed", "verify")
    for name, row in new.services.items():
        assert (row.root, row.commit, row.generation, row.enabled) == (str(root), commit, 8, True)
        market = name in cutover.MARKET_SERVICES
        assert row.tag == (tag if market else "v2.0.2")
        project = "market-foundation" if market else "quant-api"
        assert environment.service_python_command(root, name, "module")[0] == str(
            root / "services" / project / ".venv/bin/python")
    monkeypatch.setattr(environment, "inherited_market_source", lambda *_: False)
    for invalid in ((tag, "d" * 40), ("market-foundation/v0.1.1", commit), ("v2.0.2", commit)):
        with pytest.raises(CohortError, match="MINUTE_RELEASE_COMPONENT_DRIFT"):
            plan(invalid)
    monkeypatch.setattr(environment, "inherited_market_source", lambda *_: True)
    reused = plan(("market-foundation/v0.1.1", "a" * 40))
    assert all(row.tag == "v2.0.2" and row.commit == commit for row in reused.services.values())
    lock.unlink()
    with pytest.raises(CohortError, match="MARKET_RELEASE_ENVIRONMENT_UNPROVEN"):
        plan()
