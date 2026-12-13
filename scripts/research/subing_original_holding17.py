"""Run the completed JM training tape through three separate given short management scopes."""

from collections import Counter, deque
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding17 as policy
from guiyi_quant import subing_original_short15 as bridge
from guiyi_quant import subing_original_short_structure as structure
from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, SubmitExit, replay_account
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original.holding import HoldingObservation
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_short14 as classroom
from scripts.research import subing_original_short_structure as geometry
from scripts.research.subing_original_batch6 import encoded, publish
from scripts.research.subing_original_clock_check import c, data, inputs


ROOT = classroom.ROOT
OUT = ROOT / "output/subing-original-evidence-17/holding"
FREQS = ("15m", "30m", "60m")
HIGHER = {"15m": "30m", "30m": "60m"}
REPORT = OUT / "report-v3.json"


def _archive():
    _, raw, since, through, hashes, tape, days = data("training")
    return _physical_archive(raw, since, through, hashes, tape, days)


def _physical_archive(raw, since, through, hashes, tape, days):
    minutes = tuple(c.blind.recorded_minute(record) for record in tape)
    windows = {date.fromisoformat(day["day"]): tuple(c.SessionWindow(datetime.fromisoformat(window["start"]),
               datetime.fromisoformat(window["end"])) for window in day["sessions"]) for day in days}
    expected, _, _ = c._decision_rows(raw, since, hashes)
    coverage = c._validate_overlapping_bars(expected, minutes, windows)
    clocks = {}
    for proof in days:
        day = date.fromisoformat(proof["day"])
        if (proof["status"], proof["contract"], proof["rank1"]) != ("VERIFIED", "JM2605", True):
            raise ValueError("HOLDING17_DAY_IDENTITY")
        sessions = windows[day]
        ends = c.expected_intraday_ends(sessions, "1m")
        clocks[day] = {f: bridge.ArchivedDayClock(day, "jm", "JM2605", f, proof["source_sha256"],
            tuple((window.start, window.end) for window in sessions), ends, c.expected_intraday_ends(sessions, f))
            for f in FREQS}
    warmth = {f: tuple(geometry._input_bars([row for row in raw[f] if row["trading_day"] < str(since)], f))
               for f in FREQS}
    factors = {f: {c.end(row): row for row in raw[f] if str(since) <= row["trading_day"] <= str(through)} for f in FREQS}
    if {(f, end) for f, rows in factors.items() for end in rows} != coverage:
        raise ValueError("HOLDING17_BAR_COVERAGE")
    return minutes, clocks, warmth, factors, hashes


class Stream:
    def __init__(self, clocks, warmth, factors):
        self.clocks, self.factors = clocks, factors
        self.cursor, self.last, self.latest_sides, self.means = {}, {}, {}, {}
        for f, bars in warmth.items():
            self.cursor[f], _ = geometry._scan(f, bars)
            self.last[f] = bars[-1]
            self.means[f] = deque((bar.close for bar in bars[-21:]), maxlen=21)
        self.day = None
        self.engines = {}
        self.episodes, self.trace = [], []
        self.bars, self.shapes = Counter(), Counter()
        self.structure_events = []

    def start_day(self, day):
        if self.day is not None:
            self.finish_day()
        self.day = day
        self.engines = {f: bridge.GivenShortReplay(OriginalAccount(f"holding17:{day}:{f}:given-short",
                        ResearchPolicy(("jm",))), "jm", "JM2605", clock) for f, clock in self.clocks[day].items()}

    def finish_day(self):
        for f, engine in self.engines.items():
            account = engine.account
            unresolved = getattr(engine.position, "unresolved", None)
            self.episodes.append(dict(day=self.day, frequency=f, plan=asdict(engine.opening) if engine.opening else None,
                unresolved=asdict(unresolved) if unresolved else None, final=journal.projection(account)))

    def restore_accounts(self):
        """Restore independent account state from serialized prefix commands before resuming the tape."""
        for engine in self.engines.values():
            account = engine.account
            commands = [journal._record(command) for command in account.tape]
            restored = replay_account(account.run_id, account.policy, (journal._command(row) for row in commands))
            if journal.projection(account) != journal.projection(restored):
                raise ValueError("HOLDING17_ACCOUNT_RESTORE")
            engine.account = restored

    def step(self, minute):
        bar = minute.execution.bar
        at = bar.bar_end
        if self.day != bar.trading_day:
            self.start_day(bar.trading_day)
        for engine in self.engines.values():
            engine.apply_minute(minute)
            if at == engine.clock.management_ends[0]:
                engine.request_given_short(quantity=4, risk_stop=bar.close + D(10))
        ready_sides = {}
        for f, engine in self.engines.items():
            row = self.factors[f].get(at)
            if row is None:
                continue
            previous = self.last[f]
            known = minute.received_at + bridge.TICK
            observation = structure.chart.ReviewBar("jm", "JM2605", f, geometry.chart.SEGMENT, at, known, previous.bar_end,
                *(D(str(row[key])) for key in ("high", "low", "close", "dif", "dea")))
            self.cursor[f], point = structure.step(self.cursor[f], observation)
            self.last[f] = observation
            self.means[f].append(observation.close)
            self.bars[f] += 1
            for key in ("bottom", "later_golden_cross", "box_break", "box_reentry"):
                witness = getattr(point, key)
                if witness is not None:
                    self.shapes[f, key] += 1
                    self.structure_events.append(dict(frequency=f, bar_end=at, known_at=known, kind=key, witness=asdict(witness)))
            ema = D(str(row["ema"]))
            ready_sides[f] = HoldingObservation("jm", "JM2605", f, at, known, observation.close < ema)
            if engine.state.quantity:
                technical = ExitObservation("jm", "JM2605", f, at, known, observation.close, previous.bar_end,
                                             previous.low, previous.high, ema)
                higher = self.latest_sides.get(HIGHER.get(f))
                owned = engine.account.positions["JM2605"]
                floating = sum((lot.price - bar.close) * lot.quantity * minute.execution.facts.multiplier for lot in owned.lots)
                frame = bridge.ShortHoldingFrame(technical, self.day, True, previous.confirmed_at, higher=higher,
                                                 gross_floating=floating, mark_at=minute.received_at)
                self._assess(f, engine, frame, point)
        self.latest_sides.update(ready_sides)

    def _assess(self, f, engine, frame, point):
        at = frame.bar.bar_end
        known = frame.bar.confirmed_at
        sma = sum(self.means[f]) / 21
        result = policy.assess(policy.start(engine.position), frame, point, chart_sma21=sma)
        step = result.holding
        engine.position, engine.state = step.position, step.position.decision
        if step.status == "EXIT_INTENT":
            engine.account.apply(SubmitExit(step.exit))
        self.trace.append(dict(day=self.day, frequency=f, bar_end=at, known_at=known, quantity=engine.state.quantity,
            status=step.status, observations=step.observations, course_actions=result.course_actions,
            course_sma21=sma, conditional_structure=result.conditional_structure,
            handover_review_only=result.hypothetical_handover,
            higher_end=frame.higher.bar_end if frame.higher else None,
            higher_known_at=frame.higher.confirmed_at if frame.higher else None,
            unresolved_since=result.unresolved.bar_end if result.unresolved else None, later_known_clear_withheld=result.withheld_known_clear,
            obligation=asdict(step.exit) if step.exit else None))


def _run(archive, *, restart_at=None):
    minutes, clocks, warmth, factors, _ = archive
    cursor = Stream(clocks, warmth, factors)
    checkpoint = None
    for count, minute in enumerate(minutes, 1):
        cursor.step(minute)
        if count == restart_at:
            checkpoint = {"minute": count, "trace_count": len(cursor.trace), "trace_sha256": payload_hash(cursor.trace),
                          "structure_count": len(cursor.structure_events),
                          "structure_sha256": payload_hash(cursor.structure_events)}
            cursor.restore_accounts()
    cursor.finish_day()
    return cursor, checkpoint


def replay():
    archive = _archive()
    minutes, clocks, _, _, hashes = archive
    cursor, _ = _run(archive)
    checkpoint = 7000
    restored = subprocess.run([sys.executable, "-B", "-m", "scripts.research.subing_original_holding17", "--resume", str(checkpoint)],
                              check=True, capture_output=True, text=True)
    parity = json.loads(restored.stdout)
    if (parity["trace_sha256"] != payload_hash(cursor.trace) or parity["episodes_sha256"] != payload_hash(cursor.episodes)
            or parity["structure_sha256"] != payload_hash(cursor.structure_events)
            or parity["checkpoint"]["structure_sha256"] != payload_hash(cursor.structure_events[:parity["checkpoint"]["structure_count"]])
            or parity["checkpoint"]["trace_sha256"] != payload_hash(cursor.trace[:parity["checkpoint"]["trace_count"]])):
        raise ValueError("HOLDING17_FRESH_PROCESS_DIVERGENCE")
    clip = ROOT / "output/subing-original-evidence-16/course-index/026-1200.json"
    evidence = json.loads(clip.read_bytes())
    video = ROOT.parent / "期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）" / evidence["video"]
    snapshots = classroom._capture_frames(video, evidence["source"], (1224, 1248, 1255, 1276))
    return _wire(dict(policy=policy.POLICY, scope="OPENED_JM2605_TRAINING_GIVEN_SHORTS_ONLY", autonomous_entries=0,
        independent_blind_score=None, training_index=inputs.old.INDEX, market_sha256=hashes, days=len(clocks), minutes=len(minutes),
        market_completed_bars=cursor.bars, market_structure_counts={f: {key: n for (frequency, key), n in cursor.shapes.items()
            if f == frequency} for f in FREQS}, market_structure_events=cursor.structure_events,
        higher_context="STRICTLY_EARLIER_COMPLETED_HIGHER_CLOSE_BELOW_ARCHIVED_EMA21_RESEARCH_PROXY_ONLY",
        holdings=cursor.trace, episodes=cursor.episodes, restart=parity,
        course026={**snapshots, "transcript_sha256": sha256(clip.read_bytes()).hexdigest(),
            "scope": "SS2401_15M_COURSE_SHORT_REDUCTION_THEN_FLAT_ABOVE_MA21", "reduction_quantity": None},
        code_sha256={str(Path(file).relative_to(ROOT)): sha256(Path(file).read_bytes()).hexdigest()
                     for file in (__file__, policy.__file__, bridge.__file__, structure.__file__)},
    ))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--resume":
        stream, checkpoint = _run(_archive(), restart_at=int(sys.argv[2]))
        print(json.dumps(dict(checkpoint=checkpoint, trace_sha256=payload_hash(stream.trace),
                              episodes_sha256=payload_hash(stream.episodes), structure_sha256=payload_hash(stream.structure_events))))
    elif len(sys.argv) == 1:
        blob = encoded(replay())
        OUT.mkdir(parents=True, exist_ok=True)
        if not REPORT.exists():
            publish(REPORT, blob)
        if REPORT.read_bytes() != blob:
            raise ValueError("HOLDING17_REPORT_DRIFT")
        print(REPORT)
    else:
        raise SystemExit("HOLDING17_ARGUMENTS")
