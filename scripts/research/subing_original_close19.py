"""Replay predeclared close-clock diagnostics on already opened JM training material only."""
from collections import Counter
from dataclasses import asdict
from datetime import timedelta
from hashlib import file_digest, sha256
from itertools import combinations
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_close19 as rule
from guiyi_quant.subing_original.account import MinuteBatch, OriginalAccount, SubmitExit, replay_account
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_holding17 as old
from scripts.research import subing_original_risk17 as long
from scripts.research.subing_original_batch6 import encoded, publish


ROOT = old.ROOT
REPORT = ROOT / "output/subing-original-evidence-19/close/report.json"
BASE = "cd00540e9a54b7959a1d5cdb46ba2d2cea2623bd0526bdfc56167dc13129d3d0"
ARCHIVE = Path("/Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2")
SOURCES = {
    "020": (108, 164, "d8ee08af1f84543133d1ecd0f1073b56b2a80aa374ccde3c99ff0e73683d225a"),
    "019": (2035, 2041, "d61cc92cc99ac2ed52f6ec36d771426afda2354c187c9b9ab44e1f07e14f117b"),
}


def sources():
    result = {}
    for name, (start, stop, identity) in SOURCES.items():
        data = json.loads(long.sizing._verified(ARCHIVE / "aligned" / f"{name}.json", identity))
        parts = [r for r in data["audio"] if start <= r["start"] < stop]
        if not parts or data["course"] != int(name):
            raise ValueError("CLOSE19_AUDIO")
        result[name] = dict(sha256=identity, seconds=[start, stop], ids=[r["id"] for r in parts],
                            type="MACHINE_LOCATOR_ONLY")
    page = "3705b8452a1a8036ac19c54b7d66fd08"
    sha = "fc287e9473407862cfc2cf1237017885f48f6433b3946b1469a9ad84dc1db3db"
    root = ARCHIVE / "refined/research/notion-refresh-20261108"
    manifest = json.loads((root / "notion-pages-manifest.json").read_bytes())
    line = long.sizing._verified(root / "pages" / f"{page}.md", sha).decode().splitlines()[65]
    if [p["sha256"] for p in manifest if p["id"] == page] != [sha] or "14 点 58 分" not in line:
        raise ValueError("CLOSE19_NOTE")
    result[page] = dict(sha256=sha, line=66, type="ARCHIVE_NOTE")
    # Found after the first diagnostic run. Preserve the original protocol and its denominator.
    index = REPORT.parents[1] / "course-index/025-300.json"
    pin = "9a851905614908c209eb16875d1d33accdf715b145a89042519cce772c23f058"
    clip = json.loads(long.sizing._verified(index, pin))
    video = ROOT.parent / "期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/025.专项训练3 遵守交易系统 坚定交易信心 .mp4"
    with video.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != clip["source"] or clip["video"] != video.name:
            raise ValueError("CLOSE19_LATER_EVIDENCE")
    result["first025"] = dict(sha256=clip["source"], index_sha256=pin, seconds=[[340, 353], [410, 419]],
                              type="POST_PROTOCOL_ASR_1450_START_EXIT_NOT_APPLIED")
    return result


def restore(account):
    commands = (journal._command(journal._record(cmd)) for cmd in account.tape)
    clone = replay_account(account.run_id, account.policy, commands)
    if journal.projection(clone) != journal.projection(account):
        raise ValueError("CLOSE19_RESTART")
    return clone


def experiment(account, intent, tail, close):
    """Replay one independent suffix, including gaps between confirmation and executable time."""
    if intent.contract != rule.CONTRACT or intent.contract in account.pending_exits:
        raise ValueError("CLOSE19_CONFLICT")
    snapshot = journal.projection(account)
    clone = restore(account)
    start = clone.last_at
    if (intent.confirmed_at != start + old.bridge.TICK or start.astimezone(rule.LOCAL).strftime("%H:%M")
            not in rule.CLOCKS[1:] or clone.positions[intent.contract].side != "SHORT"
            or clone.equity() >= clone.cash or intent.action != "CLEAR"):
        raise ValueError("CLOSE19_BRANCH")
    clone.apply(SubmitExit(intent))
    for index, row in enumerate(tail, 1):
        bar = row.execution.bar
        if (bar.bar_end != start + timedelta(minutes=index) or bar.physical_contract != intent.contract
                or bar.trading_day != close.astimezone(rule.LOCAL).date() or bar.session_close_at != close
                or bar.bar_end > close or row.received_at > close or not row.active_rank1):
            raise ValueError("CLOSE19_SUFFIX")
        clone.apply(MinuteBatch((row,)))
    fills = clone.fills[len(account.fills):]
    events = clone.order_events[len(account.order_events):]
    position = clone.positions.get(intent.contract)
    left = position.quantity if position else 0
    pending = clone.pending_exits.get(intent.contract)
    if (clone.last_at != close or journal.projection(account) != snapshot
            or any(f.fill_at <= intent.confirmed_at or f.bar_end <= intent.confirmed_at
                   or f.decision_id != intent.intent_id or f.contract != intent.contract for f in fills)
            or left + sum(f.quantity for f in fills) != intent.quantity
            or (pending.remaining if pending else 0) != left):
        raise ValueError("CLOSE19_SUFFIX_PARITY")
    return dict(intent=asdict(intent), prefix=payload_hash(snapshot), suffix_end=close,
                events=list(map(asdict, events)), fills=list(map(asdict, fills)), quantity_left=left,
                pending=asdict(pending) if pending else None, replay=payload_hash(journal.projection(restore(clone))))


def summary(rows, days):
    result = {}
    for scope in (*old.FREQS, "long"):
        group = [r for r in rows if r["scope"] == scope]
        index = {(r["day"], r["clock"]): r for r in group}
        if len(group) != len(index) or set(index) != {(d, t) for d in days for t in rule.CLOCKS}:
            raise ValueError("CLOSE19_DENOMINATOR")
        counts = {}
        for t in rule.CLOCKS:
            sample = [index[d, t] for d in days]
            counts[t] = dict(states=dict(Counter(r["status"] for r in sample)),
                             branches=sum(r["branch"] is not None for r in sample),
                             pending=sum(bool(r["branch"] and r["branch"]["pending"]) for r in sample),
                             uncertain_gross_loss=sum(r["unresolved"] and r["gross"] < 0 for r in sample),
                             fee_changes_loss=sum(r["status"] in ("EVEN", "GAIN") and r["after_open_fee"] is not None and
                                                  r["after_open_fee"] < 0 <= r["gross"] for r in sample))
        comparisons = {}
        for first, second in combinations(rule.CLOCKS, 2):
            pairs = Counter()
            for day in days:
                a, b = index[day, first], index[day, second]
                if a["position_id"] and a["position_id"] == b["position_id"]:
                    pairs[f'{a["status"]}->{b["status"]}'] += 1
            comparisons[f"{first}->{second}"] = dict(pairs)
        result[scope] = dict(counts=counts, same_position=comparisons)
    return result


def audit():
    evidence = sources()
    prior = json.loads(long.sizing._verified(old.REPORT, BASE))
    minutes, clocks, warmth, factors, hashes = old._archive()
    report, _, commands = long._loads()
    account = OriginalAccount(report["run_id"], long.sizing._policy(report))
    cursor = old.Stream(clocks, warmth, factors)
    rows = []
    pointer = 0
    for i, minute in enumerate(minutes):
        cursor.step(minute)
        bar = minute.execution.bar
        end = bar.bar_end
        if end.astimezone(rule.LOCAL).strftime("%H:%M") not in rule.CLOCKS:
            continue
        while pointer < len(commands) and long._at(commands[pointer]) <= end:
            account.apply(commands[pointer])
            pointer += 1
        if account.marks.get(rule.CONTRACT) != minute:
            raise ValueError("CLOSE19_DIARY_MARK")
        close = clocks[bar.trading_day]["15m"].minute_ends[-1]
        for scope in (*old.FREQS, "long"):
            engine = cursor.engines.get(scope)
            base = engine.account if engine else account
            unresolved = getattr(engine.position, "unresolved", None) is not None if engine else False
            row, intent = rule.assess(base, end=end, day_close=close, unresolved=unresolved,
                                     given_short=engine is not None)
            branch = None
            if intent:
                tail = minutes[i + 1:i + 1 + (close - end) // timedelta(minutes=1)]
                branch = experiment(base, intent, tail, close)
            rows.append(dict(**row, scope=scope, branch=branch))
    cursor.finish_day()
    for cmd in commands[pointer:]:
        account.apply(cmd)
    if (len(clocks) != 43 or journal.projection(account) != report["final"]
            or _wire(cursor.episodes) != prior["episodes"] or _wire(cursor.trace) != prior["holdings"]
            or _wire(hashes) != prior["market_sha256"]):
        raise ValueError("CLOSE19_BASELINE_CHANGED")
    return _wire(dict(mode="OPEN_TRAINING_GIVEN_SHORT_ONLY_LONG_READBACK", scored=False, active=False,
                      day_count=len(clocks), sources=evidence, short_sha256=BASE,
                      long_sha256=long.sizing.PINNED, market_sha256=hashes,
                      code_sha256={str(Path(f).relative_to(ROOT)): sha256(Path(f).read_bytes()).hexdigest()
                                   for f in (__file__, rule.__file__)},
                      summary=summary(rows, clocks), rows=rows))


if __name__ == "__main__":
    result = audit()
    raw = encoded(result)
    if REPORT.exists():
        if REPORT.read_bytes() != raw:
            raise ValueError("CLOSE19_REPORT_DRIFT")
    else:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        publish(REPORT, raw)
    print(sha256(raw).hexdigest(), len(result["rows"]), result["summary"])
