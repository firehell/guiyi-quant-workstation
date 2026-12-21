from decimal import Decimal

import pytest

from scripts.research import subing_original_admission82 as audit


def test_strict_upper_direction_is_a_separate_observation():
    def row(side, a, b):
        return dict(side=side, higher={'30m':dict(slope=Decimal(a)), '60m':dict(slope=Decimal(b))})

    assert audit.strict_upper(row('LONG', '-1', '-2')) == 'BOTH_AGAINST'
    assert audit.strict_upper(row('SHORT', '-1', '-2')) == 'BOTH_WITH'
    assert audit.strict_upper(row('LONG', '0', '2')) == 'MIXED_OR_FLAT'
    assert audit.strict_upper(row('LONG', '1', '-2')) == 'MIXED_OR_FLAT'
    assert audit.strict_upper(dict(side='LONG', higher={})) == 'MISSING'


def test_signal_lookup_identifies_the_same_instant_across_offsets_and_rejects_duplicates():
    first = dict(at='2026-03-02T11:30:00+08:00', contract='JM2605', side='LONG')
    key = ('JM2605','LONG',audit.AT('2026-03-02T03:30:00+00:00'))
    assert audit.lookup(dict(rows=[first])) == {key:first}
    with pytest.raises(ValueError, match='ADMISSION82_UNIQUE_SIGNAL'):
        audit.lookup(dict(rows=[first, dict(first, at='2026-03-02T03:30:00+00:00')]))


@pytest.mark.skipif(not (audit.align.OUTPUT/(audit.REVIEW75+'.json')).is_file()
                    or not (audit.cases.OUTPUT/(audit.REVIEW81+'.json')).is_file(),
                    reason='Requires the fixed opened market, answered and continuous-account receipts')
def test_bind_all_market_rows_anchor_exclusions_and_both_existing_book_paths(tmp_path):
    file = audit.study(tmp_path)
    assert file.stem == 'ed341c71b643925511919a94015236fb7de54837dd4dfcecac58f27f4bd73d01'
    report = audit.chain.read(tmp_path, file.stem)
    assert report['market'] == '2a9e48243f65046790b02ad3795b60c592cc307b81bdfd4ae4fd1b7ded47f943'
    rows = audit.lookup(report)
    assert len(rows) == 1379
    summary = report['summary']
    assert summary['qualified'] == 341 and summary['rank_review_overlap'] == 94
    assert (summary['leave_one'],summary['across_month'],summary['both_robust']) == (21,68,15)
    assert summary['direct_exact'] == {'original':8,'revised':8}
    assert summary['execution'] == {
        '1': {'FILLED':238, audit.OCCUPIED:59, audit.P7:29, 'SLIPPAGE_OUTSIDE_BAR':15},
        '2': {'FILLED':196, audit.OCCUPIED:35, audit.P7:24, 'SLIPPAGE_OUTSIDE_BAR':85,'NO_LONGER_RANK1':1}}
    assert all(not row['support']['historical_label_available'] for row in rows.values())
    key = ('JM2605','LONG',audit.AT('2026-03-02T03:30:00+00:00'))
    march = rows[key]
    assert (march['original']['action'],march['rank59']['action'],march['support']['direct']['revised']) == (
        'WAIT_EVIDENCE','OPEN_LONG','OPEN_LONG')
    assert march['support']['upper'] == 'BOTH_AGAINST'
    assert not march['support']['across_month'] and march['support']['survives_one_removal']
    for case in march['execution'].values():
        assert case['request'] is None and case['fill'] is None
        assert case['occupied'] == [dict(contract='JM2605',side='SHORT',quantity=4)]
