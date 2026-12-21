from datetime import timedelta

import pytest

from scripts.research import subing_original_range75 as audit


@pytest.fixture(scope='module')
def report():
    return audit.study()


def test_owner_scoped_physical_tape_and_rank59_gating(report):
    segments = report['segments']
    assert report['days'] == 783 and len(segments) == 10
    assert sum(row['owned_bars'] for row in segments.values()) == 9312
    assert sum(row['death_crosses'] for row in segments.values()) == 363
    assert sum(row['breaks'] for row in segments.values()) == len(report['rows']) == 29
    assert sum(row['prehistory_bars'] for row in segments.values()) == 16564
    assert report['totals'] == {'NO_DEATH_CROSS':17, 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE':1,
                               'P18_SCOPE_UNPROVEN':4, 'RANK59_AT_OR_BELOW_MEDIAN':7}
    for row in report['rows']:
        event = row['breakdown']
        assert audit.AT(event['box']['lower_proof']['confirmed_at']) < audit.AT(row['at']) < audit.AT(event['known_at'])
        assert event['market_identity'][:3] == ['jm', row['contract'], '30m']
        if row['entry']:
            r = row['entry']
            assert r['original']['intent'] is None and not r['original']['action'].startswith('OPEN')
            assert audit.AT(r['upper_60']['bar']['confirmed_at']) < audit.AT(row['at'])
            assert audit.AT(r['rank59']['last_reference']) < audit.AT(row['at'])
            assert r['rank_technical'] == (r['p17_reached'] and r['rank59']['verdict'] == 'NEAR')


def test_s6_reproduces_prefix_and_three_closed_lines_but_has_no_death_cross(report):
    s6 = report['S6']
    assert report['S6_matches_74_geometry']
    proof = s6['breakdown']['box']['lower_proof']
    assert audit.AT(proof['confirmed_bar_end']) == audit.BOX_S6
    assert audit.D(proof['lower']) == 1074 and audit.D(s6['breakdown']['box']['upper']) == audit.D('1099.5')
    assert report['S6_prefix']['same_clock_cross'] is None and s6['entry'] is None
    assert [x['streak'] for x in s6['path']['trace']] == [0,1,2,3]
    assert audit.AT(s6['path']['third_inside']) == audit.AT('2025-12-10T23:00:00.000001+08:00')


def test_third_inside_is_market_evidence_and_preexisting_protection_is_timed(report):
    eligible = [row for row in report['rows'] if row['entry'] and row['entry']['rank_technical']]
    third = [row for row in eligible if row['path']['third_inside']]
    assert len(eligible) == 7 and len(third) == 6 and report['simulated_open_receipts'] == 0
    strict = 0
    for row in third:
        path = row['path']
        when = audit.AT(path['third_inside'])
        flags = path['earlier_or_same_market_flags']
        assert all(audit.AT(flags[k]['known_at']) < when
                   for k in ('strict_close_above_preceding_high', 'opposite_golden_cross'))
        assert [x['streak'] for x in path['trace'][-3:]] == [1,2,3]
        assert all(audit.AT(x['known_at']) == audit.AT(x['end']) + timedelta(microseconds=1) for x in path['trace'])
        strict += 'strict_close_above_ema21' in flags and audit.AT(flags['strict_close_above_ema21']['known_at']) < when
    assert strict == 5


def test_quality_epoch_and_contract_do_not_share_predecessors():
    begin = audit.AT('2025-01-01T13:30:00+00:00')
    rows = [dict(bar_end=at.isoformat(), confirmed_at=(at+timedelta(microseconds=1)).isoformat(),
                 high='102', low='98', close='100', dif='0', dea='0', source='test', completed=True,
                 quality=quality, epoch=epoch)
            for i, (quality, epoch) in enumerate((('VERIFIED', 0), ('INVALID', 0), ('VERIFIED', 1)))
            for at in (begin+i*timedelta(minutes=30),)]
    bars = audit.make_bars('JM2505', rows)
    assert bars[-1].previous_bar_end is None
    first, _ = audit.scan(bars[:2])
    resumed, points = audit.scan(bars[2:], first)
    assert resumed.market.bars == (bars[-1],) and points[0].identity[1] == 'JM2505'
    changed = audit.make_bars('JM2509', rows)[0]
    fresh, _ = audit.scan((changed,))
    assert fresh.market.identity != resumed.market.identity
