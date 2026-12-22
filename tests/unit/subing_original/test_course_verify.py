"""Readback-only checks. No engine, bundle, or live account is required."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as Obj

import pytest

from app.backtest_center.codec import digest, encode
from scripts.research import subing_course_signals as signals, subing_course_verify as verify
from scripts.research.subing_course_audit import audit
from tests.unit.subing_original.test_account import START, minute
from tests.unit.subing_original.test_course_audit import fixture
from tests.unit.subing_original.test_course_signals import bar


def test_labels_must_be_known_before_first_session_and_segments_match():
    rank = [dict(contract='JM2605', trading_day=str(t.date()), first_session_open=t.isoformat())
            for t in (START + timedelta(days=i) for i in range(6))]
    cfg = Obj(product='jm', contract='JM2605', start=rank[0]['trading_day'], end=rank[-1]['trading_day'])
    segments = [dict(contract=cfg.contract, start=cfg.start, end=cfg.end)]
    labels = {r['trading_day']: dict(known_at=rank[i-1]['first_session_open'] if i else None,
                                    active=None if i < 5 else True, hits=None if i < 5 else 2)
              for i, r in enumerate(rank)}
    args = ('jm', [(cfg, None, None)], segments, rank, labels)
    assert len(verify.calendar(*args)[0]) == 6
    for bad in (None, rank[-1]['first_session_open']):
        labels[cfg.end]['known_at'] = bad
        with pytest.raises(ValueError, match='ATTENTION_CLOCK'):
            verify.calendar(*args)
    segments[0]['end'] = cfg.start
    with pytest.raises(ValueError, match='SEGMENT_ORDER'):
        verify.calendar(*args[:-1], None)


def tape():
    day, key = START.date(), 'JM2605'
    cfg = Obj(contract=key, start=day, end=day)
    packet = Obj(sessions=[Obj(day=day, start=START, end=START + timedelta(minutes=10))], minutes={})
    minutes = {}
    for i in range(1, 3):
        m = replace(minute(i), facts_known_at=START - timedelta(microseconds=1))
        b = m.execution.bar
        packet.minutes[b.bar_end] = Obj(end=b.bar_end, session=packet.sessions[0], open=b.open,
                                        high=b.high, low=b.low, close=b.close)
        minutes[key, b.bar_end] = m
    return 'jm', [(cfg, packet, None)], {day: key}, {str(day): START}, minutes


@pytest.mark.parametrize('case', ['missing', 'reverse', 'late', 'receipt', 'rank', 'contract', 'facts'])
def test_risk_minutes_bind_real_contract_and_clock(case):
    args = tape()
    minutes = args[-1]
    k = next(iter(minutes))
    m = minutes[k]
    if case == 'missing':
        del minutes[k]
    elif case == 'reverse':
        args = (*args[:-1], dict(reversed(list(minutes.items()))))
    elif case == 'late':
        minutes[k] = replace(m, facts_known_at=START + timedelta(seconds=1))
    elif case == 'receipt':
        minutes[k] = replace(m, received_at=m.received_at + timedelta(seconds=1))
    elif case == 'rank':
        minutes[k] = replace(m, active_rank1=False)
    elif case == 'contract':
        minutes[k] = minute(1, contract='JM2609')
    else:
        minutes[k] = replace(m, minimum_order=2)
    with pytest.raises(ValueError, match='SUBING_COURSE_'):
        verify.minute_proof(*args)


def test_daily_terms_and_minute_source_affect_binding():
    args = tape()
    original = verify.minute_proof(*args)
    assert original['count'] == original['active'] == 2
    for k, m in args[-1].items():
        execution = replace(m.execution, facts=replace(m.execution.facts, source_id='different'))
        args[-1][k] = replace(m, execution=execution)
    second = verify.minute_proof(*args)
    assert original != second
    k, m = next(iter(args[-1].items()))
    execution = replace(m.execution, bar=replace(m.execution.bar, source_identity='changed'))
    args[-1][k] = replace(m, execution=execution)
    assert second != verify.minute_proof(*args)


def test_outgoing_and_current_minutes_may_interleave_but_each_clock_must_advance():
    args = tape()
    old = 'JM2601'
    first, packet, _ = args[1][0]
    args[1].insert(0, (Obj(contract=old, start=first.start, end=first.end), packet, None))
    interleaved = {}
    for i, ((key, at), row) in enumerate(args[-1].items(), 1):
        interleaved[key, at] = row
        interleaved[old, at] = replace(minute(i, contract=old, active=False), facts_known_at=START)
    original = verify.minute_proof(*args[:-1], interleaved)
    assert (original['count'], original['active'], original['physical_days']) == (4, 2, 2)
    items = list(interleaved.items())
    grouped = dict(items[::2] + items[1::2])
    assert verify.minute_proof(*args[:-1], grouped)['sha256'] != original['sha256']
    with pytest.raises(ValueError, match='RISK_MINUTE'):
        verify.minute_proof(*args[:-1], dict([items[0], items[3], items[2], items[1]]))


def test_only_current_verified_version_authorizes_report(tmp_path):
    folder = tmp_path.resolve()
    for verifier, code in [('old', 'current'), ('current', 'old'), ('current', 'current')]:
        data = dict(verifier_sha256=verifier, audit_code_sha256=code, input_sha256='v1')
        path = folder / ('verified-' + digest(data) + '.json')
        path.write_text(encode(data))
    assert list(verify.current_proofs(folder, 'current', 'current')) == [path]
    assert not list(verify.current_proofs(folder, 'current', 'current', 'v2'))
    path.write_text('{}')
    with pytest.raises(ValueError, match='VERIFICATION_DRIFT'):
        list(verify.current_proofs(folder, 'current', 'current'))


def test_real_signal_decisions_rebuilt_from_truncated_cross_and_factor_tapes():
    key = 'JM2505'
    rows = [bar(i, phase='WARMUP' if i < 21 else 'OWNED', dif='11' if i % 2 else '9', dea='10')
            for i in range(22)]
    cross = dict(rows[-1], direction='LONG', frequency='15m', physical_contract=key, height='10')
    later = bar(96, trading_day='2025-01-03', dif='9', dea='10')
    crosses = [cross, dict(later, direction='SHORT', frequency='15m', physical_contract=key, height='10')]
    higher = [bar(i, ema=str(61+i), close='99') for i in (14, 18)]
    item = dict(product='jm', physical_contract=key, crossings={'15m': crosses, '30m': [], '60m': []},
                frequencies={f: dict(bars=rows + [later] if f == '15m' else higher)
                             for f in ('15m', '30m', '60m', '1d')})
    rank = [dict(contract=key, trading_day=d, first_session_open=d+'T01:00:00+00:00')
            for d in ('2025-01-02', '2025-01-03')]
    physical = {key: Obj(contract=key, item=item)}
    events = signals.observations(physical, rank, None)
    assert len(events) == 2
    proof, = verify.prefix_proofs({key: rank}, physical, None, events)
    assert proof['observations_sha256'] == digest(events[:1])
    events[0]['reason'] = 'DRIFT'
    with pytest.raises(ValueError, match='PREFIX_DRIFT'):
        verify.prefix_proofs({key: rank}, physical, None, events)


def archived(folder):
    result, specs, rank = fixture(1)
    frozen = dict(physical_contracts=[c.contract for c, _, _ in specs])
    report = result['report']
    selected = [{k: v for k, v in a.items() if k != 'status'} for a in report['applications']]
    policy = dict(decision_policy='subing_course_v1_course',
                  money_policy=dict(initial='1000000', commission='dated', slippage_ticks=1),
                  availability_policy='completed_strict_before_plus_2s_native_next_bar_open')
    snap = dict(frozen, variant='course', ticks=1, slippage_ticks=1, selected=digest(selected), **policy)
    start = rank[0]['first_session_open']
    report.update(**policy, filters=[], evaluation_initial_position='FLAT',
                  evaluation_start_at=start, first_evaluation_session_open=start,
                  input_minute_count=sum(len(p.minutes) for _, p, _ in specs),
                  dated_cost_profiles={c.contract: t.snapshot() for c, _, t in specs})
    result['summary'].update(**frozen, cost_basis=policy['money_policy'])
    uid = digest(snap)
    keys = dict(run_id=uid, result_sha256=digest(result))
    record = dict(**keys, snapshot=snap, result=result)
    receipt = dict(**keys, **audit(result, specs, rank, 1))
    path, audit_path = folder / (uid + '.json'), folder / (uid + '.audit')
    path.write_text(encode(record))
    audit_path.write_text(encode(receipt))
    args = (folder, frozen, [], selected, 'course', 1, specs, rank)
    assert verify.read_run(*args) == dict(**keys, audit_sha256=digest(receipt))
    return args, record, path, audit_path


@pytest.mark.parametrize('issue', ['snapshot', 'result', 'policy', 'audit', 'missing'])
def test_verify_never_repairs_or_reruns_a_missing_or_drifted_run(tmp_path, issue):
    args, record, path, audit_path = archived(tmp_path.resolve())
    if issue == 'snapshot':
        record['snapshot']['variant'] = 'attention'
    elif issue == 'result':
        record['result']['report']['management'] = []
    elif issue == 'policy':
        record['result']['report']['availability_policy'] = 'wrong'
        record['result_sha256'] = digest(record['result'])
    elif issue == 'audit':
        audit_path.write_text('{}')
    elif issue == 'missing':
        audit_path.unlink()
    path.write_text(encode(record))
    before = {p: p.read_bytes() for p in path.parent.iterdir()}
    with pytest.raises(ValueError, match='SUBING_COURSE_'):
        verify.read_run(*args)
    assert before == {p: p.read_bytes() for p in path.parent.iterdir()}
