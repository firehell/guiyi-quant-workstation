from decimal import Decimal as D

from scripts.research import subing_adaptive_study45 as study


def test_common_entries_and_changed_membership_have_separate_effects():
    bridge = study.attribution({'a':D(6),'b':D(-5)}, {'a':D(4),'c':D(-1)})
    assert bridge == dict(shared=1, missed=1, added=1, common_change=-2, dropped_change=5,
                          added_change=-1, total=2)


def test_all_cost_cells_and_event_counts_and_open_marks_are_reconciled():
    windows, events, sensitivity = study.review()
    assert len(windows) == 3
    for row in windows.values():
        for tier in row['profiles'].values():
            assert tier['trend05']['rule_effect']['total'] == 0
            assert all(m['metrics']['small_sample'] for m in tier.values())
    change = windows['40']['profiles']['high']['timed']['cost_effect']
    assert change['total'] == D('-20185.734') and change['shared'] == 0
    assert change['dropped_change'] == D('-19688.34') and change['added_change'] == D('-497.394')
    assert windows['40']['price']['remaining_mark'] == D('9180')
    assert windows['36']['profiles']['base']['intersection']['rule_effect']['added_change'] == D('-1493.448')
    assert windows['40']['profiles']['base']['intersection']['rule_effect']['total'] == 0
    output = study.render(windows,events,sensitivity)
    assert output.count('<details>') == 3 and '90 / 164' in output and '151 / 286' in output
    assert '无可用样本' in output and '2026-03-30 11:00' in output
