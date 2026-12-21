"""Compare three prespecified research admissions holding the long execution path constant."""
from datetime import datetime
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk32 as pressure
from scripts.research import subing_original_combined32 as old
from scripts.research import subing_original_entry33 as entry
from scripts.research import subing_original_owner33 as owner
from scripts.research import subing_original_replay33 as replay


def admissions():
    market = old.risk.OpeningDisciplineReplay()
    inputs = tuple(old.prior._inputs(market.work))
    joined = old.joined_signals()
    latest = entry.training_signals(market.work, inputs)
    rows = []
    for (facts, _), earlier, item in zip(inputs, joined['signals'], latest, strict=True):
        at = facts.market.bar_end
        if (item['at'] != at or datetime.fromisoformat(earlier['at']) != at
                or earlier['side'] != facts.side or item['side'] != facts.side
                or earlier['entry32']['base'] != item['batch32_action']):
            raise ValueError('ORIGINAL33_NOT_SAME_INPUT')
        decision = market.review(at, side=facts.side, frequency='15m')
        if decision.reason != earlier['discipline']['reason']:
            raise ValueError('ORIGINAL33_RANGE_CLOCK')
        rows.append(dict(at=at, side=facts.side, crossing=facts.market.height,
                         range_reason=decision.reason, background=item['geometry'],
                         entry31=earlier['entry31']['opening32'], entry32=earlier['entry32']['opening32'],
                         entry33=pressure.qualify_entry(item['action'], decision), base33=item['action']))
    if len(set(r['at'] for r in rows)) != 71 or sum(r['side'] == 'LONG' for r in rows) != 35:
        raise ValueError('ORIGINAL33_SIGNAL_COVERAGE')
    return rows, dict(archive=joined['market_sha256'], history=joined['history_sha256'],
                      turnover=joined['turnover_sha256'], policies=[*joined['policies'], entry.POLICY])


def simulated():
    rows, sources = admissions()
    results = {}
    for label in ('entry31', 'entry32', 'entry33'):
        actions = {r['at']: r[label] for r in rows}
        run = replay.run(actions, run_label=label)
        if (payload_hash(run['market_sha256']) != sources['archive']
                or not run['study_only'] or run['independent_score'] is not None or not run['restart_reconciled']
                or run['summary']['input_actions'] != len(rows)):
            raise ValueError('ORIGINAL33_ACCOUNT_COVERAGE')
        results[label] = run
    return _wire(dict(sources=sources, rows=rows, signals_sha256=payload_hash(rows), accounts=results))


def combined():
    from scripts.research import subing_original_center33 as center

    market = center.checked_market()
    report = simulated()
    report['reference'] = dict(source_run=center.REFERENCE, source_result=center.RESULT, center_sha256=center.REFERENCE_SHA,
                               plus_sha256=center.NATIVE_SHA, revision=market['snapshot']['data_revision'],
                               timeline=market['timeline'], minutes=len(market['minutes']), days=len(market['days']),
                               scope='JM2605_MARKET_AND_SETTLEMENT_ONLY')
    report['reconciliation'] = {key: center.reconcile(run, market) for key, run in report['accounts'].items()}
    report['blind'] = owner.reviewed_path()
    return report


def brief(report):
    return {key: dict(opens=run['summary']['given_open_long'], completed=run['summary']['closed_rounds'],
                      status=run['summary']['opening_order_terminal_statuses'],
                      fee=run['summary']['fees'], net=run['summary']['final_equity_change'],
                      slippage=report['reconciliation'][key]['embedded_slippage'],
                      drawdown=run['summary']['max_drawdown'])
            for key, run in report['accounts'].items()}


if __name__ == '__main__':
    from scripts.research import subing_original_center33 as center

    output = combined()
    print(center.store(output), json.dumps(brief(output), ensure_ascii=False))
