"""Physical RQData observations exclusively for closing old HTDY Paper lots.

These are local, as-received exit facts. They neither enter the rank-1 stream
nor supply strategy signals. The host holds the original single-writer lock.
"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from functools import lru_cache, wraps
from pathlib import Path
from time import monotonic

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.observation_stream import FORWARD_MAX_DELAY
from app.market_data.rqdata_adapter import _canonical_bar, _row_datetime
from guiyi_quant.htdy_paper import ExecutionMinute, product, require
from guiyi_quant.htdy_paper.session import ROLL_SOURCE as PREFIX
from scripts.research import htdy_forward_terms as t

ONE = timedelta(minutes=1)
FINAL = timedelta(seconds=2)
PENDING = "PAPER_ROLL_MINUTE_PENDING"
_attempts = {}


def _safe(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            code = t._code(exc)
            if not code.startswith("PAPER_ROLL_"):
                code = "PAPER_ROLL_" + code.removeprefix("PAPER_")
            raise ValueError(code) from None

    return call


def _budget(key, seconds, code):
    # The single local writer can encounter the same missing input on all books.
    now = monotonic()
    if len(_attempts) > 256:
        for k in [k for k, expiry in _attempts.items() if expiry <= now]:
            del _attempts[k]
    require(now >= _attempts.get(key, 0), code)
    _attempts[key] = now + seconds


def _settings():
    return t.load_private_execution_settings(t.runtime_directory() / "project.env")[0]


def _client():
    client = t.RQDataClient(settings=_settings())
    quota = client.api.user.get_quota()
    require(
        quota["bytes_limit"] - quota["bytes_used"] >= 2 * 1024 * 1024,
        "PAPER_QUOTA_INSUFFICIENT",
    )
    return client


def _metadata(day, contract, *, successor=False):
    p = product(contract)
    settings = _settings()
    engine = t.create_engine(
        t.normalize_database_url(settings["DATABASE_URL"]),
        connect_args={"connect_timeout": 5},
    )
    try:
        with (
            t.Session(engine, autoflush=False) as db,
            t.readonly_transaction(db, timeout_seconds=8),
        ):
            root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
            catalog = t.MarketCatalog(db, root)
            mds = t.MarketDataService(catalog, t.CanonicalMonthlyStore(root))
            maps = mds.main_contracts(symbol=p, since=day, through=day)
            require(
                len(maps) == 1
                and maps[0].trade_date == day
                and maps[0].symbol == p
                and product(maps[0].contract.upper()) == p
                and maps[0].contract.upper() != contract,
                "PAPER_ROLL_NOT_OLD_CONTRACT",
            )
            if successor:
                return t._next_session(
                    catalog.calendar_days(p, day, day + timedelta(days=30)), day
                )
            windows = mds.session_windows(symbol=p, trading_day=day)
            require(windows, "PAPER_SESSION_MISSING")
            return windows
    finally:
        engine.dispose()


@lru_cache(maxsize=16)
def _sessions(day, contract):
    product(contract)
    _budget((day, contract, "sessions"), 30, "PAPER_ROLL_SESSION_PENDING")
    windows = _metadata(day, contract)
    inst = _client().api.instruments(contract)
    require(
        inst.order_book_id == contract
        and inst.type == "Future"
        and date.fromisoformat(str(inst.listed_date))
        <= day
        <= min(
            date.fromisoformat(str(inst.de_listed_date)),
            date.fromisoformat(str(inst.maturity_date)),
        ),
        "PAPER_ROLL_INSTRUMENT_INVALID",
    )
    return windows


@_safe
def ends(day, contract):
    return list(expected_intraday_ends(_sessions(day, contract), "1m"))


def _directory(root, day):
    t._folder(root, day, create=True)
    return t._folder(Path(root) / "roll", day, create=True)


def _clock(now):
    current = t._clock()
    require(
        now.utcoffset() is not None and abs((current - now).total_seconds()) < 30,
        "PAPER_ROLL_CLOCK",
    )
    return current


def _exit_terms(data):
    require(data.get("exit_only") is True, "PAPER_ROLL_SCOPE")
    terms = t._terms(data, exit_only=True)
    return replace(terms, source_id=PREFIX + t._digest(data))


@_safe
def load_terms(root, day, contract, now):
    product(contract)
    folder = _directory(root, day)
    path = folder / f"{contract}-trading.json"
    if not path.exists():
        windows = _sessions(day, contract)
        require(
            windows[0].start <= _clock(now) < windows[-1].end,
            "PAPER_OUTSIDE_DAY_ENVELOPE",
        )
        _budget(path, 30, "PAPER_ROLL_TERMS_PENDING")
        client = _client()
        rows = t._records(
            client.api.futures.get_trading_parameters([contract], fields=t.PARAMS)
        )
        fees = t._observed_fees(client, {contract})
        data = t._trading(
            client, contract, day, windows, rows, {}, fees.get(contract), None
        )
        require(windows == _metadata(day, contract), "PAPER_ROLL_SESSION_CHANGED")
        data.update(exit_only=True, known=t._clock().isoformat())
        terms = _exit_terms(data)
        require(terms.known < windows[-1].end, "PAPER_OUTSIDE_DAY_ENVELOPE")
        t._publish(path, data)
        return terms
    return _exit_terms(t._load(folder.parent, day, contract, now, "trading"))


def _fetch_bar(terms, end):
    # RQData day queries include the prior-calendar evening and may contain
    # an incomplete next minute. Admit only the precise requested endpoint.
    c, day = terms.contract, terms.day
    rows = t._records(_client().price(c, day, day, "1m"))
    require(
        all(r.get("order_book_id") == c and t._row_date(r) == day for r in rows),
        "PAPER_ROLL_MINUTE_IDENTITY",
    )
    require(
        all(not getattr(r.get("datetime"), "nanosecond", 0) for r in rows),
        "PAPER_ROLL_MINUTE_IDENTITY",
    )
    found = [r for r in rows if _row_datetime(r) == end]
    require(found, PENDING)
    require(len(found) == 1, "PAPER_ROLL_MINUTE_DUPLICATE")
    bar = _canonical_bar(found[0], end, day)
    return {k: str(getattr(bar, k)) for k in ("open", "high", "low", "close", "volume")}


def _bar(root, terms, end, now, *, execution):
    c, day = terms.contract, terms.day
    require(
        end.utcoffset() is not None and now.utcoffset() is not None, "PAPER_ROLL_CLOCK"
    )
    end = end.astimezone(UTC)
    require(terms.source_id.startswith(PREFIX), "PAPER_ROLL_SCOPE")
    folder = _directory(root, day)
    require(
        _exit_terms(t._load(folder.parent, day, c, now, "trading")) == terms,
        "PAPER_ROLL_TERMS_DRIFT",
    )
    times = ends(day, c)
    require(end in times, "PAPER_ROLL_OFF_SESSION")
    require(now >= end + FINAL, PENDING)
    if execution:
        require(terms.known < end - ONE, "PAPER_ROLL_INTENT_CLOCK")
        require(now >= end + timedelta(seconds=5), PENDING)
        require(now <= end + FORWARD_MAX_DELAY, "PAPER_ROLL_MINUTE_LATE")
    else:
        require(
            end == max(e for e in times if e + FINAL <= now), "PAPER_ROLL_STALE_MARK"
        )
    purpose = "exit" if execution else "mark"
    path = folder / f"{c}-{purpose}-{end:%Y%m%dT%H%M}Z.json"
    expected = dict(
        contract=c,
        day=str(day),
        end=end.isoformat(),
        terms=terms.source_id,
        source="rqdata.get_price.1m.none",
        purpose=purpose,
    )
    fresh = not path.exists()
    if fresh:
        current = _clock(now)
        require(current >= end + FINAL, PENDING)
        if execution:
            require(current >= end + timedelta(seconds=5), PENDING)
            require(current <= end + FORWARD_MAX_DELAY, "PAPER_ROLL_MINUTE_LATE")
        _budget(path, 5, PENDING)
        raw = _fetch_bar(terms, end)
        data = dict(**expected, known=t._clock().isoformat(), values=raw)
    else:
        data = t._read(path)
        require(
            all(data[k] == v for k, v in expected.items()), "PAPER_ROLL_MINUTE_IDENTITY"
        )
    known = datetime.fromisoformat(data["known"])
    require(end + FINAL <= known and (fresh or known <= now), "PAPER_ROLL_CLOCK")
    if execution:
        require(
            end + timedelta(seconds=5) <= known <= end + FORWARD_MAX_DELAY,
            "PAPER_ROLL_MINUTE_LATE",
        )
    elif fresh:
        require(
            end == max(e for e in times if e + FINAL <= known), "PAPER_ROLL_STALE_MARK"
        )
    values = {
        k: D(data["values"][k]) for k in ("open", "high", "low", "close", "volume")
    }
    op, high, low, close, volume = (
        values[k] for k in ("open", "high", "low", "close", "volume")
    )
    require(
        all(v.is_finite() for v in values.values())
        and terms.limit_down
        <= low
        <= min(op, close)
        <= max(op, close)
        <= high
        <= terms.limit_up
        and all(v % terms.tick == 0 for v in (op, high, low, close))
        and volume >= 0
        and volume == volume.to_integral_value(),
        "PAPER_ROLL_MINUTE_INVALID",
    )
    if fresh:
        t._publish(path, data)
    return values, known, PREFIX + t._digest(data)


@_safe
def minute(root, terms, end, now, slip=1):
    require(type(slip) is int and 1 <= slip <= 3, "PAPER_ROLL_SLIPPAGE")
    values, known, source = _bar(root, terms, end, now, execution=True)
    return ExecutionMinute(
        terms.contract,
        terms.day,
        end,
        known,
        values["open"],
        values["low"],
        values["high"],
        values["volume"],
        terms.limit_down,
        terms.limit_up,
        terms.tick,
        slip,
        terms.multiplier,
        True,
        source,
        terms.source_id,
    )


@_safe
def mark(root, terms, end, now):
    values, _, source = _bar(root, terms, end, now, execution=False)
    return values["close"], source


def _closing(root, day, contract, now, kind):
    product(contract)
    folder = _directory(root, day)
    path = folder / f"{contract}-{kind}.json"
    if not path.exists():
        windows = _sessions(day, contract)
        slot, tag = t._slot(day, _clock(now))
        require(
            slot == "settlement" and (kind != "margin" or int(tag) >= 1835),
            "PAPER_SETTLEMENT_PENDING",
        )
        _budget((path, tag), 3600, "PAPER_SETTLEMENT_PENDING")
        client = _client()
        if kind == "settlement":
            data = t._settlement(client, contract, day, windows)
        else:
            successor = _metadata(day, contract, successor=True)
            data = t._margin(client, contract, day, successor)
        t._publish(path, data)
        now = t._clock()
    return folder.parent, now


@_safe
def load_settlement(root, day, contract, now):
    path, known = _closing(root, day, contract, now, "settlement")
    return t.load_settlement(path, day, contract, known)


@_safe
def load_settlement_margin(root, day, contract, now, signed):
    require(type(signed) is int and signed != 0, "PAPER_SETTLEMENT_SIDE")
    path, known = _closing(root, day, contract, now, "margin")
    return t.load_settlement_margin(path, day, contract, known, signed)


@_safe
def fee_check(root, day, contract, now):
    product(contract)
    path = Path(root) / "roll"
    if not (path / str(day)).exists():
        return "NO_TRADING_TERMS"
    return t.fee_check(path, day, contract, now)


@_safe
def compare_fees(root, day, contract, now):
    status = fee_check(root, day, contract, now)
    slot, tag = t._slot(day, now)
    if status != "FEE_PENDING" or slot != "settlement":
        return status
    _clock(now)
    folder = t._folder(Path(root) / "roll", day)
    key = (folder, contract, tag)
    if key not in _attempts:
        _budget(key, 3600, "PAPER_ROLL_FEES_PENDING")
        t._fee_compare(_client(), folder, day, [contract])
    return fee_check(root, day, contract, t._clock())
