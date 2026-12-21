from decimal import Decimal

from scripts.research import subing_original_march82 as audit


def test_real_owner_reply_chain_preserves_independent_flat_and_later_chart_review():
    result = audit.owner_path()
    assert result['replayed_minutes']==181
    assert result['independent_frozen_position']['quantity']==0
    assert result['entry']['action']=='OPEN_LONG'
    assert result['entry']['quantity_after']==0
    assert len([r for r in result['rows'] if r['phase']=='BLIND_MANAGEMENT'])==2
    assert len([r for r in result['rows'] if r['phase']=='CONTINUOUS_CHART_REVIEW'])==4
    assert len([r for r in result['rows'] if r['phase']=='CLOCK_ONLY' and r['action'] is None])==3
    transfer, = [r for r in result['rows'] if r['action']=='HANDOVER']
    assert (transfer['frequency'], transfer['new_frequency'], transfer['quantity_after'])==('15m','30m',4)
    assert transfer['at']==audit.at('2026-03-02T15:00:00+08:00')


def test_old_closeout_is_a_pending_four_lot_obligation_until_the_verified_fill():
    result = audit.owner_path()
    clear, fill = result['rows'][-2:]
    assert clear['action']=='CLEAR' and clear['pending']==clear['quantity_after']==4
    assert clear['model']['status']=='WAIT_EVIDENCE'
    assert clear['known']<fill['at']==audit.at('2026-03-02T22:31:00+08:00')
    assert fill['quantity_after']==0
    assert [f['trading_day'] for f in result['fills']]==['2026-03-02','2026-03-03']
    assert [Decimal(f['price']) for f in result['fills']]==[Decimal('1088'),Decimal('1079.5')]
    assert result['fees']==Decimal('52.020') and result['net']==Decimal('-2092.020')
    assert [r['status'] for r in result['orders']]==['PENDING','FILLED','PENDING','FILLED']


def test_compare_manager_exit_uses_its_pending_obligation_and_new_supervisor():
    end = audit.at('2026-03-02T22:30:00+08:00')
    assert audit.technical(dict(at=end.isoformat(),status='EXIT_INTENT'),
                           {end+audit.TICK:dict(action='CLEAR',quantity=4)})==('CLEAR',None,4)
    assert audit.technical(dict(at=end.isoformat(),status='HANDOVER',handover=dict(active_frequency='30m')),
                           {})==('HANDOVER','30m',0)
    assert audit.technical(None,{})==(None,None,0)
