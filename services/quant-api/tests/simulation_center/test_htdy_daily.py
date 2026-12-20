from decimal import Decimal

from app.simulation_center.htdy_daily import _join, _side


def test_daily_match_requires_eligible_fills_and_exact_evidence():
    amount = Decimal('200000')
    day = dict(equity='200005', margin='100', positions=[['EB2701', 1, '123.0']],
               signals=[['10:00', 'EB2701', 'buy']], fills=[])
    row = dict(paper=_side(day, amount), qualified=True, issues=[])
    record = dict(native=day, previous='200000', run_id='a'*64)
    assert _join(row, day, record, amount)['status'] == 'INCOMPLETE'
    day['fills'].append(['10:03','EB2701','open',1,'123','3','5'])
    assert _join(row, day, record, amount)['status'] == 'MATCH'
    assert _join(dict(row, qualified=False), day, record, amount)['status'] == 'INCOMPLETE'
    changed = dict(day, positions=[['EB2701', -1, '123']])
    assert _join(row, changed, record, amount)['status'] == 'DIFFERENCE'
    changed = dict(day, signals=[['10:00','EB2701','sell']])
    assert _join(row, changed, record, amount)['status'] == 'DIFFERENCE'
    changed = dict(day, fills=day['fills'] * 2)
    assert len(_join(row, changed, record, amount)['fills']['paper_only']) == 1
