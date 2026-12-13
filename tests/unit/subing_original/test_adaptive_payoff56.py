from decimal import Decimal as D

from scripts.research import subing_adaptive_payoff56 as p


def test_tail_removal_recomputes_mean_without_overcounting_the_maximum():
    stats = p.distribution(map(D, ('-9', '-4', '0', '1', '12')))
    assert stats['net'] == D(0) and stats['median'] == D(0)
    assert stats['winner_top1'] == D(12)/13 and stats['loser_top1'] == D(9)/13
    assert stats['after_top_win_net'] == D(-12)
    assert stats['after_top_win_mean'] == D(-3)
    assert stats['after_top_loss_mean'] == D('2.25')


def payoff(signal, arm, settled, *, closed=True):
    settled = D(settled)
    return dict(signal=signal, arm=arm, side=signal[2], closed=closed, settled=settled, close=settled,
                realized=settled if closed else D(-1), gross=settled, fees=D(0))


def test_dedup_handles_censored_and_opportunity_without_simulated_fill():
    alpha = (2, 'JM2405', 'LONG', 'first')
    beta = (2, 'JM2405', 'SHORT', 'second')
    absent = (2, 'JM2405', 'LONG', 'third')
    rows = [payoff(alpha, 'ref', 10), payoff(alpha, 'A', -2),
            payoff(beta, 'ref', 20, closed=False)]
    offered = {(alpha, 'ref'), (alpha, 'A'), (beta, 'ref'), (absent, 'ref')}
    metric = p.overview(rows, offered)
    assert (metric['eligible_signals'], metric['no_fill_signals'], metric['open_rounds']) == (3, 1, 1)
    assert metric['net_realized'] == D(7) and metric['settled'] == D(28)
    assert metric['dedup_closed_distribution']['net'] == D(4)
    assert metric['dedup_marked_distribution']['net'] == D(14)
    assert metric['dedup_marked_distribution']['median'] == D(4)


def test_shared_and_single_arm_settlement_changes_conserve_the_whole_book():
    alpha = (2, 'JM2405', 'LONG', 'first')
    beta = (2, 'JM2405', 'SHORT', 'second')
    old = [payoff(alpha, 'ref', 15), payoff(beta, 'ref', -3)]
    changed = [payoff(alpha, 'A', 18)]
    result = p.paired(old, changed, across_arms=True)
    assert result['COMMON']['delta'] == D(3)
    assert result['BASE_ONLY']['delta'] == D(3)
    assert sum(row['delta'] for row in result.values()) == D(6)


def test_hold_minute_edges_and_fixed_plan():
    assert [p.bounds(n) for n in (1, 5, 6, 30, 31, 120, 121, 345, 346)] == [
        '1–5', '1–5', '6–30', '6–30', '31–120', '31–120', '121–345', '121–345', '346+']
    p.check_plan()
