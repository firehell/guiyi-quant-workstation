from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from scripts.research import subing_original_transfer91 as study


ORIGIN = datetime(2023, 1, 16, 1, 30, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
TICK = timedelta(microseconds=1)
REVIEWED = ORIGIN+timedelta(days=20)


def _facts(name, days=0, *, product='jm', contract='JM2305', frequency='30m', height='2', price='100'):
    at = ORIGIN+timedelta(days=days)
    market = ShortFacts(product,contract,frequency,at.date(),at,at+TICK,at-30*MINUTE,at-30*MINUTE+TICK,
                        name,'previous-'+name,D(height),D(price),D(price),D(price)+1,'UNKNOWN',D(35),D(40))
    return EntryFacts(market,'SHORT','EMA21')


def _anchor(name, days, *, geometry='NEAR', **kwargs):
    m = _facts(name,days,**kwargs).market
    return ReviewedGeometry(GeometryAnchor(name,m,'SHORT',geometry),REVIEWED,'owner-source')


def test_five_availability_tracks_do_not_share_future_or_target_month_as_witnesses():
    target = _facts('target')
    same = _anchor('same-contract',-2,height='4')
    future = _anchor('future-other',2,contract='JM2309',height='4')
    wrong_axis = _anchor('wrong-axis',-2,contract='JM2309',height='-4')
    same_day = _anchor('same-day',0,contract='JM2309',height='4')
    donors = (same,future,wrong_axis,same_day)
    assert study.predict(target,donors,study.distance.DAY)['near']==('future-other','same-contract')
    assert study.predict(target,donors,study.distance.EARLY)['near']==('same-contract',)
    assert study.predict(target,donors,study.distance.OTHER)['near']==('future-other',)
    assert study.predict(target,donors,study.distance.BOTH)['eligible']==()
    assert study.predict(target,donors,study.distance.LIVE)['eligible']==()


def test_same_scope_both_classes_still_abstain_on_crossed_coordinates():
    target = _facts('V05',product='sa',contract='SA2305',height='4.02088702922139',price='2706')
    near = _anchor('C5-A',2,product='sa',contract='SA2309',height='4.00716450173155',price='2346')
    far = _anchor('C5-B',3,product='sa',contract='SA2309',height='20.239895435901936',price='2434',geometry='FAR')
    result = study.predict(target,(near,far),study.distance.DAY)
    assert result['classes']==['FAR','NEAR'] and result['geometry']=='UNPROVEN'
    assert study.abstention(result)=='TWO_DISTANCES_UNPROVEN'
    assert study.grade('NEAR',result)=='ABSTAIN'


def test_duplicate_does_not_increase_sample_size_and_conflicting_answer_fails():
    facts = _facts('physical')
    left = dict(case='K01',facts=facts,reviewed='NEAR')
    alias = dict(left,case='U02')
    unique,duplicates = study.deduplicate([left,alias])
    assert unique==[left] and duplicates==[dict(duplicate='U02',retained='K01')]
    with pytest.raises(ValueError,match='CONFLICTING_DUPLICATE'):
        study.deduplicate([left,alias | {'reviewed':'FAR'}])


def test_same_clock_in_another_frequency_is_not_a_duplicate():
    facts = _facts('physical')
    left = dict(case='K01',facts=facts,reviewed='NEAR')
    another = replace(facts,market=replace(facts.market,frequency='60m'))
    right = dict(case='U02',facts=another,reviewed='FAR')
    assert study.deduplicate([left,right])==([left,right],[])


@pytest.mark.parametrize(('geometry','outcome'), [
    ('NEAR','MATCH'), ('FAR','ERROR'), ('CONFLICT','CONFLICT'), ('UNPROVEN','ABSTAIN'),
])
def test_scoring_preserves_errors_conflicts_and_abstention(geometry,outcome):
    assert study.grade('NEAR',dict(geometry=geometry))==outcome


def test_external_reviews_fail_when_an_anchor_has_same_physical_chart_under_an_alias():
    target = _facts('live-row')
    market = replace(target.market,source='old-chart',contract='JM2305.DCE')
    donor = ReviewedGeometry(GeometryAnchor('known-case',market,'SHORT','NEAR'),REVIEWED,'owner-source')
    with pytest.raises(ValueError,match='LIBRARY_OVERLAP'):
        study.review([dict(facts=target)],(donor,))
