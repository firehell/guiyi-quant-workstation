"""JM V5 for the isolated paired Paper host. No matching or portfolio writes.

The native research rules have an internal endpoint clock (15m + 1 microsecond).
Only admit a clock step after the *actual* completed originals have arrived.
All outward observations carry the actual confirmation and receipt timestamps.
"""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D

from app.backtest_center.subing_jm_native import DecisionState, queue_entry
from app.compute_runtime.owned_live import verify_minute_original
from app.market_data.aggregation import expected_intraday_ends
from app.market_data.domain import BarFrequency
from app.market_data.observation_stream import completed_observation_id, FORWARD_MAX_DELAY
from app.market_data.research_inputs import _wire, payload_hash
from app.subing_model.pipeline import bar
from guiyi_quant import subing_original_risk23 as p7, subing_original_risk27 as p9
from guiyi_quant.htdy_paper import CAPITAL, JMObservation, require
from guiyi_quant.htdy_paper.local import _restore
from guiyi_quant.newow.trend_band import _page_average
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import (
    ExecutionMinute,
    Fill,
    Lot,
    Position,
    ResearchPolicy,
    SubmitExit,
)
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import (
    htdy_forward_terms as provider,
    subing_candidate_trend102 as trend,
    subing_original_management84 as management,
    subing_original_quarter89 as quarter,
    subing_original_replay89 as ref,
)

VERSION = "shared_jm_v5_physical_forward_1"
universe = ref.chain.base.entry.universe
PERIODS = ("15m", "30m", "60m")


def input_digest(candle):
    """Exact numerical identity even when Live and Canonical pad decimals differently."""

    def number(value):
        return value.as_integer_ratio() if value is not None else None

    return payload_hash(
        [
            candle.trading_day,
            candle.bar_end,
            *(
                number(getattr(candle, f))
                for f in ("open", "high", "low", "close", "volume", "turnover", "open_interest")
            ),
        ]
    )


class Prefix(ref.chain.base.management.PhysicalEvidence):
    """Index the same physical indicators as the V5 archive, never a continuous symbol."""

    def __init__(self, contract, series, first):
        # Build all factors from listing. Phase controls use as signals, not warm-up.
        frequencies = {}
        for freq, bars in series.items():
            prices = {(c.bar_end, c.trading_day): c for c in bars}
            require(len(prices) == len(bars), "PAPER_JM_DUPLICATE")
            rows = list(universe.factor_rows(freq, prices, prices, {}, first=first))
            require(
                len(rows) >= 120
                and rows[-1]["factor_ready"]
                and all(r["quality"] == "VERIFIED" for r in rows),
                "PAPER_JM_WARMUP",
            )
            frequencies[freq] = dict(bars=rows)
        raw = frequencies["15m"]["bars"]
        self.cross = None
        if raw[-1]["phase"] == "OWNED":
            crosses = universe._crosses("jm", contract, "15m", frequencies)
            if crosses and crosses[-1]["bar_end"] == raw[-1]["bar_end"]:
                self.cross = _wire(crosses[-1])
        item = dict(product="jm", physical_contract=contract, frequencies=_wire(frequencies))
        identity = payload_hash(
            [VERSION, contract, {f: [r["source"] for r in v["bars"]] for f, v in frequencies.items()}]
        )
        self._index(item, identity, {f: dict(owned_status="VERIFIED") for f in frequencies})
        self.tape = ref.chain.base.entry.Tape(item)

    def entry(self, at):
        cross = self.cross
        if not cross or datetime.fromisoformat(cross["bar_end"]) != at:
            return None
        scale = ref.chain.h.rank.RankTape(self.data["15m"], contract=self.contract, frequency="15m").evaluate(
            cross
        )
        row = ref.chain.h.w.f.apply_rules(self.tape.judge(cross), cross, scale=scale)
        side = row["side"]
        if row["action"] != "OPEN_" + side:
            return None

        def prior(frequency):
            # Same-clock 30/60 minute completions are excluded even when already received.
            history = trend._history(self.contract, frequency, self.data[frequency], stop=at + p9.TICK)
            return trend._prior([b.known for b, _, _ in history], history, at, stop=at + p9.TICK)

        x, y = prior("30m"), prior("60m")
        if not trend._allow(side, x[1].direction, y[1].direction, x[2].regime, y[2].regime, False)["V2"]:
            return None
        if side == "SHORT":
            history = [r for r in self.data["60m"] if datetime.fromisoformat(r["confirmed_at"]) < at][-10:]
            require(len(history) == 10, "PAPER_JM_COLOR_UNPROVEN")
            average = _page_average(
                tuple((float(r["close"]) + float(r["high"]) + float(r["low"])) / 3 for r in history)
            )
            if float(history[-1]["close"]) >= average:
                return None
        return dict(side=side, evidence=row["evidence"])


class Policy(ref.base.Replay):
    """Use the native decision-only book, including P9 handover and quarter reduction."""

    def __init__(self, uid, calendar, prefix):
        self.policy, self.arm = VERSION, ref.chain.PROBE
        self.attempts, self.managed, self.reviews = [], [], []
        self.book = DecisionState(uid, ResearchPolicy(("jm",), initial_cash=CAPITAL), calendar=calendar)
        key = prefix.contract
        self.segments = {key: (prefix.tape, prefix)}
        self.managers = {
            key: management.ManagementReplay(
                "jm", key, tuple(s for day in calendar for s in day.sessions), require_p9_handover=True
            )
        }
        ref.manager.install(self)
        quarter.install(self)


class Sleeve:
    """Derive JM-only contributions and completed rounds from the actual local fills."""

    def __init__(self, entries, day):
        signals = {}
        self.cash = self.start = CAPITAL
        self.starts = {}
        self.signed = self.losses = 0
        self.halted = self.changed = None
        self.round = []
        self.closed_today = []
        self.day_halt = False
        for command, item in entries:
            op = item["operation"]
            if op in ("plan", "defer"):
                obs = _restore(item["facts"]["signal"])
                if isinstance(obs, JMObservation):
                    signals[obs.source_id] = obs
                    if obs.action == "OPEN" and self.halted and obs.day > self.halted:
                        # Only an independently qualified P7 recovery can emit a fresh OPEN.
                        self.halted, self.losses = None, 0
                    if obs.day == day and p7.DAILY in obs.reason:
                        self.day_halt = True
            elif op == "mark" and item["effect"]["settlement"]:
                facts = _restore(item["facts"])
                require(facts["day"] < day, "PAPER_JM_SETTLED_DAY")
                self.start = self.cash
                if self.signed:
                    mark = facts["marks"][self.contract][0]
                    self.start += self.signed * self.multiplier * (mark - self.entry)
                self.starts[facts["day"]] = self.start
            elif op == "execute" and not item["effect"]:
                minute = _restore(item["facts"]["bar"])
                if minute.contract.startswith("JM"):
                    self.changed = minute.bar_end
            elif op == "execute" and item["effect"]:
                fill = _restore(item["effect"])
                if not fill["contract"].startswith("JM"):
                    continue
                minute = _restore(item["facts"]["bar"])
                self.changed = minute.bar_end
                obs = signals.get(fill["signal"])
                qty = fill["signed_quantity"]
                price = fill["price"]
                gross = D(0)
                if fill["effect"] == "open":
                    require(not self.signed and obs and obs.action == "OPEN", "PAPER_JM_OPEN_RECEIPT")
                    self.entry, self.contract = price, minute.contract
                    self.multiplier, self.before = minute.multiplier, self.cash
                else:
                    require(
                        self.signed * qty < 0
                        and abs(qty) <= abs(self.signed)
                        and self.contract == minute.contract
                        and self.multiplier == minute.multiplier,
                        "PAPER_JM_EXIT_RECEIPT",
                    )
                    gross = -qty * (price - self.entry) * self.multiplier
                self.signed += qty
                self.cash += gross - fill["fee"]
                self.round.append((command, obs, minute, fill, gross, self.cash))
                if not self.signed:
                    if minute.day == day:
                        self.closed_today.append(tuple(self.round))
                    self.round.clear()
                    self.losses = self.losses + 1 if self.cash < self.before else 0
                    if self.losses >= p7.rules.STREAK:
                        self.halted = minute.day

    def receive(self, policy, record):
        command, obs, minute, raw, gross, cash = record
        key, at, qty = minute.contract, minute.bar_end, abs(raw["signed_quantity"])
        book, manager = policy.book, policy.managers[key]
        if obs.action == "OPEN":
            side = "LONG" if raw["signed_quantity"] > 0 else "SHORT"
            decision = obs.source_id
            stamp = obs.end + p9.TICK
            manager.queue(EntryIntent(decision, "jm", key, side, stamp, "15m", obs.end, obs.day))
            basis = p9.Basis(
                key, side, "15m", obs.end, obs.risk_stop + (15 if side == "LONG" else -15), obs.window_digest
            )
            book.plans[decision] = (basis, None)
            book.positions[key] = Position(
                decision, "jm", key, side, [Lot(qty, raw["price"], minute.day)], obs.risk_stop
            )
            book.round_legs[key] = []
            action = "OPEN"
        else:
            request = book.pending_exits.pop(key)
            held = book.positions[key]
            require(
                request.action == "REDUCE"
                and request.quantity == qty < held.quantity
                and obs.action == "REDUCE"
                and obs.end <= request.confirmed_at <= obs.end + p9.TICK
                and "|".join(request.reasons) == obs.reason,
                "PAPER_JM_REDUCTION_DRIFT",
            )
            side, decision, action = held.side, request.intent_id, request.action
            held.lots[0] = replace(held.lots[0], quantity=held.quantity - qty)
        fill = Fill(
            command,
            decision,
            key,
            side,
            action,
            qty,
            raw["price"],
            raw["fee"],
            raw["effect"],
            gross,
            at,
            at,
            minute.day,
            raw["source"],
            raw["terms"],
            raw["fee_source"],
        )
        book.round_legs[key].append(fill)
        manager.receive(fill)
        return cash


def _minute(candle, facts, terms, sessions, source):
    # Internal time is the research kernel index. The caller verified both real
    # clocks and the original before projecting to this index.
    end = candle.bar_end
    session = next(s for s in sessions if s.start < end <= s.end)
    require(terms.known < end and terms.minimum == 1, "PAPER_JM_TERMS_UNPROVEN")
    b = StrategyBar(
        "jm",
        terms.contract,
        "1m",
        end,
        terms.day,
        candle.open,
        candle.high,
        candle.low,
        candle.close,
        candle.volume,
        candle.open_interest,
        source,
        end,
        session_open_at=session.start,
        session_close_at=sessions[-1].end,
    )
    return ExecutionMinute(ExecutionBar(b, facts), end, terms.known, True, terms.minimum, terms.maximum)


def _sessions(day, windows, contract):
    evidence = payload_hash([contract, day, [(s.start, s.end) for s in windows]])
    return p7.InstrumentDay(
        contract, tuple(p7.SessionProof(day, s.start, s.end, windows[0].start, evidence) for s in windows)
    )


class JM:
    def __init__(self, feed, terms_root=None, *, verify_input=None):
        self.verify_input = verify_input
        self.feed, self.root = feed, terms_root
        self.day = self.prefix = None

    def prepare(self, day):
        if day == self.day:
            return self.proof
        key = self.feed._day(day).contracts["jm"]
        series, hashes = {}, {}
        with self.feed._market() as (market, _):
            listed = market.contract_lifecycle_start(symbol="jm", contract=key)
            prior = market.previous_trading_day("jm", day)
            sessions = market.session_windows(symbol="jm", trading_day=day)
            end = market.session_windows(symbol="jm", trading_day=prior)[-1].end
            for f in universe.FREQUENCIES:
                expected = market.expected_contract_replay_endpoints(
                    symbol="jm",
                    contract=key,
                    frequency=BarFrequency(f),
                    trading_day=prior,
                    cutoff=end,
                    since=listed,
                )
                prices, gaps, error = universe._read_part(market, "jm", key, BarFrequency(f), expected, end)
                require(
                    not gaps and not error and expected and set(prices) == set(expected),
                    "PAPER_JM_PREFIX_GAP",
                )
                series[f] = [prices[p] for p in expected]
                hashes[f] = payload_hash([b.as_record() for b in series[f]])
        prefix = Prefix(key, series, day)
        self.proof = dict(
            contract=key,
            through=str(prior),
            counts={f: len(v) for f, v in series.items()},
            hashes=hashes,
            version=VERSION,
        )
        self.day, self.key, self.series, self.prefix = day, key, series, prefix
        self.sessions = {day: _sessions(day, sessions, key)}
        self.minutes, self.live, self.inputs = {}, {}, {}
        self.index = None
        self.checked = set()
        return self.proof

    def _original(self, d, f, at, now):
        oid = completed_observation_id(d, self.key, f, at)
        if oid not in self.live:
            try:
                original = self.feed.stream.read_original(d, oid)
            except ValueError as exc:
                raise ValueError("PAPER_JM_PREFIX_PENDING") from exc
            require(
                verify_minute_original(original, "jm", self.key, f, d) == at, "PAPER_JM_ORIGINAL_UNPROVEN"
            )
            self.live[oid] = original
        event = self.live[oid]
        require(event.confirmed_at <= now, "PAPER_JM_PREFIX_PENDING")
        return event

    def _update(self, at, now, first):
        active = self.feed._day(self.day)
        ends = {f: tuple(x for x in active.ends["jm", f] if x <= at) for f in PERIODS}
        identity = (first, tuple(len(v) for v in ends.values()))
        if self.index == identity:
            return
        series = dict(self.series)
        for f, stamps in ends.items():
            rows = []
            for x in stamps:
                ev = self._original(self.day, f, x, now)
                rows.append(bar(ev.data))
            series[f] = series[f] + rows
        self.prefix = Prefix(self.key, series, first)
        self.index = identity

    def _facts(self, terms, now):
        day = terms.day
        if day not in self.inputs:
            previous = provider.load_previous_settlement(self.root, day, self.key, now)
            facts = ExecutionFacts(
                self.key,
                day,
                terms.tick,
                terms.multiplier,
                previous,
                terms.margin_rate,
                terms.margin_rate,
                terms.limit_up,
                terms.limit_down,
                terms.fees,
                terms.source_id,
            )
            self.inputs[day] = terms, facts
        require(self.inputs[day][0] == terms, "PAPER_JM_TERMS_DRIFT")
        return self.inputs[day][1]

    def _history(self, first, now):
        if first == self.day or first in self.inputs:
            return
        with self.feed._market() as (market, _):
            prior = market.previous_trading_day("jm", self.day)
            owners = market.main_contracts(symbol="jm", since=first, through=prior)
            calendar = market.calendar_day_facts(symbol="jm", since=first, through=prior)
            require(
                tuple(d for d, _ in calendar)
                == tuple(first + timedelta(days=i) for i in range((prior - first).days + 1))
                and tuple(row.trade_date for row in owners) == tuple(d for d, trading in calendar if trading)
                and owners
                and owners[0].trade_date == first
                and owners[-1].trade_date == prior
                and all(x.contract == self.key for x in owners),
                "PAPER_JM_HOLDING_RANK",
            )
            for row in owners:
                day = row.trade_date
                sessions = market.session_windows(symbol="jm", trading_day=day)
                ends = expected_intraday_ends(sessions, "1m")
                expected = tuple((at, day) for at in ends)
                prices, gaps, error = universe._read_part(
                    market, "jm", self.key, BarFrequency.M1, expected, ends[-1]
                )
                require(not gaps and not error and set(prices) == set(expected), "PAPER_JM_HOLDING_GAP")
                self.minutes[day] = [prices[p] for p in expected]
                self.sessions[day] = _sessions(day, sessions, self.key)
        for d in sorted(self.minutes, reverse=True):
            self._facts(provider.load_terms(self.root, d, self.key, now), now)

    def _verified(self, freq, candle):
        key = (freq, candle.bar_end)
        if key not in self.checked:
            require(self.verify_input is not None, "PAPER_JM_INPUT_BINDING_REQUIRED")
            self.verify_input(candle.trading_day, freq, candle.bar_end, input_digest(candle))
            self.checked.add(key)
        return candle

    def _daily_halt(self, sleeve, now):
        # An earlier CLEAR need not have a P7 reason, even when floating loss
        # crosses the threshold while the order is still waiting for execution.
        for records in sleeve.closed_today:
            if records[0][2].contract != self.key:
                # Roll exits use the old contract's own quotes. We cannot infer
                # its intraday exposure from the successor's completed stream.
                continue
            for record, following in zip(records, records[1:]):
                start, stop = record[2].bar_end, following[2].bar_end
                if following[2].day != self.day:
                    continue
                quantity = sum(r[3]["signed_quantity"] for r in records if r[2].bar_end <= start)
                entry = records[0][3]["price"]
                for t in self.feed._day(self.day).ends["jm", "1m"]:
                    if start <= t < stop:
                        candle = self._verified("1m", bar(self._original(self.day, "1m", t, now).data))
                        if (entry - candle.close) * quantity * record[2].multiplier >= sleeve.start / 20:
                            return True
        return False

    def _held(self, sleeve, policy, at, now):
        records = {record[2].bar_end: record for record in sleeve.round}
        start = min(records)
        for f in PERIODS:
            for c in reversed(self.series[f]):
                if c.bar_end < start:
                    break
                self._verified(f, c)
            for t in self.feed._day(self.day).ends["jm", f]:
                if start <= t < at:
                    self._verified(f, bar(self._original(self.day, f, t, now).data))
        book, manager = policy.book, policy.managers[self.key]
        cash = None
        for item in book.calendar:
            day = item.sessions[0].trading_day
            terms, facts = self.inputs[day]
            if day == self.day:
                candles = (
                    bar(self._original(day, "1m", t, now).data)
                    for t in self.feed._day(day).ends["jm", "1m"]
                    if start <= t <= at
                )
                previous = sleeve.start
            else:
                candles = (c for c in self.minutes[day] if start <= c.bar_end)
                prior = [value for d, value in sleeve.starts.items() if d < day]
                previous = prior[-1] if prior else CAPITAL
            for c in candles:
                end = c.bar_end
                if end < at:
                    self._verified("1m", c)
                minute = _minute(c, facts, terms, item.sessions, input_digest(c))
                if end in records:
                    receipt = records[end][2]
                    require(
                        (receipt.open, receipt.low, receipt.high, receipt.volume)
                        == (c.open, c.low, c.high, c.volume)
                        and receipt.terms_id == terms.source_id,
                        "PAPER_JM_FILL_INPUT_DRIFT",
                    )
                    if end == start:
                        book.observe(minute, sleeve.before, previous)
                    cash = sleeve.receive(policy, records[end])
                book.observe(minute, cash, previous)
                policy.sync_exit(self.key)
                if book.expects_management_close(self.key):
                    policy.manage(minute)
                if obligation := manager.minute_mark(minute):
                    book.apply(SubmitExit(obligation))
        require(
            book.last_at == at
            and manager.state.quantity == abs(sleeve.signed)
            and manager.pending == book.pending_exits.get(self.key),
            "PAPER_JM_POLICY_DRIFT",
        )
        return manager.pending

    def evaluate(self, event, now, state, entries, terms):
        day = event.trading_day
        self.prepare(day)
        at = verify_minute_original(event, "jm", self.key, "1m", day)
        require(
            terms.day == day
            and terms.contract == self.key
            and state.activated < at <= now <= at + FORWARD_MAX_DELAY
            and at in self.feed._day(day).ends["jm", "1m"]
            and self._original(day, "1m", at, now) == event,
            "PAPER_JM_ENDPOINT_UNBOUND",
        )
        held = [x for x in state.positions if x.contract.startswith("JM")]
        pending = [x for x in state.pending if x.terms.contract.startswith("JM")]
        deferred = [x for x in state.deferred if x.contract.startswith("JM")]
        if (
            held
            and held[0].contract != self.key
            or any(
                x.decision.role != "JM_REDUCE" or x.expected_end - timedelta(minutes=1) <= now
                for x in pending
            )
            or any(x.action != "REDUCE" for x in deferred)
        ):
            return None
        if not held and at not in self.feed._day(day).ends["jm", "15m"]:
            return None
        sleeve = Sleeve(entries, day)
        require((held[0].signed if held else 0) == sleeve.signed, "PAPER_JM_POSITION_DRIFT")
        if not held and (sleeve.changed == at or sleeve.day_halt):
            return None
        first = held[0].entered if held else day
        self._update(at, now, first)
        candle = bar(event.data)
        for f in PERIODS:
            latest = self.prefix.data[f][-1]
            if datetime.fromisoformat(latest["bar_end"]) == at:
                require(D(latest["close"]) == candle.close, "PAPER_JM_CLOSE_DRIFT")
        self._history(first, now)
        facts = self._facts(terms, now)
        calendar = tuple(self.sessions[d] for d in sorted(self.sessions) if first <= d <= day)
        policy = Policy(payload_hash([VERSION, state.group, state.activated]), calendar, self.prefix)
        sign = 1 if sleeve.signed > 0 else -1
        if held:
            request = self._held(sleeve, policy, at, now)
            if request is None or (pending or deferred) and request.action != "CLEAR":
                return None
            require(at <= request.confirmed_at <= at + p9.TICK, "PAPER_JM_MISSED_EXIT")
            action = "CLOSE" if request.action == "CLEAR" else "REDUCE"
            delta, stop, reason = -sign * request.quantity, None, "|".join(request.reasons)
        else:
            signal = self.prefix.entry(at)
            if not signal or self._daily_halt(sleeve, now):
                return None
            minute = _minute(candle, facts, terms, self.sessions[day].sessions, event.observation_id)
            book = policy.book
            if sleeve.halted:
                book.risk = replace(
                    book.risk, counters=(("jm", sleeve.losses),), halted_products=(("jm", sleeve.halted),)
                )
            book.observe(minute, sleeve.cash, sleeve.start)
            if queue_entry(policy, minute, signal) != "QUEUED":
                return None
            opening = book.pending_opens[self.key]
            action, delta = "OPEN", opening.quantity * (1 if opening.side == "LONG" else -1)
            stop, reason = opening.risk_stop, "V5_RANK59_P17_TREND"
        confirmed = max(
            self._original(day, f, at, now).confirmed_at
            for f in ("1m", *PERIODS)
            if at in self.feed._day(day).ends["jm", f]
        )
        evidence = payload_hash(
            [
                VERSION,
                self.prefix.identity,
                event.observation_id,
                confirmed,
                terms.source_id,
                action,
                delta,
                stop,
                reason,
                sleeve.cash,
            ]
        )
        return JMObservation(
            state.group,
            event.observation_id,
            evidence,
            self.key,
            "15m",
            day,
            at,
            confirmed,
            now,
            ("buy" if delta > 0 else "sell",),
            reference_price=candle.close,
            action=action,
            quantity=abs(delta),
            risk_stop=stop,
            jm_cash=sleeve.cash,
            reason=reason,
        )
