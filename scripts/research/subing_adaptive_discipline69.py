"""Independently account for the confirmed opening discipline and its remaining gaps."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_context67 as context
from scripts.research import subing_adaptive_discipline49 as discipline
from scripts.research import subing_adaptive_holding53 as archive
from scripts.research import subing_adaptive_stall68 as stall

ROOT, AT, D = context.ROOT, context.AT, context.D
OUTPUT = ROOT / 'output/subing-adaptive-69/discipline'
PLAN = '4300c1bd5bba3ee855b724599822d49b86d6afeb3df7d95f687e70fd2f7abead'
CONTEXT = '0c615e58bcdc5db8f0c3d09a89ccb2e5ff2a65dabd06669ccc5ed6a303cdafc5'
COURSE = Path('/Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2')
SOURCES = {
    'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba': ('P10',),
    '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40': ('P13',),
    '3f53064864941dcd7dc88d809b499c65aa7eae281413d36ff09e58a19513f4ad': ('P15','P16'),
    '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612': ('P17','P18'),
}
TRANSCRIPTS = {
    'courses/008.md': ('7b7950953dd8f6bf6ea8f99eb06291fcc9c996172ca9dccc646ad7310b71ee27','15到20分钟'),
    'courses/014.md': ('8d58209372546f6923bbe3723dc01f10cff0da6a06934c1b1e4ce35eecf7e084','以三根儿开线为例'),
    'refined/rules/c008_r05.md': ('45fe0a1a106b31b514cd8b2d5bf79a49e226f63b600b681ec85702580e512aae','1%以上'),
}
RANGE_EXIT = context.RANGE_EXIT


def require(ok, reason):
    if not ok:
        raise ValueError('DISCIPLINE69_' + reason)


def source_answers():
    raw = (ROOT / 'docs/research/subing-adaptive-discipline69.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')
    results = {}
    for digest, ids in SOURCES.items():
        raw = (ROOT / 'output/subing-original-owner-review' / (digest + '.txt')).read_bytes()
        require(sha256(raw).hexdigest() == digest, 'OWNER_SOURCE')
        for key in ids:
            prefix = f'[{key}] '
            line, = [x for x in raw.decode().splitlines() if x.startswith(prefix)]
            results[key] = dict(source=digest, text=line.removeprefix(prefix))
    for path,(digest, phrase) in TRANSCRIPTS.items():
        raw = (COURSE / path).read_bytes()
        require(sha256(raw).hexdigest() == digest and phrase in raw.decode(), 'COURSE_SOURCE')
    return results


def compare_inside(day, n):
    """Compare the two existing explanations only on the same complete prefixes."""
    if day.opening.lower == day.opening.upper:
        return 'ZERO_WIDTH_UNPROVEN'
    if n < 2:
        return 'TWO_FULL_LINES_UNPROVEN'
    closes, values = day.closes[:n], day.vwap[:n]
    prev, cur = closes[-2:]
    older, latest = values[-2:]
    if older.width != discipline.p18.MINUTES_15 or latest.width != discipline.p18.MINUTES_15:
        return 'TWO_FULL_LINES_UNPROVEN'
    if older.value is None or latest.value is None:
        return 'VWAP_UNPROVEN'
    result, reason = discipline._review(day.opening, closes, values, side='LONG', at=cur.ended_at,
                                         known=cur.known_at)
    require(reason == 'P18_UNPROVEN', 'COMPARISON_SCOPE')
    price_rises = cur.close > prev.close
    strong = result.reason == 'VWAP_STRENGTH_RECHECK'
    require(not strong or price_rises, 'HYPOTHESIS_ORDER')
    return 'BOTH_RECHECK' if strong else 'PRICE_ONLY_RECHECK' if price_rises else 'BOTH_WAIT'


def minute_checks(day, minute_rows, amounts, first_session, *, owner):
    """Use price and VWAP prefixes independently; later invalid amounts never erase earlier facts."""
    anchor = day.opening
    end = anchor.known_at - discipline.TICK
    vwap, previous = discipline.legacy.turnover.Turnover(), None
    recap, opening_events, anchor_value = Counter(), [], None
    first_wick, first_close = None, None
    for row, raw_amount in zip(minute_rows, amounts, strict=True):
        bar = row.execution.bar
        at = bar.bar_end
        require(row.received_at <= at and row.facts_known_at <= at
                and owner == bar.physical_contract == anchor.contract
                and bar.trading_day == anchor.trading_day, 'MINUTE_SCOPE')
        if at > end:
            if first_wick is None and (bar.low < anchor.lower or bar.high > anchor.upper):
                first_wick = at
            if first_close is None and not anchor.lower <= bar.close <= anchor.upper:
                first_close = at
        if at > min(first_session.end,first_session.start+20*discipline.MINUTE):
            continue
        vwap, _ = vwap.observe(low=bar.low,high=bar.high,amount=D(raw_amount) if raw_amount is not None else None,
                               volume=bar.volume,multiplier=row.execution.facts.multiplier)
        mark = 'FIRST_15' if at <= end else 'MINUTES_16_TO_20'
        current = vwap.verified_average
        if at == end:
            anchor_value = (current, payload_hash((bar.source_identity,asdict(vwap))))
        recap[mark, 'completed'] += 1
        if current is not None:
            recap[mark,'vwap_verified'] += 1
            if bar.close >= D('1.01') * current:
                recap[mark,'at_least_1pc_above'] += 1
                slope = 'UNPROVEN' if previous is None else 'UP' if current > previous else 'FLAT_OR_DOWN'
                recap[mark,slope] += 1
                opening_events.append(dict(at=at, known_at=at+discipline.TICK, close=bar.close,
                                           vwap=current, slope=slope, source=bar.source_identity, segment=mark))
        previous = current
    require(anchor_value is not None, 'ANCHOR_VWAP_CLOCK')
    return first_wick, first_close, recap, opening_events, anchor_value


def report(prepared):
    answers = source_answers()
    ex, physical, seam = prepared
    expected = context.physical61._coverage(prepared)
    context_report = archive.read(context.OUTPUT,CONTEXT)
    stages = stall.blocked()
    frozen = {AT(row['at']):row for row in context_report['targets']}
    rank1 = ex.rank1_by_day
    calendar = {(item.contract,item.sessions[0].trading_day):item.sessions for item in ex.calendar}
    packets = {discipline.entry.DAY(item['day']):item for item in ex.turnover_packets}
    minutes = defaultdict(list)
    for row in ex.minutes:
        if row.active_rank1:
            bar = row.execution.bar
            minutes[bar.trading_day].append(row)
    require(set(packets)==set(minutes)==set(rank1) and len(packets)==len(ex.turnover_packets), 'DAYS')
    c01 = context_report['charts']['C01']
    c01_at = AT(c01['at'])
    c01_day = c01_at.astimezone(ZoneInfo('Asia/Shanghai')).date()
    days, cross_rows, minute_counts, c01_vwap = {}, {}, Counter(), None
    for name, market in physical.items():
        context.physical61._rows(market,name,expected)
        tape = discipline.entry.Tape(market.item)
        model = stall.use.history.rank.RankTape(tape.rows['15m'],contract=name,frequency='15m')
        by_day, inside, anchor_vwap = {}, {}, {}
        for day, owner in rank1.items():
            if owner != name:
                continue
            schedule = calendar[name,day]
            packet = packets[day]
            verified = discipline._day(name,day,schedule,minutes[day],tape.days[str(day)],packet)
            by_day[day] = verified
            if day == c01_day:
                point, = (v for v in verified.vwap if v.ended_at == c01_at)
                c01_vwap = dict(at=point.ended_at, known_at=point.known_at, value=point.value, source=point.source)
            first = next((row for row in verified.closes if not
                          verified.opening.lower <= row.close <= verified.opening.upper),None)
            wick, m_close, counts, pressure, anchor_vwap[day] = minute_checks(
                verified,minutes[day],packet['amounts'],schedule[0],owner=name)
            minute_counts.update(counts)
            inside[day] = {v.ended_at:compare_inside(verified,i) for i,v in enumerate(verified.closes,1)
                           if first is None or v.ended_at < first.ended_at}
            require(first is None or wick is not None and m_close is not None and wick <= m_close <= first.ended_at,
                    'CLOSE_BEFORE_WICK')
            days[day] = dict(contract=name,minutes=len(minutes[day]), sessions=len(schedule),
                             range=asdict(verified.opening), opening_turnover_sha256=packet['physical'],
                             wick=wick,minute_close_exit=m_close,first_15m_exit=asdict(first) if first else None,
                             gaps=verified.gaps, pressure=pressure, comparisons=dict(Counter(inside[day].values())),
                             opening_vwap=anchor_vwap[day][0],
                             vwap_15m_verified=sum(point.value is not None for point in verified.vwap),
                             vwap_15m_total=len(verified.vwap))
        for cross in market.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            day = discipline.entry.DAY(cross['trading_day'])
            case = frozen[at]
            ref = stall.use.history.w.f.apply_rules(tape.judge(cross),cross,scale=model.evaluate(cross))
            decision = discipline._decision(by_day[day],cross,ref)
            require((name, ref['side'], ref['action'], decision['p17_reason'],ref['source']) ==
                    (case['contract'],case['side'],case['original'],case['p17'],case['source']) and at not in cross_rows,
                    'REFERENCE')
            ends = tuple(row.ended_at for row in by_day[day].closes)
            index = bisect_right(ends,at)
            point = by_day[day].vwap[index-1] if index else None
            if point:
                require(point.ended_at==at and point.known_at==decision['known_at'], 'VWAP_CLOCK')
            if not index:
                require(by_day[day].opening.known_at==decision['known_at'], 'ANCHOR_SIGNAL_CLOCK')
            value, source = (point.value,point.source) if point else anchor_vwap[day]
            compare = inside[day].get(at) if cross['direction']=='LONG' else None
            price_candidate = decision['before_range'] if compare in ('BOTH_RECHECK','PRICE_ONLY_RECHECK') else ref['action']
            cross_rows[at] = dict(decision, early=at<seam, source_bar=ref['source'], close=D(cross['close']),
                                  vwap=value, vwap_source=source,
                                  inside_comparison=compare,price_candidate=price_candidate,result68_wait=(at in stages))

    expected_gaps = {(c,d,at) for c,d,at in ex.turnover_gaps if rank1.get(d)==c}
    require(expected_gaps=={(row['contract'],day,at) for day,row in days.items() for at in row['gaps']}
            and cross_rows.keys()==frozen.keys() and days.keys()==rank1.keys(), 'FROZEN_COVERAGE')
    cases = []
    for item in context_report['cases']:
        label = item['label']
        at = AT(item['target']['at'])
        row = cross_rows[at]
        cases.append(dict(label=label, decision=row, opening_range=days[row['trading_day']]['range']))
    figures = []
    for item in context_report['p18']:
        row = cross_rows[AT(item['at'])]
        require(row['p17_reason']==item['p17_reason'] and row['reason']==item['rule49']['reason']
                and row['completed_inside']==item['rule49']['completed_inside'], 'P18_FIGURE_PARITY')
        figures.append(dict(answer=item['answer'], decision=row, figure_sha256=item['figure_sha256']))
    c01_range = days[c01_day]
    require(c01['contract']==c01_range['contract'], 'C01_PHYSICAL')
    c01_first = c01_range['first_15m_exit']
    c01_exit_known = c01_first is not None and c01_first['known_at']<=AT(c01['completed_at'])
    return _wire(dict(protocol=PLAN,snapshot=ex.sources,answers=answers,course={k:v[0] for k,v in TRANSCRIPTS.items()},
                      minute_counts=[dict(segment=k[0],metric=k[1],count=n) for k,n in sorted(minute_counts.items())],
                      days=[dict(day=day,**value) for day,value in sorted(days.items())],
                      crossings=[cross_rows[at] for at in sorted(cross_rows)], cases=cases,p18=figures,
                      c01=dict(chart=c01,opening_range=c01_range['range'],
                               confirmed_exit=c01_first if c01_exit_known else None, vwap=c01_vwap,
                               has_cross=c01_at in cross_rows)))


if __name__ == '__main__':
    result = report(stall.use.history.prepare(market_only=True))
    print(discipline.entry.store(OUTPUT,result))
