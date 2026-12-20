from decimal import Decimal as D

import pytest

from scripts.research import subing_original_replay92 as m


def example(verdict, opening):
    stamp = m.ref.at('2024-05-07T03:00:00+00:00')
    known = m.ref.at('2024-05-07T03:00:00.000001+00:00')
    core = dict(contract='JM2409',source='x',side='SHORT',at=stamp,confirmed_at=known,day='2024-05-07',
                range_reason=m.base.discipline.P17 if opening else 'PENDING',range_exit=None,higher={})
    strict = dict(core,height=D('-3.5'),action='WAIT_EVIDENCE',reason='A24_SIGNED_GEOMETRY_UNPROVEN',
                  gap='D3' if opening else 'D3_AND_OPENING')
    scaled = dict(core,frequency='15m',gap=strict['gap'],conditional=(
        ('OPEN_SHORT' if verdict=='NEAR' else 'DO_NOT_OPEN') if opening else 'WAIT_EVIDENCE'),
        decision=dict(height='-3.50',verdict=verdict,reason='geometry',last='2024-05-07T02:45:00.000001+00:00'))
    return strict,dict(core,evidence='y',aligned=True),m.ref.wire(scaled)


@pytest.mark.parametrize('verdict,opening,expected',[
    ('NEAR',True,'OPEN_SHORT'),('FAR',True,'DO_NOT_OPEN'),
    ('NEAR',False,'WAIT_OPENING_RANGE'),('FAR',False,'DO_NOT_OPEN')])
def test_candidate_account_retains_opening_gate(verdict,opening,expected):
    strict,ref,scaled = example(verdict,opening)
    row = m.project(strict,ref,scaled)
    assert row['action']==expected and 'scale_source' in row
    assert 'geometry' not in ref and strict['action']=='WAIT_EVIDENCE'
    scaled['conditional']='OPEN_LONG'
    with pytest.raises(ValueError):
        m.project(strict,ref,scaled)


def test_wrong_market_or_stale_verdict_cannot_pass():
    strict,ref,scaled = example('NEAR',True)
    with pytest.raises(ValueError,match='TARGET_BINDING'):
        m.project(strict,ref,dict(scaled,source='other'))
    with pytest.raises(ValueError,match='TARGET_BINDING'):
        m.project(strict,ref,dict(scaled,decision=dict(scaled['decision'],last=strict['at'].isoformat())))
    ref.update(action='DO_NOT_OPEN',reason='VETO')
    strict.update(action='DO_NOT_OPEN',reason='VETO',gap='VETO')
    scaled.update(conditional='DO_NOT_OPEN',gap='VETO')
    assert m.project(strict,ref,scaled)['action']=='DO_NOT_OPEN'


def test_install_requires_explicit_candidate_identity():
    run = m.Replay.__new__(m.Replay)
    assert m.ARM not in (m.chain.STRICT,m.chain.PROBE)
    for installer in (m.quarter.install,m.ref.manager.install):
        run.arm = m.ARM
        with pytest.raises(ValueError):
            installer(run)
        for invalid in (m.chain.STRICT,'unknown'):
            run.arm = invalid
            with pytest.raises(ValueError):
                installer(run,candidate=invalid)
