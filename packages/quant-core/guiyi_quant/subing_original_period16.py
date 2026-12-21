"""Classify finalized same-contract multi-period facts without inventing a winner."""

from dataclasses import dataclass

from .subing_original_period_review import PeriodFact
from .subing_original_priority14 import PriorityReview, review_priority


POLICY = 'subing_original_period16_same_clock_evidence_v1'


@dataclass(frozen=True, slots=True)
class PeriodCollision:
    finalized: PriorityReview
    cross_relation: str | None
    independent_relation: str | None
    independently_qualified: tuple[PeriodFact, ...] = ()


def _relation(facts):
    if not facts:
        return 'NONE'
    if len(facts) == 1:
        return 'SINGLE'
    return 'SAME_SIDE' if len({f.side for f in facts}) == 1 else 'OPPOSITE_SIDES'


def review_period_collision(cursor, state, *, incoming, background, **clock_arguments) -> PeriodCollision:
    """Keep raw crossings and explicitly supplied independent qualification in separate columns.

    Neither clock co-occurrence nor a derived upper-period price side can produce
    an independent entry. A finalized repeat has no fresh interaction result.
    """
    incoming = tuple(incoming)
    review = review_priority(cursor, state, incoming=incoming, background=tuple(background), **clock_arguments)
    if review.sequence is None:
        return PeriodCollision(review, None, None)
    scopes = {item.fact for item in incoming if item.fact.role == 'INDEPENDENT_ENTRY'}
    independently_qualified = tuple(sorted(scopes, key=lambda f: (f.frequency, f.source_identity)))
    return PeriodCollision(review, _relation(review.sequence.crosses), _relation(independently_qualified),
                           independently_qualified)
