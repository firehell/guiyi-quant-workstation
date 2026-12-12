"""Independently audit the recorded 11-08 one-lot risk arithmetic on two already seen tapes."""

from datetime import date, datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

from guiyi_quant import subing_original_risk14 as risk
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionFacts
from guiyi_quant.subing_one_lot import planned_loss


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT.parent / 'subing-knowledge-foundation-data/third-camp-v2/refined'
OUTPUT = ROOT / 'output/subing-original-evidence-14/risk.json'
RESEARCH = 'research/strategy-stage-c-20261108'
SELECTION = 'research/strategy-stage-a-20261108/owner-decisions.json'
CONFIRMATION = 'research/user-confirmations-20261108/owner-research-constraints.json'
PAUSES = f'{RESEARCH}/natural-pause-restart-verification.json'
SOURCE = {
    SELECTION: '72291a34bfc23570dd09d122c0ddcf380a4117e6cf36129826b3466efb3bc7fc',
    CONFIRMATION: 'a80955b81d85ca485c249ce976ba0383bd63d5387824f76bf009dd098bec9a34',
    PAUSES: '3405572156b799a16fa82168201743fc55761ab2f7733bbc75fb177caef8b1b5',
    'research/user-confirmations-20261108/CONFIRMATIONS.md': 'a7b17dfcc6ec14cefcb4bae9c1924d07fa3d7ea1f6040933d200a5b6f7da9cbd',
    'research/notion-refresh-20261108/pages/3715b8452a1a806bb63df413405c30e3.md': 'b578c9d4f5801e6e1a015ada18aca3aad051692b4f1a11817e85619c2f9d25d0',
    'research/notion-refresh-20261108/pages/3715b8452a1a80e89db2ff5982d906aa.md': 'a011375b828d392f9d8766646f62128fc128d0f0e47b2d162f85f94dffa6d6cf',
    'closure/blocker-audio/c005_r01-9061f793652f73087b04b450.m4a': 'f9e38d6b53af988bedc9b4ffbc2a6cac38d212aa967295a79511fb68c00fea53',
    'closure/blocker-audio/c008_r03-aed77c861bda53ced92530d4.m4a': 'e6b6616b3e4878c123506ad0c73cd651fbf3d7da68399c3bc66fa82236fe859a',
    'closure/blocker-audio/c008_r03-a7f3b23debaccfc636f32a83.m4a': 'af849c7f9a1cc410f826001305c510309f22a57beffbf1ad9911e04e00da36bb',
    'rules/c005_r01.md': '3565363afcaa8e3a8fcc2fc91f17941aaf61259171ceaaa389b540c2c8fdc581',
    'rules/c008_r03.md': 'd5b4261cde917fdd57495052b08b6fa290fdd2b6e5e951909344f5f1be48efa3',
    'rules/c009_r01.md': '1de0014874ad68da7d15f569a1c44de41441e2c4407d416d7fea264ef76d2bd7',
    'rules/c004_r04.md': '21830322231518618e8588fdd5cbc4fd5a94ea1fcb1e4a9bef14491f446b6744',
    'rules/c003_r01.md': '80cdd02634f4b56da4d6936e6c9b35f6df8f48cae79b48c1c7eb709d28b78a20',
    f'{RESEARCH}/prepared/JM2505.json.gz': '61956c40837b80a87afe99a362d0b0b5d3ce7b4c7cf5c76e959ea9c33bdae79d',
    f'{RESEARCH}/prepared/JM2509.json.gz': 'ea1a6cb83e8aac268b8bf3b6490605aceccbbfc9eb6e2ad1153c79e52e4910e2',
    f'{RESEARCH}/scenarios/JM2505-one_lot-fee1-slip1.json.gz': '304fe675c535b664fc8dff8b8348b559f638ab66436baadcda5fece396d14054',
    f'{RESEARCH}/scenarios/JM2509-one_lot-fee1-slip1.json.gz': '0e063ee894aa7db035f6153dc2471aa8977378f56c2d781cb210c10b8678ad79',
}
DT = datetime.fromisoformat
DAY = date.fromisoformat


def _read(name):
    raw = (LIBRARY / name).read_bytes()
    if sha256(raw).hexdigest() != SOURCE[name]:
        raise ValueError(f'RISK14_ARCHIVE_IDENTITY {name}')
    if name.endswith('.json.gz'):
        return json.loads(gzip.decompress(raw))
    return json.loads(raw) if name.endswith('.json') else None


def _facts(raw):
    fees = FeeSchedule(**{k: v if k == 'source_id' else D(v) for k, v in raw['fees'].items()})
    return ExecutionFacts(**{k: v if k in ('physical_contract', 'source_id') else DAY(v) if k == 'trading_day'
                             else fees if k == 'fees' else D(v) for k, v in raw.items()})


def _rounds(result, prepared):
    receipts = {fill['fill_id']: fill for fill in result['fills']}
    bars = {row['bar']['source_identity']: row for row in prepared['executions']}
    decisions = {action['decision_id']: (action, frame['facts']) for frame in result['trace']
                 for action in frame['actions'] if action['kind'] == 'OPEN'}
    streak, rows = 0, []
    for item in result['closed_rounds']:
        entry, exit = (receipts.pop(k) for k in item['fills'])
        action, decision = decisions[entry['decision_id']]
        open_facts, close_facts = (_facts(bars[leg['bar_source']]['facts']) for leg in (entry, exit))
        quotes = (open_facts, close_facts)
        if (entry['action'], exit['action'], entry['quantity'], exit['quantity']) != ('OPEN', 'CLOSE', 1, 1):
            raise ValueError('RISK14_ROUND_QUANTITY')
        for leg, facts in zip((entry, exit), quotes, strict=True):
            fee_kind, = leg['fee_kinds']
            if ((facts.physical_contract, str(facts.trading_day), facts.source_id, facts.fees.source_id)
                    != (leg['contract'], leg['trading_day'], leg['execution_source'], leg['fee_source'])
                    or facts.fees.amount(fee_kind, D(leg['price']), facts.multiplier) != D(leg['fee'])):
                raise ValueError('RISK14_EXECUTION_FACTS')
        if (entry['side'] != exit['side'] or open_facts.multiplier != close_facts.multiplier
                or DT(entry['fill_at']) <= DT(action['at']) or action['at'] != decision['at']):
            raise ValueError('RISK14_ROUND_IDENTITY')
        gross, net = risk.closed_round_net(side=entry['side'], entry=D(entry['price']), exit=D(exit['price']),
                                           multiplier=open_facts.multiplier, open_fee=D(entry['fee']),
                                           close_fee=D(exit['fee']))
        stop = D(action['initial_stop'])
        estimate = planned_loss(D(entry['price']), stop, entry['side'], open_facts, 1)
        if (gross != D(exit['gross_realized']) or net != D(item['net_pnl']) or estimate is None
                or estimate > risk.TRADE_BUDGET or item['exit_at'] != exit['fill_at']):
            raise ValueError('RISK14_ROUND_RECONCILIATION')
        streak = risk.updated_streak(streak, net)
        rows.append(dict(entry_decision=action['at'], entry_fill=entry['fill_at'], exit_fill=exit['fill_at'],
                         exit_trading_day=exit['trading_day'], entry_id=entry['decision_id'], exit_id=exit['decision_id'],
                         stop=stop, entry_price=D(entry['price']), exit_price=D(exit['price']),
                         multiplier=open_facts.multiplier, tick_size=open_facts.tick_size,
                         open_fee=D(entry['fee']), close_fee=D(exit['fee']), gross=gross, net=net,
                         stop_estimate_at_simulated_open=estimate, streak_since_nonnegative=streak))
    if receipts:
        raise ValueError('RISK14_UNATTRIBUTED_FILL')
    return rows


def _pause(result, rows, saved, prepared):
    starts = [row for row in result['trace'] if row['after']['loss_pause_day'] and not row['before']['loss_pause_day']]
    ends = [row for row in result['trace'] if row['before']['loss_pause_day'] and not row['after']['loss_pause_day']]
    start, = starts
    end, = ends
    trade, = (outcome for outcome in rows if outcome['exit_id'] == start['facts']['decision_id'])
    action, = (a for a in end['actions'] if a['kind'] == 'OPEN')
    frame, pending = end['facts'], start['after']
    day, at, signal_at = DAY(frame['trading_day']), DT(frame['at']), DT(action['signal_at'])
    pause_day, pause_at = DAY(pending['loss_pause_day']), DT(pending['loss_pause_at'])
    releases = {DT(x['at']) for x in prepared['observations'] if x['m30'] is not None
                and signal_at < DT(x['at']) <= at}
    reviewed_restart = (saved['exact_duplicate_ignored'] is True and saved['cash_fees_position_pause_restored'] is True
                        and saved['all_later_outcomes_match_uninterrupted'] is True
                        and pause_at < DT(saved['checkpoint_at']) < at)
    if (not reviewed_restart or trade['streak_since_nonnegative'] != risk.STREAK_TRIGGER
            or DT(trade['exit_fill']) != pause_at or pause_day.isoformat() not in prepared['schedule']
            or day.isoformat() not in prepared['schedule']
            or trade['exit_trading_day'] != saved['pause_trading_day'] or end['after']['loss_streak'] != 0
            or not any(r['entry_id'] == action['decision_id'] for r in rows)
            or not risk.resume_evidence(pause_day=pause_day, day=day, regime=end['after']['regime'], side=action['side'],
                                        pause_at=pause_at, signal_at=signal_at, decision_at=at,
                                        bars_after_signal=len(releases), accepted_open=True,
                                        exit_reconciled=end['before']['quantity'] == 0)):
        raise ValueError('RISK14_PAUSE_RESUME_RECONCILIATION')
    if any(pause_at <= DT(r['entry_decision']) < at for r in rows):
        raise ValueError('RISK14_OPEN_DURING_PAUSE')
    return dict(pause_at=pause_at, pause_trading_day=pause_day, resume_at=at, resume_trading_day=day,
                regime=end['after']['regime'], signal_at=signal_at, bars_after_signal=len(releases),
                open_id=action['decision_id'], prior_exit_id=trade['exit_id'], legacy_checkpoint=saved)


def replay():
    sources = {name: _read(name) for name in SOURCE}
    owner, constraints = sources[SELECTION], sources[CONFIRMATION]
    policy = owner['current_policy']
    if ((D(policy['single_trade_loss_budget_cny']), D(policy['daily_account_loss_budget_cny']),
         policy['consecutive_closed_net_losses_to_halt']) != (risk.TRADE_BUDGET, risk.DAY_BUDGET, risk.STREAK_TRIGGER)
            or policy['lots_per_product'] != 1 or constraints['latest_confirmation'] != 'A-D06'):
        raise ValueError('RISK14_OWNER_SCOPE_CHANGED')
    tapes = {}
    for saved in sources[PAUSES]:
        contract = saved['contract']
        path = f'{RESEARCH}/prepared/{contract}.json.gz'
        prepared = sources[path]
        scenario = sources[f'{RESEARCH}/scenarios/{contract}-one_lot-fee1-slip1.json.gz']
        if (scenario['contract'], prepared['contract'], scenario['prepared_sha256'], saved['prepared_sha256'],
                scenario['kind'], scenario['variant'], scenario['fee_multiplier'], scenario['slippage_ticks']) != (
                contract, contract, SOURCE[path], SOURCE[path], 'SEEN_DEVELOPMENT_PRESSURE_NOT_OOS', 'one_lot', 1, 1):
            raise ValueError('RISK14_SCENARIO_SCOPE')
        result = scenario['result']
        rows = _rounds(result, prepared)
        eligible_days = [risk.daily_limit(D(x['day_start_equity']), D(x['equity'])) for x in result['daily_equity']]
        if any(net != D(x['day_net']) for (net, _), x in zip(eligible_days, result['daily_equity'], strict=True)):
            raise ValueError('RISK14_DAILY_EQUITY_RECONCILIATION')
        observed = [D(finance['day_net']) for x in result['trace'] if (finance := x.get('finance'))
                    and 'day_net' in finance]
        tapes[contract] = dict(rounds=rows, pause=_pause(result, rows, saved, prepared),
                               terminal_days_checked=len(eligible_days), minimum_observed_day_net=min(observed),
                               day_limit_observed=any(net <= -risk.DAY_BUDGET for net in observed))
    examples = []
    for product, budget, lots, multiplier, tick, cited in (
        ('铁矿', '10000', 10, '100', '1', '10'), ('铁矿', '10000', 5, '100', '1', '20'),
        ('螺纹', '10000', 10, '10', '1', '100'), ('螺纹', '10000', 20, '10', '1', '50'),
        ('镍', '20000', 20, '1', '10', '1000'),
    ):
        points = risk.affordable_distance(D(budget), lots=lots, multiplier=D(multiplier), tick=D(tick))
        if points != D(cited):
            raise ValueError('RISK14_COURSE_UNITS')
        examples.append(dict(product=product, budget_cny=budget, lots=lots, implied_multiplier=multiplier,
                             assumed_quote_tick=tick, price_points=points, ticks=points / D(tick)))
    return dict(policy=risk.POLICY, scope='NOV08_OWNER_RESEARCH_AND_SEEN_STAGE_C_SIMULATED_RECEIPTS',
                sources=SOURCE, owner_policy=policy, course_unit_examples=examples, tapes=tapes,
                known_limit_examples=dict(just_before=risk.daily_limit(D('1000000'), D('995001')),
                                          equality=risk.daily_limit(D('1000000'), D('995000'))),
                missing=['UNIVERSAL_INITIAL_STOP_ANCHOR_OR_BUFFER', 'UNIVERSAL_LOSS_COUNT_AND_FRESH_TREND_RULE',
                         'NATURAL_ACCOUNT_DAY_LIMIT_CLEAR_AND_RESTART', 'OWNER_OR_BROKER_FILLS',
                         'AUDIO_BOUND_BUT_NOT_INDEPENDENTLY_LISTENED'])


def main():
    args = sys.argv[1:]
    raw = (json.dumps(replay(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n').encode()
    if args == ['--write']:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        if OUTPUT.exists() and OUTPUT.read_bytes() != raw:
            raise ValueError('RISK14_REPORT_CHANGED')
        if not OUTPUT.exists():
            OUTPUT.write_bytes(raw)
    elif args:
        raise SystemExit('expected --write or no arguments')
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()
