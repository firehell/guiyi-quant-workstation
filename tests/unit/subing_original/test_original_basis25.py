from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_risk24 as p6
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, ResearchPolicy, SubmitOpenings
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_basis25 as audit


@pytest.fixture(scope='module')
def visible():
    source = audit.inputs.load(expected_sha256=audit.inputs.MARKET_SHA)
    calendar = tuple(p6.InstrumentDay(day['contract'], tuple(
        SessionProof(date.fromisoformat(day['day']), datetime.fromisoformat(s['start']),
                     datetime.fromisoformat(s['end']), datetime.fromisoformat(s['start']), day['source_sha256'])
        for s in day['sessions'])) for days in source['days'].values() for day in days)
    at = datetime.fromisoformat('2026-02-03T21:15:00+08:00')
    series = audit.clock.Series('15m')
    for row in source['rows']['jm']['15m']:
        if datetime.fromisoformat(row['bar_end']) > at:
            break
        series.step(audit.clock._raw(row))
    basis = p6.Basis('JM2605', 'LONG', '15m', at, D(str(series.bars[-1]['ema'])), series.source)
    return source, calendar, basis


def _start(visible):
    market, calendar, basis = visible
    book = audit.Account('tests-only', ResearchPolicy(tuple(market['days'])), calendar=calendar, market=market)
    for record in market['minutes']:
        batch = audit.ledger._command(record)
        book.apply(MinuteBatch(tuple(reversed(batch.rows))))
        if book.last_at == basis.bar_end:
            break
    return book


def test_protection_depends_on_the_full_completed_physical_prefix(visible):
    market, calendar, basis = visible
    book = _start(visible)
    assert book.minute_count == 15
    with pytest.raises(ValueError, match='EMA_OR_SOURCE'):
        book.apply(replace(basis, ema=basis.ema + D('0.5')))
    with pytest.raises(ValueError, match='EMA_OR_SOURCE'):
        book.apply(replace(basis, source_identity='0'*64))
    with pytest.raises(ValueError, match='INCOMPLETE_PERIOD|WAIT_CURRENT_AVERAGE'):
        book.apply(replace(basis, frequency='60m'))
    assert not book.bases and not book.pending_opens
    book.apply(basis)
    request = OpenRequest('test-request', 'jm', 'JM2605', 'LONG', 4, basis.bar_end, basis.ema-15,
                          'test-only', protective_stop=True)
    book.apply(SubmitOpenings(basis.bar_end, (request,)))
    records = [audit.ledger.record(c) for c in book.tape]
    restored = audit.restore(book.run_id, book.policy, records, calendar=calendar, market=market)
    assert audit.ledger.projection(restored) == audit.ledger.projection(book)
    assert not book.fills
    records[-2]['value']['ema'] = str(basis.ema - 1)
    records[-1]['value']['requests'][0]['risk_stop'] = str(basis.ema - 16)
    with pytest.raises(ValueError, match='EMA_OR_SOURCE'):
        audit.restore(book.run_id, book.policy, records, calendar=calendar, market=market)


def test_mutated_warmup_rejected_and_suffix_not_needed(visible):
    market, _, basis = visible
    rows = market['rows']['jm']['15m']
    past = [r for r in rows if datetime.fromisoformat(r['bar_end']) <= basis.bar_end]
    scoped = dict(rows={'jm': {'15m': past}})
    assert audit.authenticated_average(scoped, 'jm', basis) == audit.clock._raw(past[-1])
    past[0] = dict(past[0], volume='1')
    with pytest.raises(ValueError, match='PREFIX_DRIFT'):
        audit.authenticated_average(scoped, 'jm', basis)


def test_no_skipping_or_substituting_a_portfolio_minute(visible):
    market, _, basis = visible
    book = _start(visible)
    nxt, later = (audit.ledger._command(x) for x in market['minutes'][15:17])
    for batch in (MinuteBatch(nxt.rows[1:]), later, MinuteBatch(tuple(
            replace(row, minimum_order=2) if row.execution.bar.product == 'jm' else row for row in nxt.rows))):
        with pytest.raises(ValueError, match='EXECUTION_MINUTE'):
            book.apply(batch)
        assert book.last_at == basis.bar_end and book.minute_count == 15
    book.apply(nxt)
    assert book.minute_count == 16


def test_forged_session_source_rejected(visible):
    market, calendar, _ = visible
    first = calendar[0]
    altered = replace(first, sessions=tuple(replace(s, source_identity='changed') for s in first.sessions))
    with pytest.raises(ValueError, match='SESSION_DRIFT'):
        audit.Account('tests-only', ResearchPolicy(tuple(market['days'])),
                      calendar=(altered,) + calendar[1:], market=market)
