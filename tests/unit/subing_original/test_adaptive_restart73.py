from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_handover73 as hand
from scripts.research import subing_adaptive_restart73 as study


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('Requires opened JM research accounts')
    return study.read(folder,pin)


def test_recovery_is_an_explicit_change_after_three_settled_losses_only():
    state = study.chain.pause.s57.Streak()
    for i in range(1,4):
        with pytest.raises(ValueError,match='NOT_SUSPENDED'):
            state.recovered({})
        state = state.close(dict(day=date(2025,9,i),net=-D(i)))
    assert state.halted==date(2025,9,3)
    with pytest.raises(ValueError,match='RECOVERY_PROFILE'):
        state.recovered(dict(research_recovery='other'))
    reset = state.recovered({})
    rolling = state.recovered(dict(research_recovery=study.ROLLING))
    assert reset.losses==() and rolling.losses==state.losses[-2:]
    assert rolling.halted is reset.halted is None
    next_loss = dict(day=date(2025,9,4),net=-D('.01'))
    assert rolling.close(next_loss).halted==next_loss['day']
    assert reset.close(next_loss).halted is None
    for x in ('0','0.01'):
        assert rolling.close(dict(next_loss,net=D(x))).losses==()


def test_repeated_review_cannot_reopen_or_reset_a_changed_streak():
    evidence = SimpleNamespace(contract='JM2601',bar_end=1,source_identity='source',known_at=2)
    key = evidence.contract,evidence.bar_end,evidence.source_identity
    account = object.__new__(study.RollingAccount)
    account.reviews = {key:(evidence,True)}
    before = account.risk = SimpleNamespace(counters=(('jm',3),))
    account._review(evidence)
    assert account.risk is before
    with pytest.raises(ValueError,match='P7_RECOVERY_IDENTITY_CONFLICT'):
        account._review(SimpleNamespace(**dict(vars(evidence),known_at=3)))


def test_pending_exit_and_opposite_reason_cannot_pass_receipt_audit():
    event = dict(intent_id='old',confirmed_at='2025-09-26T10:00:00+08:00',position_id='p')
    order = dict(event,intent_id='new',confirmed_at='2025-09-26T11:00:00.000001+08:00',
                 reasons=[hand.SHORT_REASON])
    bar = dict(reasons=order['reasons'],status='EXIT_INTENT',handover=None)
    stamp = study.AT('2025-09-26T11:00:00+08:00')
    held = [dict(decision_id='old')]
    study.check_obligations(order,[event,order],held,bar,stamp,True)
    with pytest.raises(ValueError,match='OUTSTANDING_EXIT'):
        study.check_obligations(order,[event,order],[],bar,stamp,True)
    with pytest.raises(ValueError,match='DIRECTION'):
        study.check_obligations(order,[event,order],held,bar,stamp,False)


@pytest.mark.parametrize('ticks,pauses,missed',[(1,80,5),(2,70,16)])
def test_recoveries_follow_closed_rounds_and_original_trading_days(ticks,pauses,missed):
    local(study.OUTPUT/'accounts',study.PINS['roll',ticks])
    _,book = study.load_book('roll',ticks)
    facts = study.rechecks(book)
    assert len(facts['stops'])==len(facts['rechecks'])==pauses
    assert facts['no_open']==missed and facts['continued']>0
    assert all(x['halted']<r['evidence']['day'] for x,r in zip(
        facts['rechecks'],book['projections']['recoveries'],strict=True))
    projection = book['projections']
    with pytest.raises(ValueError,match='TERMINAL_RISK'):
        study.rechecks(dict(book,projections=dict(projection,counters=[['jm',99]])))
    review = projection['recoveries'][0]
    review['evidence']['day'] = facts['rechecks'][0]['halted']
    with pytest.raises(ValueError,match='RESUME_GATE'):
        study.rechecks(book)


@pytest.mark.parametrize('t,counts',[(1,[21,20,16,14]),(2,[17,16,14,12])])
def test_reconciled_proofs_and_no_p3_override(t,counts):
    main = local(study.OUTPUT,study.PRIMARY[t])
    narrow = local(study.OUTPUT/'narrow',study.SUPPLEMENT[t])
    assert narrow['source']==study.PRIMARY[t] and narrow['protocol']==study.ADDITION
    assert main['protocol']==study.PLAN and set(study.RUNS)==set(study.PINS)
    for name,count in zip(('hand','joint','narrow','narrow_roll'),counts,strict=True):
        rows = narrow['receipts'][name]
        assert len(rows)==count==len({r['receipt'] for r in rows})
        for row in rows:
            assert row['earlier'] and row['terminal']=='FILLED'
            fill, = row['received']
            assert fill['decision_id']==row['receipt'] and fill['quantity']==1
            assert study.AT(fill['fill_at'])>study.AT(row['at'])
            if name in study.NARROW and row['side']=='LONG':
                assert row['frequency']=='60m'
    stats = main['accounts'] | narrow['accounts']
    for pair in ('base_narrow','roll_narrow_roll','hand_narrow','joint_narrow_roll'):
        left,right = pair.split('_',1)
        p = narrow['pairs'][pair]
        assert D(stats[right]['net'])-D(stats[left]['net'])==D(p['net'])==sum(map(D,p['by_side'].values()))
        assert D(p['net'])==sum(map(D,p['quarters']['deltas']))
    for name in ('roll','long_roll'):
        assert stats[name]['focus']['status']=='P7_PRODUCT_NET_LOSS_STREAK'
