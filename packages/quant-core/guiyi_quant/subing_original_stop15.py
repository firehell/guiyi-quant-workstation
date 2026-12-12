"""First-camp stop discipline. Audit only, never authorize an order from a loss count."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from .subing_original.account import Fill
from .subing_original_discipline import DisciplineResult

POLICY = 'original_first_camp_closed_stop_audit_v2'


def day_losses(prior_day: date | None, prior: int, day: date, pnl: Decimal) -> int:
    """Lesson 015 uses a same-day streak. Count settled episodes under a specified PnL basis."""
    if (type(day) is not date or type(prior) is not int or prior < 0
            or prior_day is not None and (type(prior_day) is not date or prior_day > day)
            or prior_day is None and prior or not isinstance(pnl, Decimal) or not pnl.is_finite()):
        raise ValueError('STOP15_DAY_EVIDENCE')
    return (prior if prior_day == day else 0) + 1 if pnl < 0 else 0


@dataclass(frozen=True)
class Round:
    position_id: str
    contract: str
    at: datetime
    day: date
    gross: Decimal
    fees: Decimal
    price_stop: bool
    technical_stop: bool | None
    terminal_reason: tuple[str, ...]
    fill_ids: tuple[str, ...]


def closed_round(fills: tuple[Fill, ...], *, terminal_position: str, reasons: tuple[str, ...]) -> Round:
    """A single verified account episode. Its terminal obligation must be bound by the ledger reader."""
    if (not fills or not terminal_position or not reasons or any(not r.strip() for r in reasons)
            or fills[0].decision_id != terminal_position or fills[0].action != 'OPEN'
            or fills[-1].action != 'CLEAR' or len({v.fill_id for v in fills}) != len(fills)):
        raise ValueError('STOP15_INCOMPLETE_OR_DUPLICATE')
    first, last = fills[0], fills[-1]
    left, prior = first.quantity, first
    for i, f in enumerate(fills):
        if (not f.fill_id or type(f.quantity) is not int or f.quantity <= 0
                or not f.fee.is_finite() or f.fee < 0 or not f.gross.is_finite()
                or f.fill_at.utcoffset() is None or f.bar_end.utcoffset() is None
                or f.bar_end > f.fill_at or f.fill_at < prior.fill_at or f.trading_day < prior.trading_day
                or (f.contract, f.side) != (first.contract, first.side)):
            raise ValueError('STOP15_INVALID_LEDGER')
        if i:
            if (f.action not in ('REDUCE', 'CLEAR') or f.bar_end <= first.fill_at
                    or prior.action == 'CLEAR' and (f.action != 'CLEAR' or f.decision_id != prior.decision_id)
                    or f.action == 'CLEAR' and f.decision_id != last.decision_id):
                raise ValueError('STOP15_EXIT_CONFLICT')
            left -= f.quantity
            if left < 0:
                raise ValueError('STOP15_OVERFILL')
        prior = f
    if left:
        raise ValueError('STOP15_STILL_OPEN')
    price_stop = reasons == ('RESEARCH_EXPLICIT_PRICE_STOP',)
    # An EMA / range exit could protect profit or cut a loss. Never infer its purpose from PnL.
    known = True if price_stop else False if reasons == ('RESEARCH_DAY_LOSS_LIMIT',) else None
    return Round(terminal_position, first.contract, last.fill_at, last.trading_day,
                 sum(v.gross for v in fills), sum(v.fee for v in fills), price_stop, known, reasons,
                 tuple(v.fill_id for v in fills))


@dataclass(frozen=True)
class Count:
    net_losses: int = 0
    price_stops: int = 0
    technical_min: int = 0
    technical_max: int = 0
    last: Round | None = None
    pauses: tuple[Round, ...] = ()
    positions: frozenset[str] = frozenset()
    fill_ids: frozenset[str] = frozenset()
    day_gross: int = 0
    day_net: int = 0
    day_pauses: tuple[Round, ...] = ()


def count(state: Count, episode: Round) -> Count:
    """Observe uninterrupted stimuli, including any violations. Never reset a pause by mere passage of time."""
    if state.last == episode:
        return state
    if episode.position_id in state.positions or not state.fill_ids.isdisjoint(episode.fill_ids) or state.last is not None and (
        state.last.contract.rstrip('0123456789') != episode.contract.rstrip('0123456789')
        or episode.at <= state.last.at or episode.day < state.last.day
        or state.last.fill_ids[0].rsplit(':fill:', 1)[0] != episode.fill_ids[0].rsplit(':fill:', 1)[0]
    ):
        raise ValueError('STOP15_EPISODE_IDENTITY')
    low = state.technical_min + 1 if episode.technical_stop is True else 0
    high = state.technical_max + 1 if episode.technical_stop is not False else 0
    prior = state.last.day if state.last else None
    gross = day_losses(prior, state.day_gross, episode.day, episode.gross)
    net = day_losses(prior, state.day_net, episode.day, episode.gross - episode.fees)
    return Count(state.net_losses + 1 if episode.gross < episode.fees else 0,
                 state.price_stops + 1 if episode.price_stop else 0, low, high, episode,
                 state.pauses + ((episode,) if low == 3 else ()), state.positions | {episode.position_id},
                 state.fill_ids.union(episode.fill_ids), gross, net,
                 state.day_pauses + ((episode,) if min(gross, net) == 3 else ()))


def recovery_check(state: Count, result: DisciplineResult, *, signal_at: datetime, signal_day: date,
                   signal_source: str) -> str:
    """Supplement the owner's later-day rule with a strict fresh-signal check. Recheck only."""
    if not state.last or state.last not in (*state.pauses, *state.day_pauses):
        return 'KEEP_PAUSED'
    pause = state.last
    event = result.state.last_event
    if (result.status != 'ENTRY_RECHECK_ALLOWED' or result.state.pending_exits or event is None
            or result.state.last_outcome != (result.status, result.reasons, result.daily_loss, result.approved_budget)
            or event.ledger is None or event.ledger.quantity != 0 or event.ledger.pending_exits != ()
            or event.ledger.trading_day <= pause.day or event.entry is None
            or event.product.lower() != pause.contract.rstrip('0123456789').lower()
            or dict(result.state.rules.product_halts).get(event.product) != pause.day
            or event.session is None
            or not all(f.rpartition(':fill:')[0] == event.account_id for f in state.fill_ids)
            or signal_day != event.ledger.trading_day or signal_source != event.entry.source_identity
            or signal_at.utcoffset() is None or not max(pause.at, event.session.start) < signal_at <= event.at
            or event.entry.regime != 'TREND' or event.entry.direction_supported is not True
            or event.entry.independently_qualified is not True):
        return 'KEEP_PAUSED'
    return 'FRESH_ENTRY_RECHECK_ONLY'
