"""Rebuild both research accounts from sealed market history in separate interpreters."""
from datetime import UTC, datetime
import json
import os
import subprocess
import sys

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_original_portfolio25 as portfolio
from scripts.research import subing_original_resume_state as state


# Three unsettled order states of the B13 historical replay, local timestamps.
CUTS = {
    datetime.fromisoformat('2026-02-03T21:15:00+08:00'): ('OPEN', 4, 0),
    datetime.fromisoformat('2026-02-03T21:45:00+08:00'): ('REDUCE', 1, 4),
    datetime.fromisoformat('2026-02-04T09:15:00+08:00'): ('CLEAR', 3, 3),
}


def _mark(stream):
    if stream.last_at is None or stream._failed or stream._classifier._failed:
        raise ValueError('RESTART26_PARTIAL')
    view = state.snapshot(stream.lanes, stream.tapes)
    classifier = stream._classifier
    # Only consumed classifier inputs. The frozen suffix is never part of the checkpoint.
    factors = state._native([state._series(k, v, stream.last_at) for k, v in sorted(classifier._states.items())])
    if (view['series'] != factors or len(factors) != 60 or stream.last_at != stream.lanes['strict'].book.last_at
            or stream._next != classifier._index or stream._next != stream.lanes['strict'].book.minute_count):
        raise ValueError('RESTART26_CURSOR')
    return dict(at=view['clock'], clocks=stream._next, state=payload_hash(view),
                signals=payload_hash(portfolio._wire(classifier._batches)),
                series=payload_hash(factors))


def _check_pending(stream, at):
    action, quantity, held = CUTS[at]
    strict, book = (stream.lanes[lane].book for lane in portfolio.LANES)
    pending = book.pending_opens if action == 'OPEN' else book.pending_exits
    order = pending.get('JM2605')
    if (strict.positions or strict.pending_opens or strict.pending_exits or strict.fills
            or order is None or len(book.pending_opens) + len(book.pending_exits) != 1
            or (order.quantity if action == 'OPEN' else order.remaining) != quantity
            or (action != 'OPEN' and order.action != action)
            or stream.lanes['conditional'].states['JM2605'].quantity != held):
        raise ValueError('RESTART26_PENDING')


def _run(*, through=None, resume=None):
    data = portfolio.inputs.load(expected_sha256=portfolio.inputs.MARKET_SHA)
    stream = portfolio.ReplayStream(data, until=through)
    marks = {}
    waiting = None
    checked = False
    while (at := stream.advance()) is not None:
        book = stream.lanes['conditional'].book
        if waiting:
            moment, before = waiting
            action, quantity, _ = CUTS[moment]
            if (len(book.fills) != before + 1 or book.fills[-1].fill_at != at or at <= moment
                    or (book.fills[-1].action, book.fills[-1].quantity) != (action, quantity)):
                raise ValueError('RESTART26_NEXT_RECEIPT')
            waiting = None
        if at in CUTS:
            _check_pending(stream, at)
            mark = _mark(stream)
            marks[mark['at']] = mark
            if resume is not None and resume['at'] == mark['at']:
                if resume != mark:
                    raise ValueError('RESTART26_RECONSTRUCTION')
                checked = True
            waiting = (at, len(book.fills))
    stream.finish()
    if resume is not None and not checked:
        raise ValueError('RESTART26_UNREACHED')
    if through is not None:
        if through != stream.last_at or through not in CUTS:
            raise ValueError('RESTART26_INVALID_CUT')
        return _mark(stream)
    if waiting or len(marks) != len(CUTS) or stream.signal_report['summary']['crosses'] != 83:
        raise ValueError('RESTART26_INCOMPLETE')
    return dict(marks=marks, terminal=_mark(stream),
                reports={k: payload_hash(portfolio._wire(lane.report())) for k, lane in stream.lanes.items()})


def _fresh(job, seed):
    result = subprocess.run(
        [sys.executable, '-B', '-m', 'scripts.research.subing_original_restart26', '--worker'],
        env=dict(os.environ, PYTHONHASHSEED=str(seed)),
        input=json.dumps(job), text=True, capture_output=True, check=False, timeout=300)
    if result.returncode:
        raise ValueError('RESTART26_CHILD_FAILED', result.stderr.strip().splitlines()[-1:])
    return json.loads(result.stdout)


def verify():
    baseline = _run()
    for i, cut in enumerate(CUTS, 1):
        prefix = _fresh({'until': cut.isoformat()}, 10 + i)
        if prefix != baseline['marks'][cut.astimezone(UTC).isoformat()]:
            raise ValueError('RESTART26_PREFIX_DIFFERENCE')
        if _fresh({'check': prefix}, 30 + i) != baseline:
            raise ValueError('RESTART26_SUFFIX_DIFFERENCE')
    return dict(market=portfolio.inputs.MARKET_SHA, restart_points=len(CUTS),
                verified=baseline, additional_accepted_items=[])


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        request = json.load(sys.stdin)
        until = datetime.fromisoformat(request['until']) if 'until' in request else None
        print(json.dumps(_run(through=until, resume=request.get('check')), sort_keys=True))
    else:
        print(json.dumps(verify(), sort_keys=True))
