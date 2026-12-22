"""Offline completed-bar observations for one physical tape at a time.

The five-bar swing detector and connected envelope come from the historical
structure and batch 64 studies. The cutoff, symmetry and stage labels remain
research assumptions. No entry, exit, or size is implied by an observation.
"""
from datetime import datetime
from decimal import Decimal as D

from guiyi_quant import subing_recent_structure as swing
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research.subing_adaptive_merge64 import envelope

VERSION = 'subing_structure_v1'
AT = datetime.fromisoformat


def _empty(row):
    return dict(ready=False, bar_end=row['bar_end'], confirmed_at=row.get('confirmed_at'),
                source=row.get('source'), box_low=None, box_high=None, box_known_at=None, in_box=False,
                break_side=None, break_at=None, bars_after_break=None, false_break=False, held_three=False,
                break_status='NONE', reason=None, recent_high=None, recent_low=None, high_at=None, low_at=None,
                high_known_at=None, low_known_at=None, divergence=None, confirmed_divergence=None,
                trend='UNKNOWN', stage='UNKNOWN', space_long=None, space_short=None)


class _Platform:
    """Break first against the previously known box. B0 never counts as one of B1–B3."""

    def __init__(self):
        self.box = self.known = self.retired = None
        self.side = self.start = self.age = None

    def update(self, point, state, bar, known):
        box, available = self.box, self.known
        price = bar.close
        outside = None if not box else 'LONG' if price > box.upper else 'SHORT' if price < box.lower else None
        if self.side or outside:
            if not self.side:
                self.side, self.start, self.age = outside, point['bar_end'], 0
            else:
                self.age += 1
            point.update(break_at=self.start, break_side=self.side, bars_after_break=self.age)
            # c002_r05, c004_r03, c008_r02, c014_r02. A touch counts as a return
            # under the batch 64 convention. Skipping the entire box is distinct.
            if outside is None:
                point.update(break_status='RETURNED', false_break=True)
            elif outside != self.side:
                point.update(break_status='OPPOSITE', reason='OPPOSITE_EDGE_INVALIDATED')
            elif self.age == 3:
                point.update(break_status='CONFIRMED', held_three=True)
            else:
                point.update(break_status='OUTSIDE')
            if point['break_status'] != 'OUTSIDE':
                self.side = self.start = self.age = None
        else:
            # Retire consumed swings only for box construction. Keep independently
            # confirmed highs and lows for distance and divergence observations.
            usable = tuple(p for p in state.pivots if self.retired is None or p.at > self.retired)
            if len(usable) >= 6:
                proposal, reason = envelope(state.contract, usable, known)
                if proposal and proposal.lower <= price <= proposal.upper:
                    if not box or proposal.pivots != box.pivots:
                        box, available = proposal, point['confirmed_at']
                elif box:
                    point.update(break_status='INVALID', reason='CLOSE_OUTSIDE_PROPOSED_RANGE' if proposal else reason)
                    box = available = None
        if box:
            point.update(box_low=str(box.lower), box_high=str(box.upper), box_known_at=available,
                         in_box=box.lower <= price <= box.upper)
        if point['break_status'] in ('OPPOSITE', 'CONFIRMED', 'INVALID'):
            self.retired = bar.at
            box = available = None
        self.box, self.known = box, available


def _direction(highs, lows):
    if min(len(highs), len(lows)) < 2:
        return 'UNKNOWN'
    if all(seq[-1].price > seq[-2].price for seq in (highs, lows)):
        return 'LONG'
    if all(seq[-1].price < seq[-2].price for seq in (highs, lows)):
        return 'SHORT'
    return 'MIXED'


def _stage(point, direction):
    if point['in_box']:
        return 'RANGE'
    if point['break_status'] == 'OUTSIDE':
        return 'BREAKOUT'
    if point['held_three']:
        return 'EARLY'
    if point['break_status'] in ('OPPOSITE', 'INVALID') or point['trend'] not in ('LONG', 'SHORT'):
        return 'UNKNOWN'
    warning = 'TOP' if point['trend'] == 'LONG' else 'BOTTOM'
    if warning in (point['divergence'], point['confirmed_divergence']):
        return 'LATE'
    return 'TREND' if direction in ('UP', 'DOWN') else 'EARLY'


class _Segment:
    def __init__(self, contract):
        self.state = swing.State(contract)
        self.platform = _Platform()
        self.times = {}
        self.pending = self.lines = None

    def _divergence(self, point, pivot, dif, dea):
        # H3, B6, S2, c011_r02 and c012_r05: observe two extremes first.
        # Restrict both DIF values to the corresponding side of zero, mirror
        # the short v2 hypothesis and require a strictly subsequent cross.
        candidate = None
        if pivot:
            top = pivot.side == 'HIGH'
            kind = 'TOP' if top else 'BOTTOM'
            prior = next((p for p in reversed(self.state.pivots) if p.side == pivot.side), None)
            if prior:
                sign = 1 if top else -1
                if (sign * (pivot.price - prior.price) > 0
                        and sign * self.times[prior.at][2] > sign * self.times[pivot.at][2] > 0):
                    candidate = kind
            if self.pending == kind:
                self.pending = None
        if self.pending:
            reverse = 'DEATH' if self.pending == 'TOP' else 'GOLDEN'
            if cross_point(self.lines, dif, dea).cross == reverse:
                point['confirmed_divergence'], self.pending = self.pending, None
        self.lines = dif, dea
        self.pending = candidate or self.pending
        point['divergence'] = self.pending

    def observe(self, point, row, at, known):
        bar = swing.Bar(at, *(D(str(row[k])) for k in ('high', 'low', 'close')))
        dif, dea = D(str(row['dif'])), D(str(row['dea']))
        if not dif.is_finite() or not dea.is_finite():
            raise ValueError('SUBING_STRUCTURE_MACD')
        self.times[at] = row['bar_end'], row['confirmed_at'], dif
        latest, flags = swing.step(self.state, bar, contract=self.state.contract)
        self._divergence(point, latest.pivots[-1] if flags['pivot_confirmed_now'] else None, dif, dea)
        # Discard the detector's older envelope. Only batch 64 defines this box.
        self.state = swing.State(latest.contract, bars=latest.bars, pivots=latest.pivots, last_at=at)
        self.platform.update(point, self.state, bar, known)
        highs = [p for p in latest.pivots if p.side == 'HIGH'][-3:]
        lows = [p for p in latest.pivots if p.side == 'LOW'][-3:]
        for level, side, sign, pivots in (('high', 'long', 1, highs), ('low', 'short', -1, lows)):
            if pivots:
                pivot = pivots[-1]
                point['recent_' + level] = str(pivot.price)
                point[level + '_at'] = self.times[pivot.at][0]
                point[level + '_known_at'] = self.times[pivot.confirmed_at][1]
                distances = [sign * (p.price - bar.close) for p in pivots]
                ahead = [x for x in distances if x > 0]
                point['space_' + side] = str(min(ahead)) if ahead else None
        point.update(ready=True, trend=_direction(highs, lows))
        point['stage'] = _stage(point, flags['structure_direction'])


def analyze(rows):
    """Return one independent snapshot per input row, usable at its confirmed_at.

    Tape.rows[freq] inherits product/contract/frequency from its physical parent.
    Call once per such tape. Explicit identities on annotated rows also reset
    history on a change. An invalid row cuts all history, even within an epoch.
    Space is a positive price distance to the nearest of three confirmed levels
    ahead. None means no such level is known. No target is extrapolated.
    """
    result = []
    scope = segment = last = None
    for row in rows:
        point = _empty(row)
        result.append(point)
        at = AT(row['bar_end'])
        if at.utcoffset() is None or last is not None and last >= at:
            raise ValueError('SUBING_STRUCTURE_CLOCK')
        last = at
        if (row.get('completed') is not True or row.get('quality') != 'VERIFIED'
                or row.get('factor_ready') is not True or not row.get('source') or row.get('epoch') is None):
            point.update(break_status='INVALID', reason='EVIDENCE_GAP')
            segment = None
            continue
        known = AT(row['confirmed_at'])
        if known.utcoffset() is None or known < at:
            raise ValueError('SUBING_STRUCTURE_CLOCK')
        last = known
        contract = row.get('physical_contract', row.get('contract', 'TAPE'))
        if not contract or contract != row.get('contract', contract):
            raise ValueError('SUBING_STRUCTURE_CONTRACT')
        identity = row.get('product'), contract, row.get('frequency'), row['epoch']
        if segment is None or scope != identity:
            scope, segment = identity, _Segment(contract)
        segment.observe(point, row, at, known)
    return result
