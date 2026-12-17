"""Chapter 6. Deterministic minute interpretation, no parameter fitting."""

from collections import Counter, deque
from decimal import Decimal as D
from typing import NamedTuple

NAMES = (
    "关键位突破",
    "矩形突破",
    "三角形突破",
    "VWAP 回测",
    "10/20 均线趋势",
    "开盘 ABC",
    "日内高低突破",
    "开盘陷阱",
    "卡玛利拉",
)
HALF = D(".5")


class Plan(NamedTuple):
    side: int
    stop: D
    target: D
    branch: str
    reference: D


def pivots(h, l, c):
    r = [c + (h - l) * D(k) for k in ("1.0833", "1.1666", "1.25", "1.50")]
    r.extend([r[3] + D("1.168") * (r[3] - r[2]), h / l * c])
    return tuple(r), tuple(2 * c - x for x in r)


def tr(h, l, c):
    return max(h, c) - min(l, c)


def admissible(side, entry, stop, target):
    risk = side * (entry - stop)
    return risk > 0 and side * (target - entry) >= 2 * risk


def exit_reason(plan, m, ma):
    s = plan.side
    adverse, favorable = (m.low, m.high) if s > 0 else (m.high, m.low)
    if s * (adverse - plan.stop) <= 0:
        return "STOP"
    if s * (favorable - plan.target) >= 0:
        return "TARGET"
    if plan.branch.startswith("MA_") and s * (m.close - ma) < 0:
        return "MA_EXIT"


def turns(rows):
    # A swing is first visible two bars later. The first equal high wins a tie.
    a, b, c, d, e = rows[-5:]
    return (
        max(a.high, b.high) < c.high >= max(d.high, e.high),
        min(a.low, b.low) > c.low <= min(d.low, e.low),
    )


def separated(series):
    return len(series) > 1 and series[-1] - series[0] >= 3


def group(m):
    return m.session.day, m.session.start.date() != m.session.day


class Model:
    def __init__(self, multiplier):
        self.multiplier = multiplier
        self.daily = deque(maxlen=15)
        self.cur = self.day = self.last = None
        self.ranges = deque(maxlen=14)
        self.sums = {k: D(0) for k in (10, 20, 50, 200)}
        self.closes = deque(maxlen=200)
        self.vol = deque(maxlen=20)
        self.stats = Counter()

    def reset(self, m, tick):
        self.cur = group(m)
        self.rows = []
        self.fives = []
        self.bucket = []
        self.highs, self.lows = [], []
        self.levels = set()
        self.broken = {}
        self.verified = {}
        self.traps = set()
        self.cross = {}
        self.vwap = None
        self.excursion = set()
        self.value = self.qty = 0
        self.op = m.open
        self.hi = self.lo = None
        self.gap = 0
        self.tick = tick
        self.ready = len(self.daily) == 15 and len(self.closes) == 200
        if not self.ready:
            return
        h, l, c = self.daily[-1]
        self.levels.update((h, l, c))
        if self.night:
            self.levels.update(self.night)
        self.atrday = (
            sum(
                tr(a, b, i[2]) for i, (a, b, _) in zip(self.daily, list(self.daily)[1:])
            )
            / 14
        )
        self.pivot = pivots(h, l, c)
        self.use_pivot = self.pivot[1][5] <= m.open <= self.pivot[0][5]
        self.gap_size = m.open - self.last

    def step(self, m, endpoint, tick, live):
        if m.session.day != self.day:
            if self.day is not None:
                self.daily.append((self.dh, self.dl, self.last))
            self.day = m.session.day
            self.dh, self.dl = m.high, m.low
            self.night = None
        if self.cur != group(m):
            self.reset(m, tick)
        self.dh, self.dl = max(self.dh, m.high), min(self.dl, m.low)
        if self.cur[1]:
            self.night = (self.dh, self.dl)
        self.bucket.append(m)
        if endpoint:
            self.fives.append(
                m.__class__(
                    m.end,
                    m.session,
                    self.bucket[0].open,
                    max(x.high for x in self.bucket),
                    min(x.low for x in self.bucket),
                    m.close,
                    0,
                    D(0),
                    None,
                )
            )
            self.bucket.clear()
            if len(self.fives) >= 5:
                h, l = turns(self.fives)
                if h:
                    self.levels.add(self.fives[-3].high)
                if l:
                    self.levels.add(self.fives[-3].low)
        self.value += m.turnover
        self.qty += m.volume
        v = self.value / (self.qty * self.multiplier) if self.qty else None
        a, b = self.sums[10] / 10, self.sums[20] / 20
        for k in self.sums:
            self.sums[k] += m.close - (self.closes[-k] if len(self.closes) >= k else 0)
        self.closes.append(m.close)
        ma = self.sums[20] / 20
        self.ranges.append(tr(m.high, m.low, self.last or m.open))
        out = {}
        n = len(self.rows)
        if n >= 5:
            h, l = turns(self.rows)
            if h:
                self.highs.append((n - 3, self.rows[-3].high))
            if l:
                self.lows.append((n - 3, self.rows[-3].low))
        if live:
            if not self.ready:
                raise ValueError("LXJ_WARMUP")
            if not n and self.use_pivot and self.pivot[0][5] <= self.pivot[0][3]:
                self.stats["pivot_inverted_sessions"] += 1
            if v and m.volume:
                if (
                    not self.vwap
                    and abs(self.gap_size) >= D(".3") * self.atrday
                    and self.gap_size * (self.op - v) > 0
                ):
                    self.gap = 1 if self.gap_size > 0 else -1
                if n and self.vwap:
                    out = self.signals(m, v, a, b, ma)
        self.last = m.close
        self.rows.append(m)
        self.vwap = v
        self.vol.append(m.volume)
        self.hi = max(self.hi, m.high) if n else m.high
        self.lo = min(self.lo, m.low) if n else m.low
        if n == 14:
            self.levels.update((self.hi, self.lo))
        return ma, out

    def signals(self, m, v, a, b, ma):
        n = len(self.rows)
        t = self.tick
        atr = sum(self.ranges) / 14
        delta = max(t, D(".1") * atr)
        eps = max(2 * t, D(".15") * atr)
        near = max(t, HALF * atr)
        avg = D(sum(self.vol)) / 20
        loud = m.volume >= D("1.5") * avg and avg > 0
        fast = self.sums[10] / 10
        result = {}
        candidates = set()
        x = m.close

        def offer(k, side, stop, branch, target=None):
            self.stats[f"{k}.raw"] += 1
            if target is None:
                targets = [
                    z
                    for z in (
                        *self.levels,
                        self.hi,
                        self.lo,
                        v,
                        ma,
                        fast,
                        self.sums[50] / 50,
                        self.sums[200] / 200,
                    )
                    if (z - x) * side > 0
                ]
                if not targets:
                    self.stats[f"{k}.no_target"] += 1
                    return
                target = min(targets, key=lambda z: (z - x) * side)
            if not admissible(side, x, stop, target):
                self.stats[f"{k}.rr"] += 1
                return
            if k in candidates:
                if k in result and result[k].side != side:
                    result.pop(k)
                return
            candidates.add(k)
            result[k] = Plan(side, stop, target, branch, x)

        for s in (1, -1):
            peak = self.hi if s > 0 else self.lo
            far = self.lo if s > 0 else self.hi
            edge = m.low if s > 0 else m.high
            up = (x - m.open) * s > 0 and (x - self.last) * s > 0

            def test(z):
                return -eps <= (edge - z) * s <= eps and 0 < (x - z) * s <= near

            def broke(z):
                return (self.last - z) * s <= 0 and (x - z) * s >= delta

            room = (x - far) * s < self.atrday
            if n < 30 and self.gap == s:
                if s in self.traps and loud and up and 0 < (x - v) * s <= near:
                    offer(8, s, edge - s * t, "TRAP")
                    self.traps.clear()
                    self.gap = 0
                elif (edge - v) * s <= eps and (x - self.op) * s < 0:
                    self.traps.add(s)
            if (
                loud
                and (a - b) * s <= 0 < (fast - ma) * s
                and abs(a - b) <= eps
                and (self.last - b) * s <= 0 < (x - ma) * s
            ):
                self.cross = {s: n}
                offer(5, s, ma - s * t, "MA_BREAK")
            elif s in self.cross and (fast - ma) * s <= 0:
                self.cross.pop(s)
            elif s in self.cross and test(ma) and up:
                self.cross.pop(s)
                if loud:
                    offer(5, s, ma - s * t, "MA_RETEST")
            if (self.last - self.vwap) * s >= HALF * atr:
                self.excursion.add(s)
            if (x - v) * s < -eps:
                self.excursion.discard(s)
            if loud and up and test(v) and s in self.excursion:
                offer(4, s, v - s * t, "VWAP")
                self.excursion.discard(s)
            for key, (z, j) in list(self.broken.items()):
                k, side = key
                if side != s:
                    continue
                if (x - z) * s < -eps:
                    self.broken.pop(key)
                elif loud and up and test(z):
                    self.broken.pop(key)
                    if k != 7 or room:
                        offer(k, s, z - s * eps, "RETEST")
            if not loud:
                continue
            for z in sorted(self.levels, reverse=s == 1):
                if broke(z):
                    self.broken[1, s] = (z, n)
                    if (x - z) * s <= near:
                        offer(1, s, z - s * eps, "LEVEL")
                    break
            if n >= 5 and broke(peak) and room:
                self.broken[7, s] = (peak, n)
                recent = self.rows[-5:]
                if (
                    max(r.high for r in recent) - min(r.low for r in recent) <= 3 * atr
                    and (x - peak) * s <= near
                ):
                    offer(7, s, peak - s * eps, "EXTREME")
            if n >= 20:
                prior = self.rows[-20:]
                top = max(r.high for r in prior)
                bottom = min(r.low for r in prior)
                z = top if s > 0 else bottom
                if (
                    broke(z)
                    and (x - z) * s <= near
                    and sum(self.volumes_last5()) <= 4 * avg
                ):
                    if (
                        2 * eps < top - bottom <= 3 * atr
                        and separated(
                            [i for i, r in enumerate(prior) if top - r.high <= eps]
                        )
                        and separated(
                            [i for i, r in enumerate(prior) if r.low - bottom <= eps]
                        )
                    ):
                        offer(2, s, z - s * eps, "RANGE")
                    flat, slope = (
                        (self.highs, self.lows) if s > 0 else (self.lows, self.highs)
                    )
                    line = [r * s for i, r in slope[-3:] if i >= n - 20]
                    if (
                        len(line) == 3
                        and line[0] < line[1] < line[2]
                        and len(
                            [
                                1
                                for i, r in flat[-2:]
                                if i >= n - 20 and abs(z - r) <= eps
                            ]
                        )
                        == 2
                    ):
                        offer(3, s, z - s * eps, "TRIANGLE")
            if up and 3 <= n < 90:
                self.abc(s, m, peak, atr, ma, v, eps, offer)
            if self.use_pivot:
                r, l = self.pivot if s > 0 else self.pivot[::-1]
                for i in (2, 3):
                    z = l[i]
                    if test(z) and up:
                        key = (s, i)
                        if n - self.verified.setdefault(key, n) >= 3:
                            offer(9, s, z - s * eps, f"REVERT_{i + 1}", r[i])
                if broke(r[3]):
                    if (r[5] - x) * s <= 0:
                        self.stats["pivot_bad_target"] += 1
                    else:
                        offer(9, s, r[3] - s * eps, "PIVOT_BREAK", r[5])
        return result

    def volumes_last5(self):
        return [r.volume for r in self.rows[-5:]]

    def abc(self, s, m, peak, atr, ma, v, eps, offer):
        high = lambda r: r.high if s > 0 else r.low
        low = lambda r: r.low if s > 0 else r.high
        if (m.close - high(self.rows[-1])) * s <= 0:
            return
        j = next(i for i, r in enumerate(self.rows) if high(r) == peak)
        if not 0 < j < len(self.rows) - 1:
            return
        i = min(range(j), key=lambda k: s * low(self.rows[k]))
        ab = self.rows[i : j + 1]
        bc = self.rows[j + 1 :]
        size = s * (peak - low(ab[0]))
        c = min(s * low(r) for r in bc) * s
        if size < D("1.5") * atr or not D(".2") <= s * (peak - c) / size <= D(".7"):
            return
        if min(abs(c - ma), abs(c - v)) > eps:
            return
        if sum(r.volume for r in ab) * len(bc) > sum(r.volume for r in bc) * len(ab):
            offer(6, s, c - s * self.tick, "ABC")
