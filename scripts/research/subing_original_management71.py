"""Versioned, receipt-driven Original holding rules for opened offline JM data."""
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

from guiyi_quant import subing_original_holding29 as later_long
from guiyi_quant import subing_original_holding31 as rules
from scripts.research import subing_adaptive_management47 as physical

POLICY = 'subing_original71_jm_confirmed_management_v1'
REVIEWED_B16_POLICY = 'given_answered_jm2605_b16_v1'
B16_AT = datetime.fromisoformat('2025-12-22T22:15:00+08:00')
B16_OPEN_FILL = datetime.fromisoformat('2025-12-22T21:31:00+08:00')
B16_BAR = tuple(map(Decimal, ('1126.5', '1126', '1116.585677', '1129.5')))


class ManagementReplay(physical.ManagementReplay):
    """Retain the physical receipt interface; activate reviewed B16 only in a given case."""

    _apply_long_fill = staticmethod(rules.apply_jm_research_fill)

    def __init__(self, product, contract, sessions, *, require_p9_handover=False, allow_reviewed_b16=False):
        if type(allow_reviewed_b16) is not bool:
            raise ValueError('MANAGEMENT71_REVIEWED_B16_OPTION')
        super().__init__(product, contract, sessions, require_p9_handover=require_p9_handover)
        self.policy = f'{self.policy}:{POLICY}'
        self.allow_reviewed_b16 = allow_reviewed_b16
        if allow_reviewed_b16:
            self.policy += f':{REVIEWED_B16_POLICY}'

    def _b16_evidence(self, state, bar, previous, current):
        if not self.allow_reviewed_b16:
            return None
        opening = self.opening_fill
        if (self.contract != 'JM2605' or bar.frequency != '15m' or bar.bar_end != B16_AT
                or current.known_at != B16_AT + physical.management_clock.TICK
                or previous.end != B16_AT - timedelta(minutes=15)
                or opening is None or opening.fill_at != B16_OPEN_FILL or opening.quantity != 4
                or state.period.entry_frequency != '15m' or state.period.active_since != B16_OPEN_FILL
                or (bar.close,current.low,bar.ema21,bar.previous_low) != B16_BAR):
            return None
        return later_long.B16Separation(bar, current.low, current.source)

    def _decide_long(self, state, frame, cross, previous, current, options, suppress_handover):
        bar = frame.exit
        if bar.frequency != '15m':
            return super()._decide_long(state, frame, cross, previous, current, options, suppress_handover)
        if rules.strict_ema_breach('LONG', bar):
            frame = replace(frame, gross_floating=None, mark_at=None)
        elif suppress_handover:
            # The parent keeps the actual count when the P9 gate defers transfer.
            state = replace(state, holding_progress=replace(state.holding_progress, qualified_run=0,
                                                            handover_blocked=True))
        proof = self._b16_evidence(state, bar, previous, current)
        return rules.advance_jm_research(
            state, frame, adverse_macd=cross, previous_confirmed_at=previous.known_at,
            b16_separation=proof, owner_sha=later_long.OWNER_SHA if proof else None, **options,
        ).decision
