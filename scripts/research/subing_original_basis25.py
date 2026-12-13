"""Bind P6 to the sealed physical clock and opening-period prefix in the shared study."""
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_risk24 as ledger
from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_replay as shared


VERSION = ledger.account.VERSION + '_shared_physical_prefix25_v1'


@lru_cache(maxsize=1)
def _archive():
    # Authenticate the source once. It is never returned to signal evaluators.
    pinned = inputs.load(expected_sha256=inputs.MARKET_SHA)
    if payload_hash(pinned) != shared.SEALED_MARKET:
        raise ValueError('BASIS25_MARKET_DRIFT')
    return pinned['days'], pinned['rows'], tuple(inputs.journal._command(c) for c in pinned['minutes'])


def _bars(rows, contract, freq, through):
    selected = []
    for row in rows:
        at = datetime.fromisoformat(row['bar_end'])
        if at > through:
            break
        if row['contract'] != contract:
            raise ValueError('BASIS25_CONTRACT_MISMATCH')
        selected.append(clock._raw(row))
    if not selected or datetime.fromisoformat(selected[-1]['bar_end']) != through or freq not in clock.FREQUENCIES:
        raise ValueError('BASIS25_INCOMPLETE_PERIOD')
    return selected


def authenticated_average(market, product, basis):
    """Rebuild only through the requested endpoint, including the physical warm-up."""
    freq, contract, at = basis.frequency, basis.contract, basis.bar_end
    if freq not in clock.FREQUENCIES or product not in market['rows']:
        raise ValueError('BASIS25_SCOPE')
    rows = _bars(market['rows'][product][freq], contract, freq, at)
    if rows != _bars(_archive()[1][product][freq], contract, freq, at):
        raise ValueError('BASIS25_PREFIX_DRIFT')
    kernel = clock.SubingThs15mKernel(frequency=freq)
    state = kernel.initial_state()
    source = '0' * 64
    for row in rows:
        state, point = kernel.step(state, float(row['close']), bar_end=row['bar_end'])
        source = clock.DIGEST((source, row))
    if (point.ema21 is None or Decimal(str(point.ema21)) != basis.ema
            or source != basis.source_identity):
        raise ValueError('BASIS25_EMA_OR_SOURCE')
    return rows[-1]


def _check_calendar(days, calendar):
    remaining = {(item['contract'], date.fromisoformat(item['day'])): item
                 for pair in days.values() for item in pair}
    for day in calendar:
        item = remaining.pop((day.contract, day.sessions[0].trading_day), None)
        if (not item or len(day.sessions) != len(item['sessions'])
                or any(s.start != datetime.fromisoformat(w['start']) or s.end != datetime.fromisoformat(w['end'])
                       or s.source_identity != item['source_sha256']
                       for s, w in zip(day.sessions, item['sessions'], strict=True))):
            raise ValueError('BASIS25_SESSION_DRIFT')
    if remaining:
        raise ValueError('BASIS25_INCOMPLETE_CALENDAR')


class Account(ledger.account.Account):
    """An offline account that rejects unbound cost terms and EMA-only assertions."""

    def __init__(self, run_id, policy, *, calendar, market):
        super().__init__(run_id, policy, calendar=calendar)
        days, _, tape = _archive()
        if market['days'] != days:
            raise ValueError('BASIS25_DAY_IDENTITY')
        _check_calendar(days, calendar)
        self._input = market
        self._expected_minutes = tape
        self.minute_count = 0

    def _minute_batch(self, rows):
        i = self.minute_count
        if i >= len(self._expected_minutes) or i >= len(self._input['minutes']):
            raise ValueError('BASIS25_PAST_CUTOFF')
        expected = self._expected_minutes[i].rows
        if (len(rows) != len(expected) or frozenset(rows) != frozenset(expected)):
            raise ValueError('BASIS25_EXECUTION_MINUTE')
        super()._minute_batch(rows)
        self.minute_count += 1

    def estimate(self, basis):
        plan = super().estimate(basis)
        mark = self.marks[basis.contract].execution.bar
        row = authenticated_average(self._input, mark.product, basis)
        if (Decimal(row['close']) != mark.close or row['trading_day'] != str(mark.trading_day)):
            raise ValueError('BASIS25_EXECUTION_MISMATCH')
        return plan


def restore(run_id, policy, records, *, calendar, market):
    book = Account(run_id, policy, calendar=calendar, market=market)
    for raw in records:
        book.apply(ledger._command(raw))
    return book
