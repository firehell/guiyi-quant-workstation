"""Trace the observed bar differences to original and historical minutes without changing either."""

from collections import Counter
from contextlib import closing
import csv
from datetime import date, datetime, timedelta

from app.compute_runtime.owned_live import verify_minute_provenance
from app.market_data.aggregation import aggregate_bucket, bucket_window_for_bar
from app.market_data.domain import ActualDominantTradingDayQuery, BarFrequency
from app.market_data.observation_stream import completed_observation_id
from app.subing_model.pipeline import bar
from guiyi_quant.htdy_paper import product
from scripts.research.htdy_forward_feed import Feed
from scripts.research.s8_reconcile import DEST, check, local_market, publish

FIELDS = ("open", "high", "low", "close", "volume", "turnover", "open_interest")


def difference(x, y):
    return ",".join(k for k in FIELDS if getattr(x, k) != getattr(y, k))


def main():
    with (DEST / "original_deltas.csv").open(encoding="utf-8-sig") as f:
        keys = sorted(
            {
                (
                    date.fromisoformat(r["day"]),
                    r["contract"],
                    r["period"],
                    datetime.fromisoformat(r["endpoint"]),
                )
                for r in csv.DictReader(f)
            }
        )
    sources = {}
    rows = []
    minutes = {}
    with closing(Feed()) as feed, local_market() as market:
        for day, c, freq, end in keys:
            p = product(c)
            (session,) = [
                w
                for w in market.session_windows(symbol=p, trading_day=day)
                if w.start < end <= w.end
            ]
            window = bucket_window_for_bar(session, freq, end)
            check(end == window.end, "BUCKET_END")
            for period in ("1m", freq):
                if (day, c, period) not in sources:
                    series = market.query_actual_dominant_trading_days(
                        ActualDominantTradingDayQuery(p, BarFrequency(period), day, day)
                    )
                    check(
                        {s.contract for s in series.resolved_contract_segments} == {c},
                        "OWNER",
                    )
                    sources[day, c, period] = {b.bar_end: b for b in series.bars}

            def original(period, t):
                event = feed.stream.read_original(
                    day, completed_observation_id(day, c, period, t)
                )
                check(
                    verify_minute_provenance(event, p, c, period, day) == t, "ORIGINAL"
                )
                return bar(event.data)

            a, b, missing = [], [], []
            count = 0
            at = window.start
            t1 = sources[day, c, "1m"]
            while at < end:
                at += timedelta(minutes=1)
                stored = t1[at]
                b.append(stored)
                try:
                    live = original("1m", at)
                except ValueError as e:
                    if str(e) != "OBSERVATION_ORIGINAL_UNPROVEN":
                        raise
                    missing.append(at.isoformat())
                    continue
                a.append(live)
                delta = difference(live, stored)
                if delta:
                    count += 1
                    for field in delta.split(","):
                        minutes[day, c, at, field] = dict(
                            trading_day=day,
                            contract=c,
                            endpoint=at,
                            field=field,
                            original=getattr(live, field),
                            historical=getattr(stored, field),
                        )
            actual = original(freq, end)
            archived = sources[day, c, freq][end]
            rows.append(
                dict(
                    day=day,
                    contract=c,
                    period=freq,
                    endpoint=end,
                    minutes=len(b),
                    unavailable=len(missing),
                    missing_times=" ".join(missing),
                    different=count,
                    original_mismatch="UNPROVEN"
                    if missing
                    else difference(aggregate_bucket(tuple(a), bucket_end=end), actual),
                    historical_mismatch=difference(
                        aggregate_bucket(tuple(b), bucket_end=end), archived
                    ),
                    between=difference(actual, archived),
                )
            )
    publish("buckets.csv", rows)
    if minutes:
        publish("minute_deltas.csv", list(minutes.values()))
    print(
        len(rows),
        len({k[:3] for k in minutes}),
        Counter(r["original_mismatch"] for r in rows),
        Counter(r["historical_mismatch"] for r in rows),
    )


if __name__ == "__main__":
    main()
