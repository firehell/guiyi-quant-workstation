"""Fixed-stimulus comparison only. Never promote a ten-point sensitivity probe into Original."""
from dataclasses import asdict, replace
from datetime import date
import gzip
from hashlib import sha256
import json

from guiyi_quant import subing_original_stop15 as audit
from guiyi_quant.subing_original.account import OriginalAccount, SubmitOpenings, SubmitExit, replay_account
from scripts.research import subing_original_sizing as source
from scripts.research import subing_original_risk14 as old

OUTPUT = source.ROOT / 'output/subing-original-evidence-15/stops-v2.json'


def compare(report, tape, protected):
    run_id = 'jm2605-explicit-stop-sensitivity-15' if protected else report['run_id']
    account = OriginalAccount(run_id, source._policy(report))
    skipped, bindings, commands, requests = [], {}, [], {}
    for line in gzip.decompress(tape).splitlines():
        command = source.journal._command(json.loads(line))
        if isinstance(command, SubmitOpenings):
            request, = command.requests
            if (request.protective_stop or request.contract != 'JM2605' or request.quantity != 4
                    or request.side != 'LONG' or request.decision_id in requests
                    or account.marks[request.contract].execution.bar.close - request.risk_stop != 10):
                raise ValueError('STOP15_REQUEST_SCOPE')
            requests[request.decision_id] = request
            command = replace(command, requests=(replace(request, protective_stop=protected),))
        elif isinstance(command, SubmitExit):
            ob = command.obligation
            if ob.contract not in account.positions:
                if not protected or not any(
                    f.action == 'CLEAR' and bindings[f.decision_id].position_id == ob.position_id
                    and bindings[f.decision_id].reasons == ('RESEARCH_EXPLICIT_PRICE_STOP',) for f in account.fills
                ):
                    raise ValueError('STOP15_UNEXPLAINED_MISSING_POSITION')
                skipped.append(ob.intent_id)
                continue
        else:
            row, = command.rows
            bar = row.execution.bar
            if bar.physical_contract != 'JM2605' or not source.WINDOW[0] <= bar.trading_day <= source.WINDOW[1]:
                raise ValueError('STOP15_MINUTE_SCOPE')
        account.apply(command)
        commands.append(command)
        for ob in account.pending_exits.values():
            if ob.intent_id not in bindings and ob.reasons == ('RESEARCH_EXPLICIT_PRICE_STOP',):
                if (not protected or row.received_at != ob.confirmed_at
                        or bar.close > requests[ob.position_id].risk_stop):
                    raise ValueError('STOP15_UNPROVEN_TRIGGER')
            bindings.setdefault(ob.intent_id, ob)
    projection = source.journal.projection(account)
    if (account.pending_exits or account.pending_opens or account.positions
            or not protected and projection != report['final']
            or projection != source.journal.projection(replay_account(run_id, account.policy, commands))):
        raise ValueError('STOP15_LEDGER_REPLAY')
    rounds, current, state = [], [], audit.Count()
    for f in account.fills:
        if f.action != 'OPEN':
            obligation = bindings[f.decision_id]
            if (current[0].decision_id != obligation.position_id or f.bar_end <= obligation.confirmed_at
                    or f.action != obligation.action or f.contract != obligation.contract):
                raise ValueError('STOP15_UNBOUND_FILL')
        current.append(f)
        if f.action == 'CLEAR' and sum(v.quantity for v in current[1:]) == current[0].quantity:
            item = audit.closed_round(tuple(current), terminal_position=obligation.position_id,
                                      reasons=obligation.reasons)
            state = audit.count(state, item)
            rounds.append(dict(**asdict(item), net=item.gross - item.fees,
                               risk_stop=requests[item.position_id].risk_stop,
                               final_decision_at=obligation.confirmed_at, loss_run=state.net_losses,
                               day_gross=state.day_gross, day_net=state.day_net,
                               explicit_stop_run=state.price_stops,
                               possible_technical_run=[state.technical_min, state.technical_max]))
            current = []
    if current or sum(r['net'] for r in rounds) != account.cash - account.policy.initial_cash:
        raise ValueError('STOP15_UNRECONCILED')
    return source._wire(dict(run_id=run_id, requests=len(requests), rounds=rounds, skipped_stale_exits=skipped,
                             ledger=projection, projection_hash=source.digest(projection)))


def historical():
    result = []
    for contract in ('JM2505', 'JM2509'):
        raw = old._read(f'{old.RESEARCH}/scenarios/{contract}-one_lot-fee1-slip1.json.gz')['result']
        running = 0
        prior, gross_run, net_run = None, 0, 0
        opening = None
        for f in raw['fills']:
            if f['action'] == 'OPEN':
                if opening:
                    raise ValueError('STOP15_LEGACY_DUPLICATE')
                opening = f
                continue
            net = source.D(f['gross_realized']) - source.D(f['fee']) - source.D(opening['fee'])
            running = running + 1 if net < 0 else 0
            day = date.fromisoformat(f['trading_day'])
            gross_run = audit.day_losses(prior, gross_run, day, source.D(f['gross_realized']))
            net_run = audit.day_losses(prior, net_run, day, net)
            prior = day
            result.append(dict(day=f['trading_day'], contract=contract, reasons=f['reasons'],
                               day_gross=gross_run, day_net=net_run,
                               net=str(net), loss_run=running, technical_stop=None))
            opening = None
        if opening:
            raise ValueError('STOP15_LEGACY_OPEN')
    return result


def replay():
    def read(key):
        return source._verified(source.INPUT / key, source.PINNED[key])
    report = json.loads(read('report.json'))
    tape = read('account-tape.jsonl.gz')
    return dict(policy=audit.POLICY, research_only=True, executable=False, extra_credit=[],
                training_inputs=source.PINNED, legacy=historical(), base=compare(report, tape, False),
                hypothetical=compare(report, tape, True))


if __name__ == '__main__':
    data = replay()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode() + b'\n'
    if OUTPUT.exists() and OUTPUT.read_bytes() != payload:
        raise ValueError('STOP15_EXISTING_EVIDENCE_DRIFT')
    if not OUTPUT.exists():
        OUTPUT.write_bytes(payload)
    print(sha256(payload).hexdigest())
