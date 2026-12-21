from collections import Counter
from copy import deepcopy

import pytest

from scripts.research import subing_adaptive_profiles58 as p


def test_closed_manifest_membership_and_actual_cropped_prefix():
    pinned = p._protocol()
    link = pinned['windows']['2024q1']['receipts'][0]
    source = p._local_segment('2024q1', link)
    result = p._frequencies(source, '15m')
    assert source['physical_contract'] == 'JM2405'
    assert result['crosses'] == 107 and result['coverage']['owned_complete'] == 1318
    assert result['coverage']['prefix_complete'] == 3526
    assert result['coverage']['prefix_checks'] >= 3
    assert sum(result['counts'].values()) == sum(result['half_counts'].values()) == result['crosses']
    assert all((r['last_reference'] is None or r['last_reference'] < r['bar_end']) for r in result['evidence'])
    with pytest.raises(ValueError, match='PATH_SCOPE'):
        p._local_segment('2023', link)
    with pytest.raises(ValueError, match='SOURCE_MEMBER'):
        p._local_segment('2024q1', dict(link, sha256='0' * 64))


def test_stability_retains_latest_scale_for_each_distinct_physical_month():
    frozen = p._protocol()
    segment = p._local_segment('2024q1', frozen['windows']['2024q1']['receipts'][0])
    component = p._frequencies(segment, '15m')
    earlier = deepcopy(component)
    earlier['last_valid'] = dict(component['last_valid'], bar_end=component['evidence'][0]['bar_end'], scale='1000')
    another = deepcopy(component)
    another['last_valid'] = dict(component['last_valid'], scale='1')
    stability = p._stability([(dict(contract='JM2405'), earlier), (dict(contract='JM2405'), component),
                              (dict(contract='JM2409'), another)])
    assert stability['contracts'] == stability['contracts_with_scale'] == 2
    assert stability['months'][0]['segments'] == 2
    assert stability['months'][0]['last_valid'] == component['last_valid']
    assert stability['max_q75'] < 1000


def test_readback_all_shards_and_public_summary_agree():
    summary = p.read_index()
    assert summary['crosses'] == 12734
    assert len(summary['cells']) == 60 and len(summary['segments']) == 82
    source, counts, hashes = Counter(), Counter(), set()
    for member in summary['segments']:
        report = p.read_segment(member['sha256'])
        assert report['identity']['source_47'] == member['source_47']
        assert member['sha256'] not in hashes
        hashes.add(member['sha256'])
        for f, track in report['frequencies'].items():
            assert track['crosses'] == len(track['evidence'])
            source[member['window'], f] += track['crosses']
            counts.update(track['counts'])
    assert sum(source.values()) == sum(counts.values()) == 12734
    assert all(source[w, f] == summary['by_window_frequency'][w][f]['crosses']
               for w in p.WINDOWS for f in p.FREQUENCIES)
    assert sum(c['total']['coverage']['owned_complete'] for c in summary['cells']) == 167192
