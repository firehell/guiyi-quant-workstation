from decimal import Decimal as D
from types import SimpleNamespace

from scripts.research import subing_original_drawdown92 as audit


def test_equal_peaks_and_drawdowns_keep_earliest_clock_and_initial_cash():
    a,b,c,d,e=map(audit.AT,('2024-01-02T01:01:00+00:00','2024-01-02T01:02:00+00:00',
                            '2024-01-02T01:03:00+00:00','2024-01-02T01:04:00+00:00',
                            '2024-01-02T01:05:00+00:00'))
    p=lambda at,x:audit.Point(at,audit.INITIAL+D(x),D(0))
    small=audit.extrema([p(a,-10),p(b,-20)])
    assert small['peak']==audit.START and small['trough'].at==b and small['drawdown']==20
    sample=audit.extrema([p(a,100),p(b,100),p(c,75),p(d,74),p(e,74)])
    assert (sample['peak'].at,sample['trough'].at,sample['drawdown'])==(a,d,26)


def test_peak_cash_already_lost_does_not_count_as_in_interval_cash_change():
    peak,trough=map(audit.AT,('2024-01-02T01:00:00+00:00','2024-01-03T01:00:00+00:00'))
    earlier,within=map(audit.AT,('2023-12-01T01:00:00+00:00','2024-01-02T01:01:00+00:00'))

    def flat(when,value):
        leg=dict(gross=D(value),fee=D(0),fill_at=when.isoformat())
        return SimpleNamespace(opening=leg,exits=(),entered=when,quantity=lambda _:0)

    pair=({}, {('JM2405','SHORT','a'):flat(earlier,-20),('JM2405','SHORT','b'):flat(within,12)})
    bounds=((audit.Point(peak,D(100),D(0)),audit.Point(peak,D(80),D(0))),
            (audit.Point(trough,D(70),D(0)),audit.Point(trough,D(62),D(0))))
    result=audit.at_interval(pair,bounds,None)
    assert (result['peak_gap'],result['trough_gap'],result['change_cash'],result['drawdown_change'])==(-20,-8,12,-12)
    assert [row['drawdown_change'] for row in result['rounds']]==[-12,0]


def test_changing_extrema_keeps_the_fixed_window_and_retiming_effects_separate():
    times=[audit.AT(f'2024-01-02T01:0{i}:00+00:00') for i in range(4)]
    key=('JM2405','SHORT','case')
    snaps,rounds,extremes={},{},{}
    for side,levels in [('old',[100,60,90,65]),('new',[100,80,120,70])]:
        amounts=[levels[0],*(b-a for a,b in zip(levels,levels[1:]))]
        legs=[dict(gross=D(value),fee=D(0),fill_at=t.isoformat()) for t,value in zip(times,amounts,strict=True)]
        rounds[side]={key:SimpleNamespace(opening=legs[0],exits=tuple(legs[1:]),entered=times[0],quantity=lambda _:0)}
        snaps[side]={t:audit.Point(t,audit.INITIAL+D(level),D(0)) for t,level in zip(times,levels,strict=True)}
        extremes[side]=audit.extrema(snaps[side].values())
    proof=audit.bridge('old','new',snaps,extremes,rounds,None)
    assert (proof['reference_interval']['drawdown_change'],proof['new_extrema_retiming'],proof['delta'])==(-20,30,10)
    assert (proof['candidate_interval']['drawdown_change'],proof['old_extrema_retiming'])==(25,15)


def test_six_frozen_books_explain_why_the_two_costs_move_drawdown_in_opposite_directions():
    report=audit.study()
    for t,effect,delay,amount in [(1,'-2940.294','-270','-6090.609'),(2,'6930.693','-300','-5880.588')]:
        result=report['results'][str(t)]
        one=result['differences'][-1]
        assert one['old']=='zero' and one['new']=='one' and D(one['delta'])==D(effect)
        assert D(one['new_extrema_retiming'])==0 and D(one['old_extrema_retiming'])==0
        assert D(one['reference_interval']['change_float'])==0
        assert sum(D(e['delta']) for e in result['early'])==D(amount)
        assert sum(D(e['extra_delay_cost']) for e in result['early'])==D(delay)
        assert all(D(e['early_slippage'])==D(e['late_slippage']) for e in result['early'])
    assert len(report['cross_cost']['common'])==8
