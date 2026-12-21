from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from guiyi_quant.subing_original_entry28 import EntryFinding
from scripts.research import subing_candidate34 as research

REPORT = '45680dcbd3b687822773cfc61072c4a632f31c6f01ab50cc5abb04d2aa4838ef'


def test_relax_only_the_predeclared_band_preserve_all_other_vetoes():
    reason = 'BACKGROUND_INSIDE_MEDIAN_BAND'
    evidence = research.BackgroundFinding('UNPROVEN', reason, 20, ratio='1')
    wait = EntryFinding('WAIT_EVIDENCE', reason)
    gate = research.opening.OpeningDecision('P17_RANGE_EXIT_CONFIRMED')
    assert research.admission('LONG', evidence, wait, gate) == 'OPEN_LONG'
    assert research.admission('SHORT', evidence, wait, gate) == 'OPEN_SHORT'
    assert research.admission('SHORT', evidence, wait, replace(gate, reason='WAIT')) == 'WAIT_OPENING_RANGE'
    for bad in (replace(evidence, count=19), replace(evidence, ratio='100001/100000'), replace(evidence, ratio=None)):
        assert research.admission('LONG', bad, wait, gate) == 'WAIT_EVIDENCE'
    veto = replace(wait, action='DO_NOT_OPEN', reason='LOCAL_AVERAGE_NOT_WITH_TRADE')
    assert research.admission('LONG', evidence, veto, gate) == 'DO_NOT_OPEN'
    with pytest.raises(ValueError, match='REAL_VOLUME'):
        research.admission('LONG', evidence, replace(wait, counterfactual=True), gate)


def test_training_archive_rebuilds_separately_and_recovers_only_on_proven_clock():
    raw = (research.OUTPUT / (REPORT + '.json')).read_bytes()
    assert sha256(raw).hexdigest() == REPORT
    report = json.loads(raw)
    assert report['historical'] == research.score_prior_charts()
    assert report['historical']['changed'] == ['A12a', 'J1', 'MAR02']
    assert report['historical']['independent_score'] is None
    assert report['decisions'] == research._wire(research.signals())
    for group, amounts in [('base', ('-6164.184', '-2836.755')), ('candidate', ('-11883.741', '-4907.586'))]:
        for direction, value in zip(('LONG', 'SHORT'), amounts, strict=True):
            run = report['accounts'][group][direction]
            assert Decimal(run['summary']['final_equity_change']) == Decimal(value)
            assert run['restart_reconciled'] and run['reconciliation']['reconciled']
            assert len(run['reconciliation']['days']) == 43
            assert not run['summary']['terminal_quantity'] and not run['summary']['terminal_pending_exit']
            for item in run['account']['recoveries']:
                proof = item['evidence']
                assert proof['known_at'] == proof['completion']['observed_at']
                assert datetime.fromisoformat(proof['known_at']) - datetime.fromisoformat(proof['bar_end']) == timedelta(microseconds=1)
    short = report['accounts']['candidate']['SHORT']
    stopped, = [x for x in short['candidates'] if x['result'] == 'P7_RECOVERY_SESSION_END_UNPROVEN']
    assert 'request_id' not in stopped and short['summary']['requests'] == 4
    assert short['account']['halted_products'] == [['jm', '2026-01-15']]
