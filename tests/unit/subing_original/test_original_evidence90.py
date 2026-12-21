from datetime import datetime, timedelta, timezone
from decimal import Decimal

from scripts.research import subing_original_evidence90 as evidence


ORIGIN = datetime(2025, 7, 1, 1, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)
RECEIVED = ORIGIN+timedelta(days=100)


def _label(identity, date_offset, points, price, label='NEAR', contract='JM2509', side='LONG', frequency='15m'):
    at = ORIGIN+timedelta(days=date_offset)
    p = evidence.frontier.Point('jm',contract,frequency,side,at.date(),at,at+TICK,identity,
                                Decimal(points),Decimal(price))
    return evidence.frontier.Label(identity,p,label,RECEIVED)


def test_same_earlier_cross_month_near_cannot_distinguish_a29_and_a34():
    a33 = _label('A33', 1, '19.110793448359043', '1537', contract='JM2401')
    a29 = _label('A29', 3, '19.47700686922022', '1198.5', 'FAR')
    a34 = _label('A34', 4, '19.459096556799302', '1235.5')
    labels = a33,a29,a34
    result = evidence.challenge(labels)
    review = result['scores']['EARLIER_OTHER_MONTH']
    assert review['OUTSIDE_ALL_NEAR']['correct']==['A29']
    assert review['OUTSIDE_ALL_NEAR']['errors']==['A34']
    for target in (a29,a34):
        proof = evidence.holdout(target.point,labels,'EARLIER_OTHER_MONTH')
        assert proof['geometry']=='UNPROVEN' and proof['near']=={'A33':'OUTSIDE'}
        assert proof['far']=={}


def test_closer_than_known_far_cannot_force_near():
    a13b = _label('A13b',2,'-9.567056514858027','1077.5','FAR')
    a14 = _label('A14',0,'-11.994','1122','FAR')
    held = evidence.holdout(a13b.point,(a13b,a14),'OTHER_DAY')
    assert held['geometry']=='UNPROVEN' and held['probes']['INSIDE_ALL_FAR']=='NEAR'
    assert a13b.geometry=='FAR'


def test_a30_holdout_has_no_same_frequency_and_same_axis_donor():
    a30 = _label('A30',3,'-2.161','1064',side='SHORT')
    a31 = _label('A31',4,'1.36','1050',side='SHORT')
    k01 = _label('K01',1,'-2.53','1200',side='SHORT',frequency='60m')
    wrong_direction = _label('other',2,'-2.50','1100',side='LONG')
    for mode in evidence.MODES:
        result = evidence.holdout(a30.point,(a30,a31,k01,wrong_direction),mode)
        assert result['near']=={} and result['far']=={}
        assert set(result['probes'].values())=={None}


def test_straddled_coordinates_and_truth_are_preserved():
    near = _label('near',0,'-2','100',side='SHORT')
    p = _label('candidate',2,'-3','200',side='SHORT')
    assert evidence.dual_relation(p.point,near.point)=='POINTS_OUTSIDE_RELATIVE_INSIDE'
    result = evidence.holdout(p.point,(near,p),'OTHER_DAY')
    assert result['geometry']=='UNPROVEN' and all(v is None for v in result['probes'].values())


def test_exact_classification_precedes_the_outward_relaxation():
    close_near = _label('near', 1,'4','100')
    outer_far = _label('far', 2,'5','100', 'FAR')
    point = _label('case',3,'6','100','FAR').point
    result = evidence.holdout(point,(close_near,outer_far),'OTHER_DAY')
    assert result['geometry']=='FAR' and result['supports_far']==['far']
    assert set(result['probes'].values())=={None}
