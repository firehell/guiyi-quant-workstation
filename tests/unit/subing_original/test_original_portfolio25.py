from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from scripts.research import subing_original_portfolio25 as study


@pytest.fixture(scope='module')
def report():
    return study.replay()


@pytest.fixture(scope='module')
def market():
    return study.inputs.load(expected_sha256=study.inputs.MARKET_SHA)


def test_strict_and_conditional_start_flat_and_use_only_new_simulated_orders(report):
    assert len(report['products']) == 15
    assert report['market_clocks'] == 1110 and report['physical_minutes'] == 9810
    assert report['scope'] == ['2026-02-04', '2026-02-05']
    assert report['old_comparison']['fills'] == 3
    strict, cond = report['strict'], report['conditional']
    assert strict['initial'] == cond['initial']
    assert strict['initial']['positions'] == strict['initial']['pending_opens'] == strict['initial']['pending_exits'] == 0
    assert strict['results'] == {'WAIT_EVIDENCE': 83}
    assert strict['commands'] == {'MinuteBatch': 1110}
    assert not strict['fills']
    assert cond['results'] == {'FROZEN_ENTRY_WAIT_EVIDENCE': 82, 'RESEARCH_OPEN_QUEUED': 1}
    selected, = [r for r in cond['candidates'] if r.get('request_id')]
    assert selected['strict']['status'] == 'WAIT_EVIDENCE'
    assert selected['frozen_basis'] == 'RECOMPUTED_AND_VERIFIED_AGAINST_SEAL'
    assert selected['current_conditions']['status'] == 'PASS_KNOWN_NECESSARY'
    assert selected['period']['status'] == 'RECHECK_ENTRY'
    assert selected['p6']['target_lots'] == 4
    assert Decimal(selected['p6']['formula_price']) == Decimal('1150.08603')
    assert Decimal(selected['p6']['target_loss']) == Decimal('8576.028')
    receipts = {e['decision_id']: e for e in cond['account']['account']['order_events'] if e['status'] == 'PENDING'}
    expected = [('OPEN', 4, '2026-02-03T13:16:00+00:00'),
                ('REDUCE', 1, '2026-02-03T13:46:00+00:00'),
                ('CLEAR', 3, '2026-02-04T01:16:00+00:00')]
    assert [(fill['action'], fill['quantity'], fill['fill_at']) for fill in cond['fills']] == expected
    for fill in cond['fills']:
        assert fill['contract'] == 'JM2605' and fill['decision_id'].startswith(selected['request_id'])
        assert datetime.fromisoformat(fill['fill_at']) > datetime.fromisoformat(receipts[fill['decision_id']]['at'])
    assert sum(Decimal(fill['fee']) for fill in cond['fills']) == Decimal('56.496')
    assert cond['account']['counters'] == [['jm', 1]]
    assert not cond['account']['day_loss_triggers'] and not cond['account']['recoveries']
    final = cond['account']['account']
    assert Decimal(final['cash']) == Decimal('996823.504')
    assert not final['positions'] and not final['pending_opens'] and not final['pending_exits']


def test_cold_prefix_rebuild_matches_live_checkpoint_with_position_and_exit_pending(report, market):
    conditional = report['conditional']
    assert set(conditional['checkpoints']) == {'open_pending', 'exit_pending'}
    until = conditional['checkpoints']['exit_pending']
    prefix = study.replay(until=datetime.fromisoformat(until), reverse=True)
    at = prefix['conditional']
    assert at['candidates'] == [row for row in conditional['candidates'] if row['at'] <= until]
    assert at['management'] == [row for row in conditional['management'] if row['bar_end'] <= until]
    assert at['fills'] == conditional['fills'][:1]
    assert at['account']['account']['positions']
    assert at['account']['account']['pending_exits']
    existing, = [r for r in conditional['restarts'] if r['at'] == until]
    assert at['restarts'][-1] == existing

    stream = study.ReplayStream(market)
    assert stream.last_at is None
    assert len(stream.tapes) == 60
    with pytest.raises(ValueError, match='PORTFOLIO25_UNCONSUMED_DATA'):
        stream.finish()
    cutoff = datetime.fromisoformat(until)
    while stream.last_at is None or stream.last_at < cutoff:
        assert stream.advance() is not None
    assert stream.last_at == cutoff
    active = stream.lanes['conditional'].report()
    assert active['account'] == at['account'] and active['holding_sha256'] == at['holding_sha256']
    assert stream.advance() == cutoff + timedelta(minutes=1)
    assert stream.lanes['conditional'].book.fills[-1].action == 'REDUCE'
    while stream.advance() is not None:
        pass
    assert stream.finish() is stream.lanes
    assert stream.finish() is stream.lanes
    assert stream.signal_report['summary'] == report['signal_summary']
    assert study.payload_hash(stream.signal_report) == report['signal_classifier_sha256']
    for name, lane in stream.lanes.items():
        assert study._wire(lane.report()) | {'restarts': report[name]['restarts']} == report[name]


def test_precomputed_driver_rejects_signal_with_replaced_completed_ema_source(market):
    until = datetime.fromisoformat('2026-02-03T13:15:00+00:00')
    prefix = study.scans.prefix(market, until)
    forecasts = study.signals25.replay(market, until=until)
    lane = study._drive(prefix, forecasts, until=until, reverse=False, verify_restart=False)['conditional']
    assert lane.book.pending_opens['JM2605'].quantity == 4
    signal = next(event for batch in forecasts['batches'] for event in batch['events']
                  if event['product'] == 'jm' and event['bar_end'] == until.isoformat())
    signal['ema21']['source_identity'] = '0' * 64
    with pytest.raises(ValueError, match='PORTFOLIO25_SIGNAL_PROVENANCE'):
        study._drive(prefix, forecasts, until=until, reverse=False, verify_restart=False)


def test_unproven_same_clock_priority_waits_under_either_input_order():
    for products in (('jm', 'sa'), ('sa', 'jm'), ('jm', 'jm')):
        planned = [({'product': product}, None, None, None) for product in products]
        assert study._next_clock_order(planned) == ()
        expected = ('SAME_PRODUCT_OPPORTUNITY_CONFLICT' if products[0] == products[1]
                    else 'PEER_COMPARABILITY_OR_ORDER_UNPROVEN')
        assert {row['result'] for row, _, _, _ in planned} == {expected}


def test_archived_open_field_alone_cannot_supply_eligibility():
    event = {'current_strict': {'status': 'WAIT_EVIDENCE'}, 'frozen': {'status': 'OPEN'},
             'frozen_basis': 'SEALED_COMPARISON_ONLY', 'condition_support': {'status': 'PASS_KNOWN_NECESSARY'}}
    assert study._gate(event, 'strict') == 'WAIT_EVIDENCE'
    assert study._gate(event, 'conditional') == 'WAIT_RECOMPUTED_FROZEN_CLASSIFIER'
