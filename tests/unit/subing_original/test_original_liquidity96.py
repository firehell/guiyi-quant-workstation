from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from scripts.research import subing_original_liquidity96 as liquidity


SIGNAL = datetime(2025,9,26,6,tzinfo=timezone.utc)
KNOWN = SIGNAL+timedelta(microseconds=1)
SESSION = Obj(start=SIGNAL-30*liquidity.MINUTE,end=SIGNAL+30*liquidity.MINUTE,trading_day=SIGNAL.date())
ASSET = 'JM2601'


class StrictPrefix(dict):
    def get(self,key):
        assert key[0]==ASSET and key[1]<SIGNAL
        return super().get(key)


def minute(end, amount, *, available=None, contract=ASSET):
    bar = Obj(bar_end=end,confirmed_at=end,observation_eligible=True,physical_contract=contract,
              trading_day=SIGNAL.date(), session_open_at=SESSION.start, volume=D(amount),
              low=D(95), close=D(100), high=D('100.5'),source_identity=end.isoformat())
    facts = Obj(physical_contract=contract,trading_day=SIGNAL.date(),tick_size=D('.5'),
                limit_down=D(85),limit_up=D(115))
    return Obj(received_at=end,facts_known_at=available or end,active_rank1=True,execution=Obj(bar=bar,facts=facts))


def inputs():
    return StrictPrefix({(ASSET,SIGNAL-i*liquidity.MINUTE):minute(SIGNAL-i*liquidity.MINUTE,100 if i>5 else 60)
                         for i in range(1,11)})


def test_directional_room_and_volume_do_not_read_signal_minute():
    rows = inputs()
    buy = liquidity.history((ASSET,'LONG',SIGNAL),KNOWN,SESSION,rows)
    sell = liquidity.history((ASSET,'SHORT',SIGNAL),KNOWN,SESSION,rows)
    assert buy['both'] and buy['volume_lower'] and buy['space_narrow']
    assert (buy['previous_volume'],buy['recent_volume'],buy['room_median'])==(D(500),D(300),D(1))
    assert sell['volume_lower'] and not sell['space_narrow'] and not sell['both']
    assert sell['room_median']==D(10)
    assert len(buy['minutes'])==10 and max(r['available_at'] for r in buy['minutes'])<SIGNAL


def test_missing_wrong_contract_and_late_minutes_and_short_session():
    key = ASSET,'LONG',SIGNAL
    rows = inputs()
    end = SIGNAL-liquidity.MINUTE
    del rows[ASSET,end]
    assert liquidity.history(key,KNOWN,SESSION,rows)['missing']=='MISSING_PHYSICAL_MINUTE'
    rows[ASSET,end] = minute(end,60,available=SIGNAL)
    assert liquidity.history(key,KNOWN,SESSION,rows)['missing']=='PREFIX_NOT_VERIFIED'
    rows[ASSET,end] = minute(end,60,contract='JM2605')
    assert liquidity.history(key,KNOWN,SESSION,rows)['missing']=='PREFIX_NOT_VERIFIED'
    tail = Obj(start=SIGNAL-10*liquidity.MINUTE,end=SESSION.end)
    assert liquidity.history(key,KNOWN,tail,rows)['missing']=='SHORT_SESSION_PREFIX'


def test_scoring_preserves_negative_examples_dual_outside_and_missing():
    def row(label,*,flag=False,missing=None):
        return dict(actual=dict(label=label),
                    history=dict(missing=missing,**dict.fromkeys(liquidity.FLAGS,flag)))
    direct = liquidity.quotes.DIRECT
    rows = [row(direct,flag=True),row(direct),row(direct,missing='MISSING_PHYSICAL_MINUTE'),
            row('BOTH_OPEN',flag=True),row('BOTH_OPEN'),row('BOTH_OUTSIDE',flag=True),row('NEITHER_ISSUED')]
    primary = liquidity.grading(rows,(direct,))
    wider = liquidity.grading(rows,(direct,'BOTH_OUTSIDE'))
    assert (primary['total'],primary['positive'],primary['scored'],primary['missing_positive'])==(5,3,4,1)
    assert tuple(primary['flags']['both'][k] for k in ('tp','fp','fn','tn'))==(1,1,1,1)
    assert (wider['total'],wider['positive'],wider['flags']['both']['tp'])==(6,4,2)


@pytest.mark.skipif(not all((m.OUTPUT/'accounts'/f'{pin}.json').is_file()
                            for m in (liquidity.source.old,liquidity.source.new) for pin in m.PINS.values()),
                    reason='Local sealed study accounts')
def test_fixed_accounts_cover_both_market_outcomes():
    result = liquidity.study()
    assert result['overlap']==dict(opportunities=334, paired_quote_outcomes=216,
                                  primary_outcomes=203,same_quote_label=216)
    for model,direct,n,wide,both in (('89',59,227,242,(7,20,52,148)),('92',67,265,281,(6,17,61,181))):
        row = result['models'][model]
        assert row['actual'][liquidity.quotes.DIRECT]==direct
        assert all(row['actual'][name]>0 for name in liquidity.LABELS)
        record = row['scores']['overall']['primary']
        assert (record['total'], record['scored'], record['positive'])==(n,n,direct)
        assert row['scores']['overall']['all_quote']['total']==wide
        assert tuple(record['flags']['both'][label] for label in ('tp','fp','fn','tn'))==both
        for score in record['flags'].values():
            assert score['tp']+score['fn']==record['scored_positive']
            assert score['tp']+score['fp']+score['fn']+score['tn']==record['scored']
        assert row['examples']['same_contract_side_and_flags'] is not None
