from datetime import datetime, timedelta, timezone
from fractions import Fraction as F
from itertools import product

import pytest

from scripts.research import subing_adaptive_isotonic83 as model


def test_pool_weighted_equal_ratios_and_get_bounded_intervals_without_interpolation():
    observations = [(1, 'NEAR'), (2, 'FAR'), (2, 'FAR'), (3, 'NEAR'), (4, 'FAR'), (5, 'FAR')]
    blocks = model.fit(observations)
    assert blocks == model.fit(reversed(observations))
    assert [(b.first,b.last,b.value,b.count) for b in blocks] == [(1,1,1,1),(2,3,F(1,3),3),(4,5,0,2)]
    assert model.predict(blocks, F(5,2))['verdict'] == 'FAR'
    between = model.predict(blocks, F(3,2))
    assert (between['lower'],between['upper'],between['verdict']) == (F(1,3),1,'UNPROVEN')


def test_ties_and_single_class_cannot_inflate_coverage():
    tie = model.fit([(1, 'NEAR'), (1, 'FAR'), (2, 'FAR'), (2, 'NEAR')])
    assert len(tie) == 1 and tie[0].value == F(1,2)
    assert all(model.predict(tie,v)['verdict']=='UNPROVEN' for v in (0,1,F(3,2),2,3))
    near = model.fit([(1,'NEAR'), (2,'NEAR')])
    far = model.fit([(1,'FAR'), (2,'FAR')])
    assert [model.predict(near,x)['verdict'] for x in (0,1,2,3)] == ['NEAR','NEAR','NEAR','UNPROVEN']
    assert [model.predict(far,x)['verdict'] for x in (0,1,2,3)] == ['UNPROVEN','FAR','FAR','FAR']
    with pytest.raises(ValueError, match='EXACT_RATIO'):
        model.fit([(1.5,'NEAR')])


def test_pava_squared_error_matches_exhaustive_contiguous_partition():
    def error(votes, fitted):
        return sum((F(v)-m)**2 for v,m in zip(votes,fitted,strict=True))

    for labels in product((0,1), repeat=5):
        valid = []
        for cuts in product((False,True), repeat=4):
            means, fitted, start = [], [], 0
            for i, cut in enumerate((*cuts,True),1):
                if cut:
                    mean = F(sum(labels[start:i]),i-start)
                    means.append(mean)
                    fitted.extend([mean]*(i-start))
                    start = i
            if all(a>=b for a,b in zip(means,means[1:])):
                valid.append(error(labels,fitted))
        blocks = model.fit((i+1,'NEAR' if label else 'FAR') for i,label in enumerate(labels))
        real = [b.value for b in blocks for _ in range(b.count)]
        assert error(labels,real) == min(valid)


def test_market_day_and_real_receipt_rules_do_not_treat_proxy_as_knowledge():
    basis = datetime(2025,1,10,1,0,tzinfo=timezone.utc)

    def point(contract, at, direction='LONG'):
        return model.archive.Point(('jm',contract,'15m',at.date().isoformat(),at.isoformat(),direction),
                                   at+timedelta(microseconds=1),1,F(1),F(1))

    target = point('JM2505',basis)
    older = point('JM2509',basis-timedelta(days=1))
    earlier_same_day = point('JM2505',basis-timedelta(minutes=15))
    other_direction = point('JM2509',basis-timedelta(days=2),'SHORT')
    answer_at = basis-timedelta(hours=2)
    Anchor = model.archive.anchor67.Anchor
    library = (Anchor(target,('target',),'FAR',None,None,'UNPROVEN'),
               Anchor(older,('older',),'NEAR',None,answer_at,'FILE_MTIME_PROXY'),
               Anchor(earlier_same_day,('same-day',),'FAR',None,answer_at,model.RECEIVED),
               Anchor(other_direction,('short',),'FAR',None,answer_at,model.RECEIVED))
    assert [x.ids for x in model.predict_for(target,library,'leave_chart')['donors']] == [('older',),('same-day',)]
    assert model.predict_for(target,library,'leave_month')['verdict'] == 'NEAR'
    assert model.predict_for(target,library,'earlier_day')['verdict'] == 'NEAR'
    assert model.predict_for(target,library)['verdict'] == 'UNPROVEN'
    confirmed = (Anchor(older,('older',),'NEAR',None,answer_at,model.RECEIVED),)
    assert model.predict_for(target,confirmed)['verdict'] == 'NEAR'
    at_decision = (Anchor(older,('older',),'NEAR',None,target.known_at,model.RECEIVED),)
    assert model.predict_for(target,at_decision)['verdict'] == 'UNPROVEN'
    with pytest.raises(ValueError,match='DUPLICATE_PHYSICAL_CHART'):
        model.predict_for(target,(library[1],confirmed[0]))


@pytest.mark.skipif(not (model.acted.OUTPUT/(model.CASES79+'.json')).is_file(),
                    reason='Requires the fixed answered market and action records')
def test_full_physical_prefix_receipt_and_answered_action_delta(tmp_path):
    result = model.study(tmp_path)
    assert result.stem == '4d864203dd4428d99d5f9414293ef761e169b8dad7fb0e5e6f64290058054285'
    report = model.archive.anchor67.read(tmp_path,result.stem)
    assert len(report['rows']) == 54
    expected = {'leave_chart':40,'leave_month':24,'earlier_day':28,'received_prior':0}
    assert {m:r['correct'] for m,r in report['cohorts']['all'].items()} == expected
    assert all(r['errors']==0 for r in report['cohorts']['all'].values())
    assert report['cohorts']['jm15']['leave_month']['matrix'] == [
        ['FAR','UNPROVEN',5],['NEAR','NEAR',9],['NEAR','UNPROVEN',13]]
    assert report['actions']['summary']['all']['revised']['union']['exact'] == dict(
        rank59=49,leave_chart=47,leave_month=36,earlier_day=47,received_prior=20)
    assert all(not row['modes']['received_prior']['donors'] for row in report['rows'])
