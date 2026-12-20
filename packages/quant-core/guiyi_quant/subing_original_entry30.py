"""Time-bound calibration for Original review 14's entry geometry."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from . import subing_original_entry29 as previous
from .subing_original_entry27 import _aware
from .subing_original_entry28 import EntryFacts, EntryFinding, GeometryAnchor


POLICY = 'subing_original_entry30_review14_v1'
MODES = ('POINT_IN_TIME', 'CURRENT_RULE_EARLIER_MARKET_DAYS', 'RETROSPECTIVE_OTHER_DAYS')
Mode = Literal['POINT_IN_TIME', 'CURRENT_RULE_EARLIER_MARKET_DAYS', 'RETROSPECTIVE_OTHER_DAYS']


@dataclass(frozen=True, slots=True)
class ReviewedGeometry:
    anchor: GeometryAnchor
    known_by: datetime
    answer_source: str


def evaluate_entry(facts: EntryFacts, reviews: tuple[ReviewedGeometry, ...], *, as_of: datetime,
                   adjacent: previous.AdjacentAverage | None = None, hypothetical_volume: Decimal | None = None,
                   mode: Mode = 'POINT_IN_TIME', calibration_as_of: datetime | None = None) -> EntryFinding:
    """Keep the market cutoff separate from when the manual calibration was available."""
    if mode not in MODES:
        raise ValueError('ENTRY30_CALIBRATION_MODE')
    if mode == 'POINT_IN_TIME':
        if calibration_as_of is not None:
            raise ValueError('ENTRY30_POINT_IN_TIME_USES_DECISION_CLOCK')
        if not _aware(as_of) or not _aware(facts.market.confirmed_at):
            raise ValueError('ENTRY30_INVALID_DECISION_CLOCK')
        knowledge_at = min(as_of, facts.market.confirmed_at)
    else:
        if not _aware(calibration_as_of) or not _aware(as_of) or calibration_as_of < as_of:
            raise ValueError('ENTRY30_CALIBRATION_CLOCK_REQUIRED')
        knowledge_at = calibration_as_of
    if not _aware(knowledge_at):
        raise ValueError('ENTRY30_INVALID_DECISION_CLOCK')
    anchors = []
    for review in reviews:
        if (not _aware(review.known_by) or not _aware(review.anchor.market.confirmed_at)
                or review.known_by < review.anchor.market.confirmed_at or not review.answer_source.strip()):
            raise ValueError('ENTRY30_INVALID_ANSWER_WITNESS')
        if review.known_by <= knowledge_at:
            anchors.append(review.anchor)
    return previous.evaluate_entry(facts, tuple(anchors), as_of=as_of, adjacent=adjacent,
                                   hypothetical_volume=hypothetical_volume,
                                   before_target_day=mode != 'RETROSPECTIVE_OTHER_DAYS')


review_period30 = previous.review_period29
