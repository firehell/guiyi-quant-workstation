from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_terms99 as t

DAY = date(2026, 3, 23)
K = 'JM2605'
START = datetime(2026, 3, 20, 21, tzinfo=t.roll.SHANGHAI)
CLOSE = datetime(2026, 3, 23, 15, tzinfo=t.roll.SHANGHAI)
SECOND = timedelta(seconds=1)
WINDOWS = ({'start': START, 'end': CLOSE},)


def sample():
    fees = t.x.FeeSchedule(D('0.0001'), D(0), D(0), D(0), D(0), D(0), source_id='test')
    f = t.x.ExecutionFacts(K, DAY, D('.5'), D(60), D(1150), D('.13'), D('.13'), D(1300), D(1000), fees, 'test')
    term = t.x.DatedTerms(f, D(1200), 1, 2000, 'test')
    c = t.center.DatedCost(K, DAY, 1, 2000, D('.13'), D('.13'), fees, 'by_money',
                           D('.16'), D('.16'), 'a'*64, 'b'*64, 'c'*64, 'd'*64, True, False, (), (),
                           1, 1000, 2000, 'e'*64, 'EXACT_DAY_REVIEWED_MARKET_ORDER_RULE')
    return term, c


def proxy(term, cost):
    return t._bind(term, cost, True, WINDOWS, None, historical=True)


def test_phase_separation_and_role():
    term, c = sample()
    f, row = proxy(term, c)
    alt, changed = proxy(replace(term, settlement=D(1210)), c)
    assert f == alt and row['after'] != changed['after'] and row['settled_at'] is None
    assert row['cost']['market_maximum_order'] == 1000 and row['cost']['maximum_order'] == 2000
    for new, reason in ((replace(c, rank1=False), 'COST_LEG_IDENTITY'),
                        (replace(c, market_maximum_order=None), 'MARKET_ORDER_BOUNDS'),
                        (replace(c, short_margin_ratio=D('.16')), 'COST_ARCHIVE_CONFLICT')):
        with pytest.raises(ValueError, match=reason):
            proxy(term, new)
    with pytest.raises(ValueError, match='RECEIPT_BINDING'):
        t._bind(term, c, True, WINDOWS, None, historical=False)


def test_tick_and_physical_previous_settlement():
    term, _ = sample()
    t._prices(term, D(1150))
    t._prices(term, None)
    with pytest.raises(ValueError, match='PREVIOUS_PHYSICAL_SETTLEMENT'):
        t._prices(term, D('1150.5'))
    with pytest.raises(ValueError, match='DAILY_PRICE_OR_TICK'):
        t._prices(replace(term, settlement=D('1200.1')), None)


def receipt(tmp_path, term, c, **changes):
    def store(raw):
        pin = sha256(raw).hexdigest()
        (tmp_path/pin).write_bytes(raw)
        return pin
    _, row = proxy(term, c)
    r = t.Receipt(before=row['before'], after=row['after'], known_at=START-SECOND, settled_at=CLOSE+SECOND,
                  trading_available=START-SECOND, settlement_available=CLOSE, changes=(), evidence_sha256='')
    r = replace(r, **changes)
    fields = asdict(r)
    fields.pop('evidence_sha256')
    body = dict(day=str(DAY), contract=K, receipt=t._wire(fields),
                sources=dict(trading=store(b'test trading'), settlement=store(b'test settlement')))
    return replace(r, evidence_sha256=store(json.dumps(body).encode()))


def test_independently_bound_phase_evidence_and_clock_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(t, 'CLOCK_ROOT', tmp_path)
    monkeypatch.setattr(t.prior, '_now', lambda: CLOSE+2*SECOND)
    term, c = sample()
    r = receipt(tmp_path, term, c)
    def bind(received):
        return t._bind(term, c, True, WINDOWS, received, historical=False)
    _, row = bind(r)
    assert row['known_at'] < START and row['settled_at'] == CLOSE+SECOND
    with pytest.raises(ValueError, match='CLOCK_RECEIPT_CONFLICT'):
        bind(replace(r, known_at=START))
    for change, error in ((dict(known_at=START), 'TERMS_PHASE_CLOCK'),
                          (dict(trading_available=START), 'COST_NOT_YET_KNOWN'),
                          (dict(settlement_available=CLOSE-SECOND), 'SETTLEMENT_AVAILABILITY')):
        with pytest.raises(ValueError, match=error):
            bind(receipt(tmp_path, term, c, **change))
    (tmp_path/sha256(b'test trading').hexdigest()).write_bytes(b'drift')
    with pytest.raises(ValueError, match='CLOCK_SOURCE_DRIFT'):
        bind(r)


def test_change_field_phase_and_effective_time(tmp_path, monkeypatch):
    monkeypatch.setattr(t, 'CLOCK_ROOT', tmp_path)
    monkeypatch.setattr(t.prior, '_now', lambda: CLOSE+2*SECOND)
    term, c = sample()
    change = t.center.Change('long_margin_ratio', 'preceding_close_settlement', 'test', 'a'*64, 1)
    c = replace(c, settlement_changes=(change,))
    with pytest.raises(ValueError, match='CHANGE_COVERAGE'):
        t._bind(term, c, True, WINDOWS, receipt(tmp_path, term, c), historical=False)
    def bind(at):
        r = receipt(tmp_path, term, c, changes=(('settlement', change.field, at, CLOSE),))
        return t._bind(term, c, True, WINDOWS, r, historical=False)
    assert bind(CLOSE)[1]['settled_at'] == CLOSE+SECOND
    with pytest.raises(ValueError, match='CHANGE_NOT_YET_EFFECTIVE_OR_KNOWN'):
        bind(CLOSE+2*SECOND)
    with pytest.raises(ValueError, match='INTRADAY_CHANGE_UNSUPPORTED'):
        proxy(term, replace(c, trading_changes=(replace(change, phase='intraday'),)))


def test_margin_uses_remaining_short_lots_settlement_not_intraday_or_daily_close():
    term, c = sample()
    c = replace(c, settlement_short_margin_ratio=D('.17'))
    ex = SimpleNamespace(rank1_by_day={DAY: K}, sources=dict(witnesses=[proxy(term, c)[1]]),
                         physical_settlement={(K, DAY): term.settlement},
                         minutes=[SimpleNamespace(active_rank1=True, execution=SimpleNamespace(
                             facts=term.facts, bar=SimpleNamespace(trading_day=DAY)))])
    leg = dict(contract=K, side='SHORT', trading_day=DAY)
    report = dict(daily=[dict(day=DAY, settlement=D(1200), equity=D(100000), open_quantity=3)],
                  fills=[dict(**leg, action='OPEN', quantity=4), dict(**leg, action='REDUCE', quantity=1)])
    day, = t.audit_settlement(ex, report)
    assert day['opened'] == 4 and day['lots'] == 3 and day['settlement_margin'] == D(36720)
    report['daily'][0]['equity'] = D(36719)
    with pytest.raises(ValueError, match='SETTLEMENT_MARGIN_DEFICIT'):
        t.audit_settlement(ex, report)
    report['fills'][1]['contract'] = 'JM2609'
    with pytest.raises(ValueError, match='EXIT_LEG'):
        t.audit_settlement(ex, report)


def test_no_unreviewed_receipt_or_self_attested_hash(monkeypatch, tmp_path):
    monkeypatch.setattr(t, 'CLOCK_ROOT', tmp_path)
    term, c = sample()
    r = receipt(tmp_path, term, c)
    with pytest.raises(ValueError, match='CLOCK_SOURCE_MISSING'):
        t._bind(term, c, True, WINDOWS, replace(r, evidence_sha256='0'*64), historical=False)
    with pytest.raises(ValueError, match='RECEIPT_BINDING'):
        t._bind(replace(term, settlement=D(1190)), c, True, WINDOWS, r, historical=False)
    clock = datetime.combine(t.prior.FORWARD[-1], datetime.min.time(), t.roll.SHANGHAI)
    monkeypatch.setattr(t.prior, '_now', lambda: clock)
    with pytest.raises(ValueError, match='FORWARD_WINDOW'):
        t.capture(None, dict.fromkeys(t.prior.FORWARD, 'JM2701'))
