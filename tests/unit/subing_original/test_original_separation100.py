from fractions import Fraction

from scripts.research import subing_original_separation100 as study


def point(case, contract, values, human, *, approved=True, axis=1):
    return study.Point(('jm',contract,'15m','2024-01-01',case,'LONG'),(case,),axis,case,
                       tuple(Fraction(x) if x is not None else None for x in values),human,approved)


def test_target_contract_and_unapproved_answers_are_never_donors():
    target = point('T','JM2401',(2,2,2),'NEAR')
    near = point('N','JM2405',(3,3,3),'NEAR')
    invalid = [target, point('M','JM2401',(4,4,4),'FAR'),
               point('X','JM2409',(9,9,9),'FAR',approved=False),
               point('S','JM2409',(9,9,9),'FAR',axis=-1)]
    one = study.holdout(target,[near,*invalid],'joint')
    assert one['label_support'] == ('NEAR',)
    assert one['reason'] == 'MISSING_FAR'
    assert [d['case_ids'] for d in one['forcing']['NEAR']] == [('N',)]
    far = point('F','JM2409',(5,5,5),'FAR')
    ready = study.holdout(target,[near,far,*invalid],'joint')
    assert ready['verdict'] == 'NEAR'
    assert ready['donors']['FAR'][0]['case_ids'] == ('F',)
    changed = point('T','JM2401',(2,2,2),'FAR')
    assert study.holdout(changed,[near,far,*invalid],'joint') == ready


def test_conflicts_keep_equal_values_and_metrics_cannot_be_combined_across_donors():
    near = point('N','JM2401',(1,4,4),'NEAR')
    far = point('F','JM2405',(1,4,4),'FAR')
    report = study.constraints([near,far],'joint')
    assert report['compared'] == report['conflicts_cross_month'] == 1
    target = point('T','JM2409',(3,3,3),'NEAR')
    blocked = study.holdout(target,[near,far],'joint')
    assert blocked['reason'] == 'DONOR_CONFLICT'
    another_near = point('N2','JM2405',(4,1,4),'NEAR')
    farther = point('F2','JM2405',(5,5,5),'FAR')
    result = study.holdout(target,[near,another_near,farther],'joint')
    assert result['label_support'] == ('NEAR','FAR')
    assert not result['forcing']['NEAR']
    assert result['reason'] == 'BETWEEN_OR_INCOMPARABLE'


def test_common_denominator_excludes_missing_axes_for_donors_and_targets():
    target = point('T','JM2401',(2,2,2),'NEAR')
    near = point('N','JM2405',(3,3,None),'NEAR')
    far = point('F','JM2409',(5,5,5),'FAR')
    assert study.holdout(target,[near,far],'rank59')['verdict'] == 'NEAR'
    for model in ('rank59_common','joint'):
        result = study.holdout(target,[near,far],model)
        assert result['reason'] == 'MISSING_NEAR'
        assert result['missing_scale'] == [('N',)]
        assert study.holdout(near,[target,far],model)['reason'] == 'TARGET_SCALE_MISSING'


def test_original_archives_and_donor_roles(tmp_path):
    pin = study.study(tmp_path)
    result = study.io.read(tmp_path,pin)
    cohorts = result['cohorts']
    assert [cohorts[name]['rank59']['total'] for name in ('all','approved','external','jm15')] == [54,30,24,27]
    assert [(v['correct'],v['wrong'],v['unproven']) for v in
            (cohorts['all'][m] for m in study.MODEL)] == [(16,0,38),(15,0,39),(12,0,42)]
    assert all(r['models']['rank59_common']['label_support'] == r['models']['joint']['label_support']
               for r in result['rows'])
    for row in result['rows']:
        for model in row['models'].values():
            for donors in model['donors'].values():
                assert all(d['contract'] != row['key'][1] and
                           set(d['case_ids']) <= study.approved.APPROVED for d in donors)
    assert result['earlier_all_label_diagnostic']['verdicts']['NEAR/NEAR'] == 18
