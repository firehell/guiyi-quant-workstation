"""Continue the existing batch-18 simulated order after its first minute stayed pending."""

from copy import deepcopy
from decimal import Decimal
import re

from app.market_data.catalog import CatalogError
from app.market_data.domain import BarFrequency
from app.market_data.errors import InfrastructureError
from app.market_data.market_data_service import MarketDataError
from app.market_data.research_inputs import ResearchInputError, safe_diagnostic
from scripts.research import subing_original_blind_holding18 as bridge


holding = bridge.holding
PENDING = 'OPEN_STILL_PENDING'
AWAITING = 'AWAITING_ANSWER'
TICK = bridge.ONE_MINUTE


def _restore(case, model, packet):
    opening = packet['opening']
    if (packet['status'] != PENDING or opening['status'] != PENDING
            or packet['first_management'] != {'minutes': [], 'status': 'NO_MANAGEMENT_QUESTION'}
            or packet['model_commit'] != holding.MODEL or packet['execution_version'] != holding.EXECUTION_VERSION
            or packet['scenario'] != 'GIVEN_OWNER_ACTUAL_VOLUME_LONG' or packet['quantity_requested'] != holding.OPEN_LOTS
            or packet['risk_probe_points'] != str(holding.RISK_PROBE) or packet['automatic_price_stop'] is not False
            or packet['clock_basis'] != 'HISTORICAL_COMPLETED_ENDPOINT_PROXY'
            or packet['sealed_entry_forecast']['status'] != model['status']
            or (case['contract'], case['frequency']) != (holding.CONTRACT, '15m')
            or len(opening['minutes']) != 1):
        raise ValueError('PENDING_OPEN_REQUIRES_ORIGINAL_FIRST_PACKET')
    study = holding.Study(case, model, packet['identity'])
    anchor = holding.recorded_minute(opening['anchor'])
    last = holding.recorded_minute(opening['minutes'][0])
    for row in (anchor, last):
        b = row.execution.bar
        if ((b.product, b.physical_contract, b.frequency) != (holding.PRODUCT, holding.CONTRACT, '1m')
                or row.received_at != b.bar_end or not b.source_identity or not row.active_rank1
                or not b.session_open_at < b.bar_end <= b.session_close_at):
            raise ValueError('PENDING_OPEN_RECORDED_MINUTE_IDENTITY')
    start, end = anchor.execution.bar, last.execution.bar
    expected_left = start.bar_end if end.session_open_at == start.session_open_at else end.session_open_at
    if (anchor.facts_known_at > study.signal or end.bar_end <= start.bar_end or end.trading_day < start.trading_day
            or end.bar_end != expected_left + TICK):
        raise ValueError('PENDING_OPEN_RECORDED_MINUTE_SEQUENCE')
    study.open_requests(anchor)
    study.apply_minute(last)
    if (study.projection() != opening['projection'] or holding.opening_status(study) != PENDING
            or study.owner.fills or not study.owner_state.pending_entry):
        raise ValueError('PENDING_OPEN_PREFIX_REPLAY')
    return study, anchor, last


def _context(source, case, cutoff, day, rows):
    """Prove every displayed bar since the signal from consumed physical minutes."""
    context, provenance = source.context(BarFrequency.M15, day, cutoff)
    try:
        ends = [bridge._timestamp(row['bar_end']) for row in context]
        original = case['context']
        signal = bridge._timestamp(case['cutoff'])
        if (len(ends) < 2 or len(ends) != len(original) or ends[-1] != cutoff or signal not in ends or not signal < cutoff
                or any(a >= b for a, b in zip(ends, ends[1:]))
                or context[:ends.index(signal)+1] != original[-(ends.index(signal)+1):]
                or provenance.get('rank1') != holding.CONTRACT
                or not isinstance(provenance.get('prefix_sha256'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', provenance['prefix_sha256'])):
            raise ResearchInputError('PENDING_OPEN_MANAGEMENT_PREFIX')
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ResearchInputError):
            raise
        raise ResearchInputError('PENDING_OPEN_MANAGEMENT_PREFIX') from None
    minute = {row.execution.bar.bar_end: row.execution.bar for row in rows}
    expected_left, expected_day = signal, rows[0].execution.bar.trading_day
    # The opening anchor is the first row. The successor is read only once per
    # authoritative endpoint even when an earlier management bar predates the fill.
    for stamp, row in zip(ends, context, strict=True):
        if stamp <= signal:
            continue
        expected, expected_day = bridge._endpoint(source, BarFrequency.M15, expected_day, expected_left)
        last = minute.get(stamp)
        if (stamp != expected or last is None or last.trading_day != expected_day
                or row.get('trading_day') != expected_day.isoformat()):
            raise ResearchInputError('PENDING_OPEN_MANAGEMENT_ENDPOINT')
        start = max(expected_left, last.session_open_at)
        count = (stamp - start) // TICK
        if not 1 <= count <= 15:
            raise ResearchInputError('PENDING_OPEN_MANAGEMENT_MINUTE_COVERAGE')
        span = [minute.get(start + i * TICK) for i in range(1, count + 1)]
        if (any(b is None or b.trading_day != expected_day
                or b.session_open_at != last.session_open_at for b in span) or span[-1].bar_end != stamp):
            raise ResearchInputError('PENDING_OPEN_MANAGEMENT_MINUTE_COVERAGE')
        actual = (span[0].open, max(b.high for b in span), min(b.low for b in span), span[-1].close,
                  sum(b.volume for b in span))
        try:
            recorded = tuple(Decimal(row[key]) for key in ('open', 'high', 'low', 'close', 'volume'))
        except (KeyError, TypeError, ArithmeticError):
            raise ResearchInputError('PENDING_OPEN_MANAGEMENT_AGGREGATION') from None
        if actual != recorded:
            raise ResearchInputError('PENDING_OPEN_MANAGEMENT_AGGREGATION')
        expected_left = stamp
    if expected_left != cutoff or expected_day != day:
        raise ResearchInputError('PENDING_OPEN_MANAGEMENT_ENDPOINT')
    return context, provenance


def _next_minute(source, previous, through=None):
    bar = previous.execution.bar
    endpoint, day = bridge._endpoint(source, BarFrequency.M1, bar.trading_day, bar.bar_end)
    if through is not None and endpoint > through:
        raise ResearchInputError('PENDING_OPEN_MANAGEMENT_MINUTE_COVERAGE')
    return bridge._minute(source, endpoint, day, previous=previous)


def resolve(case, opening_model, first_packet, source) -> dict:
    """Rebuild a trusted first packet, then append physical observations to the same simulated order.

    The caller authenticates the first packet and supplies an already opened
    read-only source. A missing fact is terminal for this call.
    """
    study, anchor, previous = _restore(case, opening_model, first_packet)
    packet = deepcopy(first_packet)
    opening, first = packet['opening'], packet['first_management']
    rows = [anchor, previous]
    try:
        first_date = previous.execution.bar.trading_day
        first_end = previous.execution.bar.bar_end
        # The archived order is reconstructed from bytes before any market read.
        if bridge._endpoint(source, BarFrequency.M1, study.signal_day, study.signal) != (first_end, first_date):
            raise ResearchInputError('PENDING_OPEN_FIRST_ENDPOINT_DRIFT')
        while holding.opening_status(study) == PENDING:
            previous = _next_minute(source, previous)
            study.apply_minute(previous)
            rows.append(previous)
            opening['minutes'].append(holding.minute_record(previous))
        opening.update(status=holding.opening_status(study), projection=study.projection())
        if opening['status'] != 'OPEN_FILLED':
            packet['status'] = opening['status']
            return packet

        fill = study.owner.fills[-1]
        cutoff, day = bridge._endpoint(source, BarFrequency.M15, fill.trading_day, fill.fill_at)
        while previous.execution.bar.bar_end < cutoff:
            previous = _next_minute(source, previous, through=cutoff)
            study.apply_minute(previous)
            rows.append(previous)
            first['minutes'].append(holding.minute_record(previous))
            if not study.owner_state.quantity:
                first.update(status='FLAT', projection=study.projection())
                return {**packet, 'status': 'FLAT'}
        context, evidence = _context(source, case, cutoff, day, rows)
        first.update(status=AWAITING, cutoff=cutoff.isoformat(), contexts={'15m': context},
                     provenance={'15m': evidence}, forecast=study.question({'15m': context}, cutoff),
                     projection=study.projection())
        return {**packet, 'status': AWAITING}
    except (ResearchInputError, MarketDataError, CatalogError, InfrastructureError) as exc:
        # Keep the append-only prefix and actual projected quantities through the
        # last successfully consumed minute. Never invent an order or a chart.
        if opening['status'] == PENDING:
            opening.update(status=holding.opening_status(study), projection=study.projection())
        diagnostic = safe_diagnostic(exc, product=holding.PRODUCT, stage='holding_pending_open')
        first.update(status='DATA_INSUFFICIENT', reason=diagnostic['code'], projection=study.projection())
        return {**packet, 'status': 'DATA_INSUFFICIENT'}
