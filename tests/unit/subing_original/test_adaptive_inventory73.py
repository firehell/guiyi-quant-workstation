from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_inventory73 as s


def test_pair_tallies_keep_zero_and_abstention_in_their_own_groups():
    table = s.tally()
    lack = [D(1)]*19
    low = [D(1)]*20+[D(5)]*5
    first = s.rankings(D('2'), low)
    second = s.rankings(D('2'), lack)
    assert [i['verdict'] for i in first] == ['FAR','NEAR']
    assert [i['verdict'] for i in second] == ['UNPROVEN','UNPROVEN']
    assert [i['verdict'] for i in s.rankings(D(0), low)] == ['NEAR','NEAR']
    s.add(table,dict(direction='LONG',rank59=first[0],contrast72=first[1],
                     context=dict(price_aligned=True,slope_aligned=True,adjacent='ALIGNED')))
    s.add(table,dict(direction='SHORT',rank59=second[0],contrast72=second[1],
                     context=dict(price_aligned=True,slope_aligned=None,adjacent='DAILY_UPPER_NOT_REGISTERED')))
    assert table['LONG']['local_adjacent_aligned']['pairs']=={'FAR/NEAR':1}
    assert table['SHORT']['price_aligned']['pairs']=={'UNPROVEN/UNPROVEN':1}
    assert table['SHORT']['local_aligned']['pairs']=={}
    assert table['SHORT']['all']['rank59_unproven']=={'RANK59_FEWER_THAN_20_PRIOR_CROSSES':1}


@pytest.mark.skipif(not (s.profiles.OUTPUT/(s.SOURCE_58+'.json')).is_file(),
                    reason='Requires the local opened 47/58 archive')
def test_fixed_physical_owner_binds_both_geometries_to_one_target_tape():
    index, old = s.protocol()
    link = index['windows']['2023']['receipts'][0]
    receipt = s.profiles._local_segment('2023',link)
    recorded = s.profiles.read_segment(old['segments'][0]['sha256'])
    seen = set()
    tape = s.e.Tape(receipt)
    for frequency in ('15m','1d'):
        measured = s.scan_frequency(receipt,frequency,tape,seen)
        assert measured['crosses']==recorded['frequencies'][frequency]['crosses']
        assert len(measured['cross_projection'])==64
        assert measured['coverage']['prefix_checks'] >= 3
        assert sum(sum(x['all']['pairs'].values()) for x in measured['table'].values())==measured['crosses']
        if frequency=='1d':
            assert measured['context']=={'DAILY_UPPER_NOT_REGISTERED':measured['crosses']}
    assert len(seen)==sum(recorded['frequencies'][f]['crosses'] for f in ('15m','1d'))


def test_ema21_alignment_preserves_rounded_zero_and_missing_evidence():
    exact = s.ema21_alignment(D('-0.25'), D('-0.025'), 'SHORT')
    assert exact['price_aligned'] and exact['slope_aligned']
    assert exact['residual']==0 and not exact['signs_differ'] and not exact['near_rounding_boundary']
    rounded = s.ema21_alignment(D('0.0000004'), D(0), 'LONG')
    assert rounded['price_aligned'] and not rounded['slope_aligned']
    assert rounded['signs_differ'] and rounded['near_rounding_boundary']
    assert rounded['residual'] == D('0.0000004')
    assert s.ema21_alignment(None, D(0), 'LONG') is None


@pytest.mark.skipif(not (s.OUTPUT/(s.SEALED+'.json')).is_file(), reason='Requires the local 73 seal')
def test_sealed_alignment_agrees_locally_and_at_strict_adjacent_ends():
    aligned = s.audit_alignment()
    expected = {'local': (12734,0,8127), 'adjacent': (12428,306,4606)}
    for scope, (compared, missing, support) in expected.items():
        result = aligned[scope]
        assert (result['compared'],result['missing'],result['both_aligned'])==(compared,missing,support)
        assert result['direction_mismatches']==result['sign_mismatches']==0
        assert result['price_aligned']==result['slope_aligned']==support
        assert result['near_rounding_boundary']==result['residual_above_rounding_bound']==0
        assert result['max_residual']==D('0.000010')
    assert aligned['inventory']==s.SEALED and not aligned['mismatches']
