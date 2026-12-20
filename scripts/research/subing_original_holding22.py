"""Reconcile the newly answered holding actions on already opened archives."""
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_holding22 as rule
from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, SubmitExit, replay_account
from guiyi_quant.subing_original.exits import ExitObservation
from scripts.research import subing_original_episode_check as episodes
from scripts.research import subing_original_holding17 as archive
from scripts.research import subing_original_owner18 as answers
from scripts.research.subing_original_account_journal import _command, _record, projection
from scripts.research.subing_original_chain_check import read


ROOT = Path(__file__).resolve().parents[2]
RESPONSE = {
    'B13': '夜盘先减，次日上午清仓，下午另算',
    'B14': '直接继续减1手，交给30或者60后继续按照前低前高收破来减手数就行，重新开始计数',
    'S1': '首次收前高之上减1手，反弹后再次突破减去3手只保留1手，单独收上管理周期 EMA21 时直接清仓',
    'S2': '3根k线收回箱内，设置破了箱顶和底背离出现随后金叉，就要直接清仓，空头和多头一样的数的方式',
}
DT = datetime.fromisoformat
OLD_BOX_SHA = '9ed0c77963686b09cc758f6ad586682403f414a1c881d15cd9c42f0297da4e21'


def _owner_evidence():
    # Receive archived wording only. No blind predictions or continuation API.
    known = answers._archive()
    if any(known[k][0] != text or known[k][1].digest != rule.OWNER_SHA256 for k, text in RESPONSE.items()):
        raise ValueError('HOLDING22_OWNER_EVIDENCE')
    followup = read(ROOT / 'output/subing-original-owner-review' / (rule.FOLLOWUP_SHA256 + '.txt'),
                    rule.FOLLOWUP_SHA256).decode().splitlines()[:2]
    if followup != ['1. 留一手', '2. 还要还没有收回箱内就先观察不处理']:
        raise ValueError('HOLDING22_FOLLOWUP_DRIFT')
    structure = read(ROOT / 'output/subing-original-owner-review' / (rule.S2_SHA256 + '.txt'),
                     rule.S2_SHA256).decode()
    if structure != '减1手，清仓，减1手':
        raise ValueError('HOLDING22_S2_STRUCTURE_SOURCE_DRIFT')
    return dict(source_sha256=rule.OWNER_SHA256, wording=RESPONSE,
                followup_sha256=rule.FOLLOWUP_SHA256, followup=dict(zip(('S1', 'S2'), followup, strict=True)),
                s2_structure_sha256=rule.S2_SHA256, s2_structure=structure)


def _b13_and_short_gap():
    settings, events, _, _ = episodes.historical_inputs()
    with patch.object(episodes.clock.c, 'holding', rule):
        path = episodes.replay_path(settings, events, 'BASE')
        old_b10 = episodes.rebound()
    chosen = {DT(row['at']): row for row in path['history']}
    night = DT('2026-02-03T21:45:00+08:00')
    morning, afternoon = episodes.at('09:15'), episodes.at('13:45')
    opening, reduced, cleared = path['fills'][:3]
    if (chosen[night]['management']['exit']['action'] != 'REDUCE'
            or chosen[morning]['management']['exit']['action'] != 'CLEAR'
            or chosen[night]['position_id'] != chosen[morning]['position_id']
            or chosen[afternoon]['position_id'] == chosen[night]['position_id']
            or [(f['action'], f['quantity']) for f in (opening, reduced, cleared)] !=
               [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
            or not night < DT(reduced['fill_at']) < morning < DT(cleared['fill_at']) < afternoon):
        raise ValueError('HOLDING22_B13_PATH_DRIFT')
    return dict(b13=dict(scope='OPENED_OLD_SIMULATION_NOT_PERSONAL_FILLS',
                         path=path, owner_actual_opening_confirmed=False,
                         afternoon_carried_from_night=False),
                b10=dict(scope=old_b10['path']['given']['scope'], fills=old_b10['path']['fills'],
                         source=old_b10['lock']))


def _archived_short(data, day, frequency, entry_at, stop_at, qty, *, given_box=None, through_day=None):
    tape, clocks, _, facts, _ = data
    contract = 'JM2605'
    through_day = through_day or day
    active_clocks = [clocks[key][frequency] for key in sorted(clocks) if day <= key <= through_day]
    tape = tuple(item for item in tape if day <= item.execution.bar.trading_day <= through_day)
    frames = facts[frequency]
    if tuple(item.execution.bar.bar_end for item in tape) != tuple(t for clock in active_clocks for t in clock.minute_ends):
        raise ValueError('HOLDING22_SHORT_ARCHIVE_CLOCK')
    endpoints = tuple(t for clock in active_clocks for t in clock.management_ends)
    previous = dict(zip(endpoints[1:], endpoints[:-1], strict=True))
    account = OriginalAccount(f'holding22:{day}:{frequency}:{entry_at}:given', ResearchPolicy(('jm',)))
    engine = archive.bridge.GivenShortReplay(account, 'jm', contract, active_clocks[0])
    wrapped = restored = None
    evaluated, consumed = [], {}
    for minute in tape:
        bar = minute.execution.bar
        at, trading_day = bar.bar_end, bar.trading_day
        if at > stop_at:
            break
        if trading_day != engine.clock.trading_day:
            engine.clock = clocks[trading_day][frequency]
            engine.minutes = {}
        n = len(account.fills)
        engine.apply_minute(minute)
        consumed[at] = minute
        if at == entry_at:
            engine.request_given_short(quantity=qty, risk_stop=bar.close + D(10))
        for fill in account.fills[n:]:
            if fill.action == 'OPEN':
                wrapped = rule.start_short(engine.position, fill)
            else:
                wrapped = rule.apply_short_fill(wrapped, fill)
        if wrapped is None or wrapped.position.decision != engine.state:
            if wrapped is not None:
                raise ValueError('HOLDING22_SHORT_RECEIPT_PARITY')
            continue
        if not engine.state.quantity or at not in previous:
            continue
        prior_end = previous[at]
        prior = frames[prior_end]
        row = frames[at]
        prior_known = consumed[prior_end].received_at + archive.bridge.TICK
        observation = ExitObservation('jm', contract, frequency, at, minute.received_at + archive.bridge.TICK,
                          D(row['close']), prior_end, D(prior['low']), D(prior['high']), D(str(row['ema'])))
        step = rule.advance_short(wrapped, rule.short.ShortHoldingFrame(
            observation, trading_day, True, prior_known, range_reentry=given_box))
        wrapped = step.state
        if step.status == 'EXIT_INTENT':
            account.apply(SubmitExit(step.exit))
            if restored is None:
                prefix = json.loads(json.dumps([_record(command) for command in account.tape]))
                restored = replay_account(account.run_id, account.policy, (_command(item) for item in prefix))
                if projection(restored) != projection(account):
                    raise ValueError('HOLDING22_SHORT_RESTART_STATE')
        engine.position, engine.state = wrapped.position, wrapped.position.decision
        if (engine.state.exit_state.pending != account.pending_exits.get(contract)
                or account.positions[contract].quantity != engine.state.quantity):
            raise ValueError('HOLDING22_SHORT_ORDER_PARITY')
        evaluated.append(dict(bar_end=at, close=observation.close, ema21=observation.ema21,
                              previous_high=observation.previous_high, day_high=engine.anchor.high,
                              status=step.status, reasons=step.reasons, quantity=engine.state.quantity,
                              box_inside_run=wrapped.box_inside_run,
                              exit=asdict(step.exit) if step.exit else None))
    if restored is None:
        raise ValueError('HOLDING22_SHORT_MISSING_INTENT')
    for command in account.tape[len(restored.tape):]:
        restored.apply(command)
    if projection(restored) != projection(account):
        raise ValueError('HOLDING22_SHORT_RESTART_FINAL')
    return dict(scope='GIVEN_RESEARCH_SHORT_NO_AUTONOMOUS_OPENING',
                autonomous_entries=0, day=day, frequency=frequency, entry_at=entry_at,
                restart_equal=True, evaluations=evaluated, account=projection(account))


def _box_replay(training):
    report = json.loads(read(ROOT / 'output/subing-original-short-09/structure/report-v2.json', OLD_BOX_SHA))
    breakout_at = DT('2026-01-15T11:30:00+08:00')
    point, = [item for item in report['periods']['30m']['all_event_points']
              if DT(item['bar_end']) == breakout_at and item['box_break'] is not None]
    breakout = point['box_break']
    box = breakout['box']
    prior = box['lower_proof']
    prior_market = training[3]['30m'][breakout_at]
    if ((prior['product'], prior['contract'], prior['frequency']) != ('jm', 'JM2605', '30m')
            or DT(breakout['known_at']) >= breakout_at + archive.bridge.TICK * 2
            or DT(breakout['bar_end']) != breakout_at or D(breakout['close']) != D(prior_market['close'])):
        raise ValueError('HOLDING22_BOX_PRIOR_PREFIX')
    given = rule.short.RangeReentry(prior['contract'], prior['frequency'], D(prior['lower']),
                                    D(box['upper']), DT(prior['confirmed_at']), breakout_at,
                                    D(breakout['close']), 'GIVEN_RESEARCH_BOX:' + prior['evidence_id'])
    result = _archived_short(training, date(2026, 1, 15), '30m', breakout_at,
                             DT('2026-01-15T21:35:00+08:00'), 4, given_box=given, through_day=date(2026, 1, 16))
    hit, = [row for row in result['evaluations'] if rule.SHORT_BOX_INSIDE in row['reasons']]
    if ((hit['box_inside_run'], hit['exit']['quantity']) != (3, 1)
            or hit['bar_end'] != DT('2026-01-15T21:30:00+08:00')
            or [(x['action'], x['quantity']) for x in result['account']['fills']]
               != [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1)]):
        raise ValueError('HOLDING22_BOX_ACTION_DRIFT')
    return dict(result, given_box=asdict(given), box_source_sha256=OLD_BOX_SHA,
                original_entry_box_confirmed=False, previous_same_frame='NO_S2_SEPARATE_REDUCTION')


def replay():
    evidence = _owner_evidence()
    longs = _b13_and_short_gap()
    training = archive._archive()
    first = _archived_short(training, date(2025, 12, 10), '15m',
                            DT('2025-12-09T22:00:00+08:00'), DT('2025-12-09T22:20:00+08:00'), 4)
    overlap = _archived_short(training, date(2025, 12, 16), '30m',
                              DT('2025-12-16T10:00:00+08:00'), DT('2025-12-16T11:03:00+08:00'), 4)
    leave_one = _archived_short(training, date(2025, 12, 8), '15m',
                                DT('2025-12-05T21:30:00+08:00'), DT('2025-12-08T13:49:00+08:00'), 4)
    if (first['evaluations'][0]['reasons'] != (rule.SHORT_FIRST,)
            or overlap['evaluations'][-1]['reasons'] != (rule.SHORT_EMA,)
            or [(x['action'], x['quantity']) for x in first['account']['fills']] != [('OPEN', 4), ('REDUCE', 1)]
            or [(x['action'], x['quantity']) for x in overlap['account']['fills']] != [('OPEN', 4), ('CLEAR', 4)]
            or [x['reasons'] for x in leave_one['evaluations'] if x['exit']] != [(rule.SHORT_FIRST,), (rule.SHORT_SECOND,)]
            or [(x['action'], x['quantity']) for x in leave_one['account']['fills']]
                != [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 2)]
            or sum(lot['quantity'] for lot in leave_one['account']['positions']['JM2605']['lots']) != 1):
        raise ValueError('HOLDING22_SHORT_VERIFICATION_DRIFT')
    return _wire(dict(policy=rule.POLICY, evidence=evidence, independent_score=None,
                      source_sha256=training[-1],
                      script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                      policy_sha256=sha256(Path(rule.__file__).read_bytes()).hexdigest(),
                      long_replays=longs, short_previous_high=first, short_leave_one=leave_one,
                      short_ema_overlap=overlap, short_given_box=_box_replay(training),
                      unresolved=['S1_CONSECUTIVE_WITHOUT_PULLBACK', 'S2_ACTUAL_ENTRY_BOX_AND_BOTTOM_PROOFS',
                                  'S2_AUTONOMOUS_HANDOVER_EFFECTIVE_CLOCK', 'B14_LATER_OR_60M_QUANTITY']))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True))
