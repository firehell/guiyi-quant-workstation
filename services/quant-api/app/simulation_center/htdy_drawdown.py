"""Read-only minute marks from audited FOUR644 events and the native Plus stream."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D, localcontext
import gzip
import zlib
from hashlib import file_digest

from guiyi_quant.htdy_paper import CAPITAL, FOUR_CAPS, product, require
from guiyi_quant.htdy_paper.local import _restore
from guiyi_quant.htdy_paper.session import Lot

from .htdy_forward_store import stamp


def clock(scope, activated):
    """All physical session endpoints after activation, including the prior night's bars."""
    require(set(scope["sessions"]) == set(scope["contracts"]) == set(FOUR_CAPS), "FOUR_SCOPE")
    result = defaultdict(set)
    for symbol, times in scope["sessions"].items():
        require(product(scope["contracts"][symbol]) == symbol and times and times == sorted(set(times)), "FOUR_SESSION")
        for value in times:
            t = datetime.fromisoformat(value)
            require(t.tzinfo and stamp(t) == value, "FOUR_TIME")
            if t > activated:
                result[value].add(symbol)
    require(result, "FOUR_EMPTY_SESSION")
    return dict(sorted(result.items()))


class Curve:
    """A day's ordered drawdown and extrema suffice to merge days without resetting the peak."""

    def __init__(self):
        self.high = self.low = None
        self.drop = D(0)

    def add(self, equity):
        require(equity.is_finite() and equity > 0, "FOUR_EQUITY")
        self.high = max(self.high or equity, equity)
        self.low = min(self.low or equity, equity)
        self.drop = max(self.drop, (self.high - equity) / self.high)

    def merge(self, part):
        # A fall across the boundary starts at the *prior* high, never a later peak.
        high, low, drop = (D(part[k]) for k in ("high", "low", "drop"))
        require(high >= low > 0 and D(0) <= drop <= (high - low) / high, "FOUR_CURVE")
        self.add(low)
        self.add(high)
        self.drop = max(self.drop, drop)

    def pack(self):
        require(self.high is not None, "FOUR_EMPTY_MINUTES")
        return dict(high=str(self.high), low=str(self.low), drop=str(self.drop))


def gap(reason, at=None, contract=None):
    return dict(reason=reason, at=at, contract=contract)


def native_minutes(path, result, scope, activated):
    """Only publish a checked summary for the cutoff day. Never read a user path from the API."""
    last = result["daily"][-1]
    target = last["day"]
    at = None
    try:
        with localcontext() as ctx, path.open("rb") as source:
            ctx.prec = 38
            if file_digest(source, "sha256").hexdigest() != result["minute_sha"]:
                return gap("回测分钟文件摘要不符")
            source.seek(0)
            endpoints = iter(clock(scope, activated))
            at = next(endpoints)
            curve = Curve()
            with gzip.open(source, "rt", encoding="utf8") as stream:
                for line in stream:
                    ts, day, value, _, _, _, _ = line.rstrip("\n").split("|")
                    if day < target and curve.high is None:
                        continue
                    t = datetime.fromisoformat(ts)
                    require(day == target and t.tzinfo is not None, "FOUR_CUTOFF")
                    if t <= activated and curve.high is None:
                        continue
                    if stamp(t) != at:
                        return gap("回测分钟端点不完整或顺序异常", at or stamp(t))
                    equity = D(value)
                    curve.add(equity)
                    at = next(endpoints, None)
            if at:
                return gap("回测分钟缺失", at)
            if equity != D(last["pre"]["equity"]):
                return gap("回测收盘估值与结算前权益不符")
            return dict(**curve.pack(), sha256=result["minute_sha"])
    except (OSError, EOFError, zlib.error, ArithmeticError, ValueError, LookupError, TypeError):
        return gap("回测分钟原件缺失或未通过核验", at)


def _positions(event):
    lots = {}
    for name, raw in event["state"][1]["positions"][1]:
        require(name == "Lot", "FOUR_POSITION")
        lot = Lot(**_restore(raw))
        lots[lot.contract] = lot
    return lots


def journal_days(entries):
    """Use actual changes of audited account balance, buckets ordered by physical fill minute."""
    balance, lots = CAPITAL, {}
    changes = defaultdict(list)
    days = {}
    for _, event in entries:
        effect = event["effect"]
        if not effect:
            continue
        if event["operation"] == "execute":
            fill = _restore(effect)
            after = _restore(event["state"][1]["balance"])
            lot = _positions(event).get(fill["contract"])
            changes[stamp(fill["fill_at"])].append((fill["contract"], after - balance, lot, fill["source"]))
            balance = after
        elif event["operation"] == "mark" and effect["settlement"]:
            day = str(_restore(effect["day"]))
            end = _restore(event["state"][1]["balance"])
            settled = _positions(event)
            days[day] = (lots, changes, settled, end)
            balance, lots, changes = end, settled, defaultdict(list)
    return days


def paper_minutes(db, day, scope, initial, prior, events):
    """Mark an in-memory account copy. A closed product keeps its last mark until its next session."""
    at = contract = None
    try:
        held, changes, settled, final = events
        held = dict(held)
        balance = prior
        quote = {(r["endpoint"], r["symbol"]): (r["price"], r["source"])
                 for r in db.execute("SELECT endpoint,symbol,price,source FROM bars WHERE day=? AND period='1m'", (day,))}
        endpoints = clock(scope, initial.activated)
        if missing := changes.keys() - endpoints.keys():
            return gap("成交时间不在实月时段", min(missing), changes[min(missing)][0][0])
        curve = Curve()
        for at, active in endpoints.items():
            for contract, delta, lot, source in changes.get(at, ()):
                symbol = product(contract)
                if symbol not in active or scope["contracts"][symbol] != contract:
                    return gap("换月旧仓缺少同合约分钟证据", at, contract)
                if quote.get((at, symbol), (None, None))[1] != source:
                    return gap("成交与分钟来源不符", at, contract)
                balance += delta
                if lot is None:
                    held.pop(contract)
                else:
                    held[contract] = lot
            for contract, lot in held.items():
                symbol = product(contract)
                if symbol not in active:
                    continue
                if scope["contracts"].get(symbol) != contract:
                    return gap("换月旧仓缺少同合约分钟证据", at, contract)
                price, source = quote.get((at, symbol), (None, None))
                if not source or not price or not D(price).is_finite() or D(price) <= 0:
                    return gap("持仓实月分钟价格缺失", at, contract)
                held[contract] = replace(lot, mark=D(price))
            curve.add(replace(initial, balance=balance, positions=tuple(held.values())).equity)
        if set(settled) != set(held) or any(
            (x.signed, x.multiplier) != (settled[c].signed, settled[c].multiplier) for c, x in held.items()
        ):
            return gap("持仓与日结不符", at)
        marks = tuple(replace(lot, mark=settled[c].basis) for c, lot in held.items())
        if replace(initial, balance=balance, positions=marks).equity != final:
            return gap("模拟结算权益未衔接", at)
        return curve.pack()
    except (ArithmeticError, ValueError, TypeError, LookupError):
        return gap("模拟分钟记录未通过核验", at, contract)
