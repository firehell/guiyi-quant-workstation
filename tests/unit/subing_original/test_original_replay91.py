from decimal import Decimal as D

import pytest

from scripts.research import subing_original_replay91 as replay


def test_sensitivity_includes_outside_changes_and_does_not_invent_negative_observations():
    x = replay.sensitivity([D('5'), D('-7')], D('1'))
    assert x == dict(n=2, improved=1, worse=1, unchanged=0, median=D('-1'),
                     direct=D('-2'), other=D('3'), without_largest_gain=D('-4'), without_largest_loss=D('8'))
    assert replay.sensitivity([D('4'), D('6')], D('10'))['without_largest_loss'] == D('10')
    with pytest.raises(ValueError, match='DELTAS'):
        replay.sensitivity([], D(0))


def moved_buyback():
    reduce = dict(fill='A', price='1200', action='REDUCE', fee='7.2', lots=1, reasons=['test'], known='a')
    reverse = dict(reduce, known='b', fill='B', reasons=['A20'])
    last = dict(reverse, known='c', fill='C', reasons=['B19'], price='1190', action='CLEAR',
                lots=2, fee='14.28')
    return dict(zero=dict(after=[reverse, last]),
                one=dict(after=[reduce, dict(reverse), dict(last, lots=1, fee='7.14')]), delta=D('-600.06'))


def test_short_buyback_reconciles_one_lot_price_and_actual_fees():
    case = moved_buyback()
    assert replay.price_effect(case, D('60')) == dict(multiplier=60, points=-10, gross=-600, extra_fees=D('.06'))
    case['one']['after'][0]['fee'] = '7.14'
    with pytest.raises(ValueError, match='BUYBACK_VALUE'):
        replay.price_effect(case, D('60'))


@pytest.mark.parametrize('patch', [dict(lots=2), dict(known='later'), dict(fill='later'), dict(reasons=['other'])])
def test_remainder_must_agree_before_attributing_to_a_single_lot(patch):
    case = moved_buyback()
    case['one']['after'][1].update(patch)
    with pytest.raises(ValueError, match='CHANGED_REMAINDER'):
        replay.price_effect(case, D('60'))


@pytest.mark.parametrize('ticks,count,delta,zero_change', [
    (1, 8, '-6090.609', '-3990.399'), (2, 9, '-5880.588', '-3990.399')])
def test_paired_physical_prefix_and_frozen_differences(ticks, count, delta, zero_change):
    prior, transfer = replay.prior, replay.transfer
    original = transfer.read_book(prior.OUTPUT/'accounts', prior.PINS[ticks])
    arms = [transfer.read_book(replay.OUTPUT/'accounts', replay.PINS[ticks, arm]) for arm in replay.ARMS]
    rows, extra = replay.matched(ticks, [original, *arms])
    assert extra == dict(one=[], zero=[]) and len(rows) == count
    assert sum(r['delta'] for r in rows) == D(delta)
    for book, arm in zip(arms, replay.ARMS, strict=True):
        replay.validate_book(original[0], book[0], ticks, arm)
        impact = replay.check_transitions(original[0], book[0], rows, arm)
        assert impact['outside'] == 0
        if arm == 'zero':
            assert impact['delta'] == D(zero_change)
            assert [k[0] for k in impact['changes']] == ['JM2309', 'JM2405']
        else:
            assert impact['delta'] == D(zero_change) + D(delta)
    assert all(r['zero']['after'][0]['known'] > r['known'] for r in rows)
    assert all(r['one']['after'][0]['known'] == r['known'] for r in rows)
    assert replay.sensitivity([r['delta'] for r in rows], D(delta))['without_largest_loss'] > 0


def test_local_page_binds_reviewed_accounts_and_all_matched_paths():
    from html.parser import HTMLParser

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == 'a':
                links.append(dict(attrs)['href'])

    page = replay.render(replay.RESULT)
    content = page.read_text()
    links = []
    Links().feed(content)
    assert content.count('<details>') == 17 and len(links) == 12
    assert all((page.parent / url).is_file() for url in links)
    with pytest.raises(ValueError, match='REPLAY91_RESULT'):
        replay.render('0'*64)
