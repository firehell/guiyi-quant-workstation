"""Replay the locked JM30m short setup over all authorized rank-1 trading days."""
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from itertools import groupby
from pathlib import Path
import re

from guiyi_quant import subing_original_short17 as rule
from guiyi_quant.indicators import ema
from scripts.research import subing_original_short17 as old
from scripts.research import subing_original_thirty21_inputs as capture


REPORT = capture.OUT / 'report-v2.json'
PUBLIC_05 = capture.ROOT / 'output/subing-original-short-09/public/review-05.html'
PUBLIC_05_SHA = 'bc43824d7f32c4a4578ea9c5c87304c18a9717455776aa82d22eb99661e55b1b'
DT = datetime.fromisoformat
DAY = date.fromisoformat


def exclusions():
    charts, answers_sha = old._source_anchors()
    raw = old.pinned(PUBLIC_05, PUBLIC_05_SHA).decode()
    pattern = r'\{"title": "焦煤  (JM\d{4})  ·  30 分钟", "end": "(\d{4}-\d{2}-\d{2} \d{2}:\d{2})"'
    unanswered = frozenset((contract, capture.source._time(end)) for contract, end in re.findall(pattern, raw))
    if len(unanswered) != 3:
        raise ValueError('THIRTY21_PUBLIC_05_IDENTITIES_CHANGED')
    return charts, unanswered, answers_sha


def _excluded(bar, charts, unanswered):
    if (bar.contract, bar.end) in unanswered:
        return 'PUBLIC_05_UNANSWERED'
    if bar.contract == 'JM2405' and bar.trading_day == old.COURSE_HOLDOUT:
        return 'JM2405_COURSE_TRADING_DAY'
    if any(bar.contract == contract and start <= bar.end <= end for contract, start, end in charts):
        return 'C3_FULL_SOURCE_CONTEXT'
    return None


def _calendar(snapshot):
    expected_calendar = tuple(capture.DAYS_FROM + timedelta(days=i)
                              for i in range((capture.END - capture.DAYS_FROM).days + 1))
    calendar = tuple((DAY(day), active) for day, active in snapshot['calendar'])
    if tuple(day for day, _ in calendar) != expected_calendar:
        raise ValueError('THIRTY21_SEALED_CALENDAR_GAP')
    opened = tuple(day for day, active in calendar if active)
    rank1 = tuple((DAY(day), contract) for day, contract in snapshot['rank1'])
    if tuple(day for day, _ in rank1) != tuple(day for day in opened if day >= capture.BEGIN):
        raise ValueError('THIRTY21_SEALED_RANK1_GAP')
    return rank1, dict(zip(opened[1:], opened[:-1], strict=True))


def _blocks(snapshot, rank1):
    latest = {contract: day for day, contract in rank1}
    blocks = {(block['contract'], block['frequency']): block for block in snapshot['blocks']}
    if (len(blocks) != len(snapshot['blocks']) or set(blocks) != {
            (contract, freq) for contract in latest for freq in capture.FREQUENCIES}
            or snapshot['protocol_sha256'] != capture.PROTOCOL_SHA):
        raise ValueError('THIRTY21_SEALED_MARKET_SCOPE')
    for (contract, _), block in blocks.items():
        rows = block['rows']
        if (DAY(block['through']) != latest[contract] or capture.digest(rows) != block['rows_sha256']
                or (block['status'] == 'COMPLETE' and
                    (len(rows) != block['expected_rows'] or not block['proof_sha256']
                     or capture.digest([row[:2] for row in rows]) != block['endpoints_sha256']))):
            raise ValueError('THIRTY21_SEALED_SOURCE_DRIFT')
    return blocks


def _frames(block, owned, segment, market_sha, cutoff):
    if block['status'] != 'COMPLETE':
        return ()
    rows = []
    confirmed = previous = None
    last_owned = max(owned)
    for end, day, _, high, _, close, volume in block['rows']:
        edge, trading_day = DT(end), DAY(day)
        if (cutoff is not None and edge > cutoff) or trading_day > last_owned:
            break
        if edge.utcoffset() is None or (confirmed and edge <= confirmed):
            raise ValueError('THIRTY21_PHYSICAL_CLOCK')
        rows.append(dict(bar_end=end, trading_day=day, high=high, close=close, volume=volume))
        confirmed = edge
    average_state = ema.initial_ema_state(21, seed_policy='sma_window', round_digits=6)
    bars = []
    for row, lines, _ in old.seed.seed14.events(rows, 'sma_window'):
        average_state, average = ema.step_ema(average_state, float(row['close']), bar_end=row['bar_end'])
        previous = old._bar(row, previous, block['contract'], segment, block['frequency'], market_sha,
                            D(str(average.value)) if average.value is not None else None, lines)
        bars.append((previous, previous.trading_day in owned))
    return tuple(bars)


def _segments(rank1):
    for contract, run in groupby(rank1, key=lambda item: item[1]):
        owned = frozenset(day for day, _ in run)
        yield f'{contract}:{min(owned)}', contract, owned


def cohorts(snapshot, market_sha, *, cutoff=None, only=None):
    """Yield physical factors in chronological rank-1 segments, with explicit warm-up ownership."""
    rank1, _ = _calendar(snapshot)
    blocks = _blocks(snapshot, rank1)
    for segment, contract, owned in _segments(rank1):
        if only is None or segment == only:
            fast, daily = (_frames(blocks[(contract, freq)], owned, segment, market_sha, cutoff)
                           for freq in capture.FREQUENCIES)
            yield segment, fast, daily


def decisions(fast, daily, previous_days, charts, unanswered):
    slow = tuple(bar for bar, _ in daily)
    upper_times = tuple(bar.end for bar in slow)
    previous = older = pivot = None
    for current, owned in fast:
        if pivot and (current.high >= pivot[1].high or pivot[1].trading_day != current.trading_day):
            pivot = None
        excluded = _excluded(current, charts, unanswered)
        if owned and previous is not None:
            if None not in (previous.dif, previous.dea, current.dif, current.dea):
                cross = rule.cross_point((previous.dif, previous.dea), current.dif, current.dea)
                if cross.cross == 'DEATH':
                    if excluded:
                        yield dict(exclusion=excluded, day=current.trading_day, segment=current.segment,
                                   identity=None if excluded == 'PUBLIC_05_UNANSWERED' else (current.contract, current.end))
                    else:
                        i = bisect_left(upper_times, current.end) - 1
                        upper, upper_previous = (slow[i], slow[i - 1]) if i >= 1 else (None, None)
                        expected = (upper.end, previous_days[current.trading_day]) if upper else None
                        verdict = rule.evaluate(current, previous, as_of=current.end, upper=upper,
                                                upper_previous=upper_previous, expected_upper=expected,
                                                prior_pivot=pivot)
                        yield dict(exclusion=None, day=current.trading_day, segment=current.segment,
                                   identity=(current.contract, current.end), verdict=asdict(verdict),
                                   market=dict(current=asdict(current), previous=asdict(previous),
                                               prior_trading_day=previous_days[current.trading_day],
                                               upper=asdict(upper) if upper else None,
                                               upper_previous=asdict(upper_previous) if upper_previous else None,
                                               pivot=[asdict(bar) for bar in pivot] if pivot else None))
        if (older is not None and older.trading_day == current.trading_day
                and previous.trading_day == current.trading_day and previous.high > max(older.high, current.high)):
            pivot = older, previous, current
        older, previous = previous, current


def _summary(events, completed, days):
    eligible = [event['verdict'] for event in events if not event['exclusion']]
    return dict(trading_days=days, completed_30m=completed, death_crosses=len(events),
                independent_death_crosses=len(eligible),
                strict=Counter(event['strict'] for event in eligible),
                research=Counter(event['research'] for event in eligible),
                reasons=Counter(event['reason'] for event in eligible),
                excluded=Counter(event['exclusion'] for event in events if event['exclusion']))


def _old_comparison(new, new_daily, new_events, previous_days, charts, unanswered):
    old_rows, old_daily = {}, {}
    old_events = []
    old_ranges = {}
    for segment, fast, daily in old._cohorts():
        if segment == 'JM2405:course':
            # This source uses different frequencies and does not participate.
            continue
        owned = [bar for bar, is_owned in fast if is_owned]
        old_ranges[segment] = dict(first=owned[0].end, last=owned[-1].end, rows=len(owned),
                                   warmup_30m=sum(not is_owned for _, is_owned in fast),
                                   warmup_1d=sum(not is_owned for _, is_owned in daily))
        old_rows.update({(bar.contract, bar.end): bar for bar in owned})
        old_daily.update({(bar.contract, bar.end): bar for bar, is_owned in daily if is_owned})
        old_events.extend(decisions(fast, daily, previous_days, charts, unanswered))
    intersect = old_rows.keys() & new.keys()
    daily_intersect = old_daily.keys() & new_daily.keys()

    def values(bar):
        return bar.close, bar.high, bar.volume, bar.average, bar.dif, bar.dea

    def verdicts(events):
        return {event['identity']: event['verdict'] for event in events
                if event['identity'] in intersect and not event['exclusion']}

    old_verdicts, new_verdicts = verdicts(old_events), verdicts(new_events)
    return dict(old_seed='sma_window', new_seed='sma_window',
                initial_prefix='OLD_SEGMENT_WARMUP_VS_NEW_FULL_MDS_PHYSICAL_PREFIX',
                old_windows=old_ranges, same_30m_identity=len(intersect),
                old_only=len(old_rows.keys() - new.keys()),
                same_base_close_high_volume=sum(values(old_rows[key])[:3] == values(new[key])[:3] for key in intersect),
                exact_same_ema21=sum(old_rows[key].average == new[key].average for key in intersect),
                exact_same_dif_dea=sum((old_rows[key].dif, old_rows[key].dea) == (new[key].dif, new[key].dea) for key in intersect),
                same_owned_daily_identity=len(daily_intersect),
                exact_same_owned_daily_factors=sum(values(old_daily[key]) == values(new_daily[key]) for key in daily_intersect),
                old_death_crosses=len(old_events), old_independent_death_crosses=len(old_verdicts),
                same_independent_verdicts=sum(new_verdicts.get(key) == verdict for key, verdict in old_verdicts.items()),
                only_new_independent_death_crosses=len(new_verdicts.keys() - old_verdicts.keys()))


def replay(snapshot=None, market_sha=None):
    if snapshot is None:
        snapshot, market_sha = capture.load()
    if market_sha != capture.MARKET_SHA or market_sha != capture.digest(snapshot):
        raise ValueError('THIRTY21_ARCHIVE_DIGEST')
    charts, unanswered, answer_sha = exclusions()
    rank1, previous_days = _calendar(snapshot)
    events, bars, daily_bars = [], {}, {}
    day_counts = Counter(str(day.year) for day, _ in rank1)
    windows = []
    for segment, fast, daily in cohorts(snapshot, market_sha):
        owned = [bar for bar, is_owned in fast if is_owned]
        bars.update({(bar.contract, bar.end): bar for bar in owned})
        daily_bars.update({(bar.contract, bar.end): bar for bar, is_owned in daily if is_owned})
        windows.append(dict(segment=segment, first_30m=owned[0].end if owned else None,
                            last_30m=owned[-1].end if owned else None,
                            warmup_30m=sum(not is_owned for _, is_owned in fast),
                            warmup_1d=sum(not is_owned for _, is_owned in daily)))
        events.extend(decisions(fast, daily, previous_days, charts, unanswered))
    selected = []
    seen = set()
    for event in events:
        if event['exclusion']:
            continue
        verdict = event['verdict']
        key = verdict['strict'], verdict['research'], verdict['reason']
        if verdict['research'] == 'OPEN_SHORT' or key not in seen:
            selected.append(event)
            seen.add(key)
    for event in selected:
        _, edge = event['identity']
        ((_, truncated_fast, truncated_daily),) = cohorts(snapshot, market_sha, cutoff=edge, only=event['segment'])
        folded = tuple(decisions(truncated_fast, truncated_daily, previous_days, charts, unanswered))
        if not folded or folded[-1] != event:
            raise ValueError('THIRTY21_NONCAUSAL_PREFIX')
    completed = Counter(str(bar.trading_day.year) for bar in bars.values())
    by_year = {year: _summary([event for event in events if event['day'].year == int(year)], completed[year], count)
               for year, count in sorted(day_counts.items())}
    gaps = [{key: block[key] for key in ('contract', 'frequency', 'through', 'issue', 'missing')}
            for block in snapshot['blocks'] if block['status'] != 'COMPLETE']
    public_events = [event for event in events if event['exclusion'] != 'PUBLIC_05_UNANSWERED']
    def first_quarter(day):
        return date(2024, 1, 1) <= day <= date(2024, 3, 31)

    q1 = _summary([event for event in events if first_quarter(event['day'])],
                  sum(first_quarter(bar.trading_day) for bar in bars.values()),
                  sum(first_quarter(day) for day, _ in rank1))
    return dict(protocol_sha256=capture.PROTOCOL_SHA, market_sha256=market_sha,
                model=rule.VERSION, model_sha256=old.digest(Path(rule.__file__)),
                replay_sha256=old.digest(Path(__file__)), capture_sha256=old.digest(Path(capture.__file__)),
                c3_answers_sha256=answer_sha, public_05_sha256=PUBLIC_05_SHA,
                basis='OFFLINE_RESEARCH_NO_ORDERS_NO_SCORE', orders=[], score=None,
                historical_known_at='COMPLETED_BAR_END_PROXY',
                old_overlap=_old_comparison(bars, daily_bars, events, previous_days, charts, unanswered),
                year_2024_q1=dict(identity='EXISTING_HISTORICAL_TEST_NOT_NEW_OOS', **q1),
                windows=windows, gaps=gaps, years=by_year,
                total=_summary(events, len(bars), len(rank1)),
                prefix_checks=[dict(identity=event['identity'], verdict=event['verdict']) for event in selected],
                death_events=public_events)


if __name__ == '__main__':
    capture.sealed_write(REPORT, capture.encode(replay()))
