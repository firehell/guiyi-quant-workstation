from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

from scripts.research import subing_original_frontier89 as frontier


TICK = timedelta(microseconds=1)
DAY = datetime(2025, 8, 1, 1, tzinfo=timezone.utc)
ACTIVATION = DAY+timedelta(days=60)


def _point(identity, day, point, close=100, *, side='LONG', contract='JM2509', minutes=0):
    at = DAY+timedelta(days=day, minutes=minutes)
    return frontier.Point('jm',contract,'15m',side,at.date(),at,at+TICK,identity,D(point),D(close))


def _label(identity, day, point, geometry, **kwargs):
    return frontier.Label(identity,_point(identity,day,point,**kwargs),geometry,ACTIVATION)


def test_two_coordinates_and_other_axis_never_get_a_vote():
    target = _point('target', 12, 3)
    library = (_label('far-by-points-only',0,2,'FAR',close=50),
               _label('near-by-points-only',4,4,'NEAR',close=200),
               _label('opposite-axis',2,-10,'NEAR'),
               _label('opposite-side',3,8,'NEAR',side='SHORT'))
    row = frontier.classify(target,library,as_of=ACTIVATION)
    assert row == {'geometry':'UNPROVEN','near':(), 'far':(), 'eligible':2}


def test_today_accepts_a_known_donor_without_backdating_and_preserves_conflict():
    target = _point('target',12,3)
    near = _label('near-other-day',1,4,'NEAR')
    far = _label('far-later-market-day',21,2,'FAR')
    same_day = _label('same-day',12,9,'NEAR',minutes=15)
    lib = (near,far,same_day)
    today = frontier.classify(target,lib,as_of=ACTIVATION)
    assert today['geometry']=='CONFLICT' and today['near']==('near-other-day',)
    assert frontier.classify(target,lib,as_of=ACTIVATION,mode=frontier.distance.EARLY)['geometry']=='NEAR'
    assert frontier.classify(target,lib,as_of=ACTIVATION,mode=frontier.distance.BOTH)['geometry']=='UNPROVEN'
    assert frontier.classify(target,lib,as_of=ACTIVATION,mode=frontier.distance.LIVE)['eligible']==0


def test_maximin_outperforms_closest_in_a_monotone_chain():
    items = [_point(f'chart-{i}',i,i) for i in range(1,6)]
    records = [(p,frontier.classify(p,(),as_of=ACTIVATION)) for p in items]
    chosen = frontier.choose(records,set())
    middle = chosen['maximin']
    assert middle['point']['source']=='chart-3' and middle['worst']==2
    assert middle['branches']['NEAR']['new']==('chart-1','chart-2')
    assert middle['branches']['FAR']['new']==('chart-4','chart-5')
    assert middle['worst_including_answer']==3
    assert chosen['nearest']['point']['source']=='chart-1' and chosen['nearest']['worst']==0


def test_already_answered_points_are_not_proposed_or_counted_as_new():
    candidate = _point('candidate',3,4)
    direct = _point('direct',2,3)
    same_day = _point('same-day',3,4,minutes=15)
    lib = (frontier.Label('answered',direct,'NEAR',ACTIVATION),)
    records = [(p,frontier.classify(p,lib,as_of=ACTIVATION)) for p in (direct,candidate,same_day)]
    effect = frontier.implications(candidate,records,{direct.key})
    assert effect['branches']['NEAR']['gained']==0
    assert effect['branches']['NEAR']['known_answer_checks']==('direct',)
    assert frontier.choose(records,{direct.key})['n']==2


def test_hypothetical_label_surfaces_new_conflicts_on_previously_resolved_points():
    candidate = _point('candidate',3,4)
    resolved = _point('resolved',2,3)
    same_day_donor = _label('anchor',3,2,'FAR',minutes=15)
    records = [(p,frontier.classify(p,(same_day_donor,),as_of=ACTIVATION)) for p in (candidate,resolved)]
    assert records[0][1]['geometry']=='UNPROVEN' and records[1][1]['geometry']=='FAR'
    effect = frontier.implications(candidate,records,set())
    assert effect['branches']['NEAR']['conflicts']==('resolved',)
    assert effect['branches']['FAR']['induced_conflicts']==0


def test_nearly_equal_exact_geometry_keeps_order_and_physical_identity_is_excluded():
    candidate = _point('candidate', 3, '19.459096556799302', '1235.5')
    farther = _point('other', 4, '19.47700686922022', '1198.5')
    before = replace(candidate,contract='JM2509.DCE',source='owned',day=date(2025,8,1))
    assert not frontier.eligible(candidate,before,frontier.distance.DAY)
    assert frontier.supports(candidate,farther,'NEAR') and not frontier.supports(candidate,farther,'FAR')


def test_incomparable_witness_counts_distinct_free_coordinate_classes():
    a = _point('larger-ratio',0,2,20)
    b = _point('smaller-ratio',1,3,100)
    c = _point('same-coordinates',2,3,100)
    d = _point('dominates-all',3,8,40)
    records = [(p,frontier.classify(p,(),as_of=ACTIVATION)) for p in (a,b,c,d)]
    proof = frontier.identifiability(records,[],set())
    assert proof['both_labels_consistent']==4
    assert proof['independent_answer_lower_bound']==2
    assert proof['incomparable_witness']==('larger-ratio','same-coordinates')
