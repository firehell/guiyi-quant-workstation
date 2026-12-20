"""Replay B19 on the first fully answered archival holding path only."""

from dataclasses import asdict
from decimal import Decimal as D
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding31 as rule
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, apply_account_protection
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_entry_path as entries
from scripts.research import subing_original_follow as follow
from scripts.research import subing_original_holding30 as prior

old = follow.h
DT = prior.DT
CONTRACT, PRODUCT = old.CONTRACT, old.PRODUCT
RUN = 'holding31:2026-04-14:given-b19'
CLOCK = DT('2026-04-14T10:15:00+08:00')
CASE_KEY = '73a73203712beac155f0be966a84c187f8e4699bf1ddab894360fb5e25cdf7c0'


def _archive():
    opening = entries.opening_for(entries._first())
    case, _, identity, _ = opening
    if case['case'] != '2026-04-14' or identity['entry_owner_sha256'] != CASE_KEY:
        raise ValueError('HOLDING31_FIRST_PATH_ONLY')
    folder = follow.OUTPUT / CASE_KEY
    answers = follow.ANSWERS[CASE_KEY]
    frozen = follow._walk(folder, opening, answers, None)
    if (len(answers) != 5 or not frozen['complete_chain'] or frozen['independent_chain']
            or frozen['conditional'] != {'MATCH': 4, 'DIFFERENCE': 1}
            or frozen['independent'] != {'NO_MODEL_POSITION': 5}):
        raise ValueError('HOLDING31_FIRST_ARCHIVE_RESULT')
    initial, init_sha = old.read_json(folder / 'opening.json')
    tape = initial['packet']['opening']
    if tape['status'] != 'OPEN_FILLED':
        raise ValueError('HOLDING31_GIVEN_OPENING')
    reviewed = {}
    records = [*tape['minutes']]
    for number, identity in enumerate((*[answer.seal for answer in answers], frozen['sha256']), 1):
        source, sha = old.read_json(folder / f'step-{number:04d}.json')
        if sha != identity or source['number'] != number:
            raise ValueError('HOLDING31_FIRST_PACKET_IDENTITY')
        packet = source['packet']
        records.extend(packet['minutes'])
        if number <= len(answers):
            at = DT(packet['cutoff'])
            if set(packet['contexts']) != {'15m'}:
                raise ValueError('HOLDING31_FIRST_PACKET_BASIS')
            reviewed[at] = (packet['contexts']['15m'], sha)
    minutes = tuple(old.recorded_minute(record) for record in records)
    first_at = old.recorded_minute(tape['anchor']).received_at
    if first_at != DT(case['cutoff']) or not all(a < b for a, b in zip(
            (first_at, *(minute.received_at for minute in minutes[:-1])),
            (minute.received_at for minute in minutes), strict=True)):
        raise ValueError('HOLDING31_PHYSICAL_TAPE_ORDER')
    return case, old.recorded_minute(tape['anchor']), minutes, reviewed, frozen, init_sha


class FirstGivenReplay:
    def __init__(self, case, anchor):
        self.book = OriginalAccount(RUN, ResearchPolicy((PRODUCT,)))
        self.trace = []
        self.tape = {anchor.execution.bar.bar_end: anchor}
        at, day = anchor.received_at, anchor.execution.bar.trading_day
        intent_id = f'{RUN}:GIVEN_ANSWERED_FIRST_OPEN'
        intent = EntryIntent(intent_id, PRODUCT, CONTRACT, 'LONG', at, '15m', at, day)
        self.book.apply(MinuteBatch((anchor,)))
        self.book.apply(SubmitOpenings(at, (OpenRequest(intent_id, PRODUCT, CONTRACT, 'LONG', old.OPEN_LOTS, at,
                                                        D(case['context'][-1]['close']) - old.RISK_PROBE,
                                                        CASE_KEY),)))
        if CONTRACT not in self.book.pending_opens:
            raise ValueError('HOLDING31_OPEN_NOT_QUEUED')
        self.state = DecisionState(PRODUCT, CONTRACT, as_of=at, pending_entry=intent)

    def step(self, row, review=None):
        bar = row.execution.bar
        at = bar.bar_end
        self.tape[at] = row
        fills = len(self.book.fills)
        self.book.apply(MinuteBatch((row,)))
        state = self.state
        for fill in self.book.fills[fills:]:
            state = rule.apply_jm_research_fill(state, fill)
        pending = self.book.pending_exits.get(CONTRACT)
        if pending is not None and state.exit_state.pending != pending:
            state = apply_account_protection(state, pending)
        position = self.book.positions.get(CONTRACT)
        if state.quantity != (position.quantity if position else 0):
            raise ValueError('HOLDING31_FIRST_OWNERSHIP')
        self.state = state
        if review is None:
            return
        context, seal = review
        previous, current = context[-2:]
        observation = old.technical_observation(context, '15m', row.received_at + old.TIME_TICK)
        if (observation.bar_end != at or observation.close != bar.close
                or row.received_at != at or not row.active_rank1 or bar.physical_contract != CONTRACT
                or D(previous['close']) != self.tape[observation.previous_bar_end].execution.bar.close):
            raise ValueError('HOLDING31_FIRST_PHYSICAL_CLOSE')
        diagnostic = dict(at=at, quantity_before=state.quantity, seal_sha256=seal, close=bar.close,
                          ema21=observation.ema21, source_sha256=payload_hash((bar.source_identity, current, seal)),
                          strict_breach=rule.strict_ema_breach('LONG', observation))
        if not state.quantity:
            self.trace.append(dict(**diagnostic, status='FLAT_AFTER_COUNTERFACTUAL_EXIT', reasons=(), exit=None))
            return
        cross = rule.longs.old.GoldenCross(CONTRACT, '15m', at, observation.confirmed_at, observation.previous_bar_end,
                                           previous['dif'], previous['dea'], current['dif'], current['dea'],
                                           diagnostic['source_sha256']) if observation.raw_macd_cross else None
        previous_known = self.tape[observation.previous_bar_end].received_at + old.TIME_TICK
        decision = rule.advance_jm_research(
            state, DecisionFrame(observation.confirmed_at, exit=observation),
            previous_close=D(previous['close']), previous_confirmed_at=previous_known, adverse_macd=cross,
        ).decision
        if decision.status == 'EXIT_INTENT':
            self.book.apply(SubmitExit(decision.exit))
        self.state = decision.state
        self.trace.append(dict(**diagnostic, **old.decision_view(decision)))

    def restore(self):
        from guiyi_quant.subing_original.account import replay_account

        commands = tuple(old._record(item) for item in self.book.tape)
        rebuilt = replay_account(self.book.run_id, self.book.policy, map(old._command, commands))
        if (tuple(old._record(item) for item in rebuilt.tape) != commands
                or rebuilt.fills != self.book.fills or rebuilt.cash != self.book.cash
                or rebuilt.pending_exits != self.book.pending_exits or rebuilt.positions != self.book.positions):
            raise ValueError('HOLDING31_RESTART_PREFIX')
        self.book = rebuilt


def first_case():
    case, anchor, minutes, reviewed, frozen, init_sha = _archive()
    continuous = FirstGivenReplay(case, anchor)
    replayed = FirstGivenReplay(case, anchor)
    for row in minutes:
        t = row.received_at
        observation = reviewed.get(t)
        continuous.step(row, observation)
        replayed.step(row, observation)
        if t == CLOCK:
            replayed.restore()
    commands = tuple(old._record(item) for item in continuous.book.tape)
    if (continuous.state != replayed.state or continuous.trace != replayed.trace
            or tuple(old._record(item) for item in replayed.book.tape) != commands
            or continuous.book.fills != replayed.book.fills or continuous.book.cash != replayed.book.cash):
        raise ValueError('HOLDING31_RESTART_SUFFIX')
    strict = continuous.trace[3]
    fills = [asdict(fill) for fill in continuous.book.fills]
    if (strict['at'] != CLOCK or strict['close'] != D(1063) or strict['ema21'] != D('1063.084762')
            or strict['quantity_before'] != 3 or rule.B19 not in strict['reasons']
            or continuous.trace[-1]['status'] != 'FLAT_AFTER_COUNTERFACTUAL_EXIT'
            or [(fill['action'], fill['quantity']) for fill in fills] != [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
            or fills[-1]['fill_at'] <= CLOCK or continuous.state.quantity or continuous.book.pending_exits):
        raise ValueError('HOLDING31_STRICT_B19_RESULT')
    old_case = frozen['final']['2026-04-14-holding-owner']
    return _wire(dict(case='2026-04-14', source_first_opening_sha256=init_sha, source_terminal_sha256=frozen['sha256'],
                      historical=dict(reviewed=frozen['reviewed'], conditional=frozen['conditional'],
                                      independent=frozen['independent'], complete_chain=frozen['complete_chain'],
                                      independent_chain=frozen['independent_chain'], fills=old_case['fills']),
                      counterfactual=dict(given_opening=True, decisions=continuous.trace, fills=fills,
                                          cash=continuous.book.cash, terminal_quantity=continuous.state.quantity,
                                          tape_sha256=payload_hash(commands), restarted_at=CLOCK)))


def replay():
    from scripts.research import subing_original_owner31 as owner

    review = owner.report()
    if (review['sources']['15'] != rule.OWNER_SHA
            or review['answers'].get('B19') != '统一严格按收盘跌破执行，原个案保留'):
        raise ValueError('HOLDING31_OWNER_SOURCE')
    first = first_case()
    long_paths = prior.replay()
    short_paths = prior.prior.replay()
    checks = {}
    for lane, path in short_paths['shorts'].items():
        ema_exits = []
        for row in path['management']:
            exit = row['exit']
            if row['status'] == 'EXIT_INTENT' and exit and rule.SHORT_EMA in exit['reasons']:
                if D(row['close']) <= D(row['ema21']) or exit['action'] != 'CLEAR':
                    raise ValueError('HOLDING31_LEGACY_SHORT_EMA_REPLAY')
                ema_exits.append(exit['intent_id'])
        if any(t['expected']['end'] != t['observed'] for t in path['transfers']):
            raise ValueError('HOLDING31_LEGACY_HANDOVER')
        checks[lane] = dict(fills=path['fills'], management_ema_exits=tuple(dict.fromkeys(ema_exits)),
                            transfers=path['transfers'], restart_checks=path['restart_checks'],
                            terminal_quantity=path['quantity'], tape_sha256=path['tape_sha256'])
    long_checks = {key: dict(fills=item['fills'], terminal_quantity=item['terminal_quantity'],
                             tape_sha256=item['tape_sha256'])
                   for key, item in {'B15': long_paths['long_b15'], 'B20': long_paths['long_b20'],
                                     **long_paths['approved_crosses']}.items()}
    return _wire(dict(policy=rule.POLICY, owner_sha256=review['sources']['15'],
                      source_answer_recorded_at=review['recorded_at'], first_answered_position=first,
                      calibration_only=True, training_regressions=dict(longs=long_checks, shorts=checks),
                      independent_score=None, autonomous_entries=0))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, allow_nan=False, sort_keys=True))
