"""Single retrospective lesson 024 event. Its repeated SMA check was inspired by the same chart.

This diagnostic is in-sample. Clock labels are completed bar ends in Asia/Shanghai.
No order, return or independent blind score is generated.
"""
from datetime import datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json

from app.backtest_center.codec import digest
from scripts.research import subing_original_class19 as archive
from scripts.research.subing_course_signals import RankTape, Tape, check, environment

START = "2023-11-21 10:35"
TARGET = "2023-11-21 11:25"
REPORT_PIN = "0c172f41fe508048d50764b0e1bdec71247c070ecb800c5357653549081c5709"
AT = datetime.fromisoformat


def frames(series):
    """Class19 verifies all endpoint and source hashes, then steps its indicator kernel from listing."""
    for stamp, frame in archive._frames(series):
        raw = frame["ohlcv"]
        yield dict(raw, stamp=stamp, epoch=0, source=digest(raw), completed=True, quality="VERIFIED",
                   confirmed_at=(AT(raw["bar_end"]) + timedelta(microseconds=1)).isoformat(),
                   factor_ready=True, ema=str(frame["ema21"]), sma=str(frame["sma21"]),
                   dif=frame["dif"], dea=frame["dea"], intersection=frame["intersection"],
                   cross=frame["macd_cross"], phase="OWNED")


def scale(prefix):
    bar = prefix[-1]
    check(bar["stamp"] == START and bar["cross"] == "DEATH", "LESSON_CROSS")
    cross = dict(bar, physical_contract="JM2401", frequency="5m", direction="SHORT", height=bar["intersection"])
    result = RankTape(prefix, contract="JM2401", frequency="5m").evaluate(cross)
    check(result["last_reference"] < AT(bar["bar_end"]), "LESSON_RANK")
    return {k: result[k] for k in ("height", "count", "scale", "verdict", "last_reference")}


def recheck(row, *, seed, done):
    """Observe the initial cross, then allow repeated same-direction checks up to the first pass."""
    state, failed = "SHORT_OPPORTUNITY", None
    if done:
        state, failed = "DONE", "ALREADY_TRIGGERED"
    elif not row["macd_still_short"]:
        state, failed = "EXPIRED", "MACD_DIRECTION"
    elif seed:
        state, failed = "OBSERVE", "CROSS_ONLY"
    else:
        for valid, reason in (
            (row["broke"], "CLOSE_BELOW_4_LOW"),
            (row["tripled"], "VOLUME_3X"),
            (row["sma_down"], "SMA21_DOWN"),
            (row["close"] < row["sma21"], "CLOSE_BELOW_SMA21"),
            (row["upper_short_sma"], "UPPER_SMA21"),
            (row["opening"] == "P17_RANGE_EXIT_CONFIRMED", "P17"),
        ):
            if not valid:
                state = "RECHECK_FAILED" if row["raw_hit"] else "WAIT"
                failed = reason
                break
    return dict(state=state, first_failed=failed, signal_time=row["at"] if failed is None else None)


def trace(five, higher):
    """Keep the first-hit decision separate from later bars that also satisfy the raw predicate."""
    history, previous_upper, output = [], [], []
    upper = iter(higher)
    next_row = next(upper, None)
    first = None
    signal_time = None
    live = True
    rank = None
    for bar in five:
        history.append(bar)
        if bar["stamp"] < START:
            continue
        at = AT(bar["bar_end"])
        if not output:
            check(history[0]["cross"] == "NONE", "UNINDEXED_FIRST_CROSS")
            rank = scale(history)
        else:
            check(at - AT(history[-2]["bar_end"]) == timedelta(minutes=5), "LESSON_GAP")
        check(bar["trading_day"] == "2023-11-21", "LESSON_DAY")
        while next_row and AT(next_row["confirmed_at"]) < at:
            previous_upper.append(next_row)
            next_row = next(upper, None)
        tape = Tape(dict(product="jm", physical_contract="JM2401", frequencies={"15m": {"bars": previous_upper}}))
        _, prior = tape.pair("15m", at, earlier=True)
        opening = tape.opening(dict(bar, direction="SHORT", frequency="5m"))
        env = environment(history[-5:], "SHORT")
        live = live and D(str(bar["dif"])) < D(str(bar["dea"]))
        hit = live and env["impulse"] and bar["stamp"] > START
        if hit and not first:
            first = bar["stamp"]
        volume, old = D(bar["volume"]), D(history[-2]["volume"])
        prior_short = D(prior["close"]) < D(prior["ema"])
        ema_conditions = (live and rank["verdict"] == "NEAR" and env["aligned"] and prior_short
                          and opening.reason == "P17_RANGE_EXIT_CONFIRMED"
                          and (env["turns"] < 3 or env["impulse"]))
        output.append(dict(at=bar["stamp"], cross=bar["cross"], macd_still_short=live,
                           low4=D(env["range_low"]), close=D(bar["close"]), vol=volume, prev_vol=old,
                           ratio=volume/old if old else None, tripled=volume >= 3 * old > 0,
                           broke=D(bar["close"]) < D(env["range_low"]), raw_hit=hit, first=first == bar["stamp"],
                           sma21=D(bar["sma"]), prev_sma21=D(history[-2]["sma"]),
                           sma_down=D(bar["sma"]) < D(history[-2]["sma"]),
                           ema21=D(bar["ema"]), dif=bar["dif"], dea=bar["dea"],
                           local_ema=env["aligned"], turns=env["turns"], opening=opening.reason,
                           upper_short_ema=prior_short, upper_short_sma=D(prior["close"]) < D(prior["sma"]),
                           ema_conditions=ema_conditions,
                           prior_at=prior["stamp"], prior_close=D(prior["close"]),
                           prior_sma=D(prior["sma"]), prior_ema=D(prior["ema"])))
        row = output[-1]
        row.update(recheck(row, seed=len(output) == 1, done=signal_time is not None))
        if row["signal_time"]:
            signal_time = row["signal_time"]
    check(output, "LESSON_EMPTY")
    return dict(scale=rank, first=first, signal_time=signal_time, bars=output,
                raw_hits=[r["at"] for r in output if r["raw_hit"]])


def read():
    raw = gzip.decompress(archive.MARKET.read_bytes())
    report = archive.REPORT.read_bytes()
    check(sha256(raw).hexdigest() == archive.MARKET_SHA and sha256(report).hexdigest() == REPORT_PIN, "LESSON_PIN")
    case = json.loads(report)["cases"]["jm_short_breakout"]
    check(case["frame_seconds"] == 2382 and case["depicted_bar"]["end"] == TARGET
          and case["last_macd_death_before_break"]["end"] == START, "LESSON_ANCHORS")
    series = json.loads(raw)["series"][:3]
    for item, request in zip(series, archive.REQUESTS[:3], strict=True):
        p, contract, frequency, cutoff, day = request
        check((item["product"], item["contract"], item["frequency"], AT(item["cutoff"]), item["trading_day"])
              == (p, contract, frequency, archive.source._time(cutoff), day), "LESSON_SCOPE")
    return series


def review():
    five, higher, daily = read()
    # No subsequent bars are accessible to a decision. The last 15m endpoint is strictly before 11:25.
    result = trace(frames(five), frames(higher))
    day = list(frames(daily))[-1]
    check(result["bars"][-1]["at"] == TARGET and day["trading_day"] == "2023-11-20", "LESSON_CUTOFF")
    return dict(result, market_sha256=archive.MARKET_SHA, report_sha256=REPORT_PIN, target=TARGET,
                earlier=[t for t in result["raw_hits"] if t < TARGET], first_matches=result["first"] == TARGET,
                day={k: day[k] for k in ("stamp", "close", "sma", "ema", "dif", "dea")},
                signal_matches=result["signal_time"] == TARGET,
                qualification="复核条件受本图启发，仅作已见课例行为对照，非独立盲验。",
                exact_order_proven=False, independent_score=None)


if __name__ == "__main__":
    print(archive.encoded(review()).decode())
