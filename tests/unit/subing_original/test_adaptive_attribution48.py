from decimal import Decimal as D
import pytest

from scripts.research import subing_adaptive_attribution48 as study


def test_signal_ownership_and_removed_profit_sign():
    a, b, c = ('JM2309', 'SHORT', 't'), ('JM2309', 'LONG', 't'), ('JM2401', 'LONG', 't')
    impact = study.compare({a:D('12.30'), b:D('20')}, {a:D('13.30'), c:D('-5.5')})
    assert impact == dict(shared=1, shared_change=D(1), lost=1, lost_change=D(-20),
                          added=1, added_change=D('-5.5'), difference=D('-24.50'))


def test_unfinished_is_not_a_zero_round():
    with pytest.raises(ValueError, match='INCOMPLETE_ACCOUNT'):
        study.rounds(dict(ending_lots=1, pending_orders=0))


def test_clock_and_evidence_identity(tmp_path):
    assert study.local('2023-01-12T13:16:00+00:00') == '2023-01-12 21:16'
    digest = '0'*64
    (tmp_path / (digest + '.json')).write_text('{}')
    with pytest.raises(ValueError, match='REPORT_HASH'):
        study.read(tmp_path, digest)
