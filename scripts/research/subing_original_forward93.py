"""Point-in-time JM15 Original admission on one authenticated market completion."""

from bisect import bisect_left
from datetime import datetime
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256
import json
import re

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original_discipline import SessionProof
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import GeometryAnchor, _CONTRACTS
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from guiyi_quant.subing_original_risk23 import InstrumentDay
from scripts.research import subing_original_admission87 as admission


ROOT = admission.chain.ROOT
PLAN = '11b7000cc1809e624ab278d683248b577feb066d26e111323570bcb69e5d95df'
POLICY = 'subing_original93_one_completed_jm15_signal_v1'
LIBRARY = admission.LIBRARY
MARKET87 = '6e10c635faca0681a693dbaa7b2d9beb03c5746b0806e9ffc82ceb0c6d3344e3'
VALIDATION = '7102f03c1ef73763a7cc9008b10a3ed1192e45cee2de604b509ac11e3d5a946e'
TICK = admission.opening.TICK
FIELDS = ('product','physical_contract','frequency','trading_day','bar_end','confirmed_at',
          'source','height','direction','close','volume','ema','ema_slope')


def require(condition, reason):
    if not condition:
        raise ValueError('FORWARD93_' + reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-original-forward93.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(body).hexdigest()==PLAN,'PLAN')


def load_library() -> tuple[ReviewedGeometry, ...]:
    """Read back the exact immutable calibration library, in sealed member order."""
    return admission.distance.load_library(LIBRARY)


@lru_cache(maxsize=1)
def _sealed_members():
    library = load_library()
    require(len(library)==30,'LIBRARY_SIZE')
    return library


def _authenticate(library):
    require(type(library) is tuple and all(
        type(r) is ReviewedGeometry and type(r.anchor) is GeometryAnchor and type(r.anchor.market) is ShortFacts
        for r in library), 'LIBRARY_TYPE')
    canonical = _sealed_members()
    require(library==canonical,'LIBRARY_MEMBERS_OR_CLOCK')
    return canonical


def _at(value):
    clock = value if isinstance(value,datetime) else admission.AT(value)
    require(clock.utcoffset() is not None,'AWARE_CLOCK')
    return clock


def _source(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) is not None


def _sessions(instrument_day, contract, day, at):
    require(type(instrument_day) is InstrumentDay and instrument_day.contract==contract
            and instrument_day.sessions,'CALENDAR_CONTRACT')
    require(all(type(s) is SessionProof and s.trading_day==day for s in instrument_day.sessions), 'CALENDAR_DAY')
    visible = tuple(s for s in instrument_day.sessions if _at(s.start)<at)
    require(visible and all(_at(s.known_at)<=s.start<_at(s.end) and _source(s.source_identity) for s in visible)
            and all(a.end<=b.start for a,b in zip(visible,visible[1:]))
            and sum(s.start<at<=s.end for s in visible)==1,'CALENDAR_PREFIX')
    return visible


def _complete(row, fields):
    end, known = map(_at,(row['bar_end'],row['confirmed_at']))
    require(known==end+TICK and row['completed'] is True and row['quality']=='VERIFIED'
            and _source(row['source']) and
            all(row.get(k) is not None and D(str(row[k])).is_finite() for k in fields),'COMPLETED_FACTS')
    return end,known


def _upper(tape, sessions, day, at):
    usable = set()
    for f in ('30m','60m'):
        require(f in tape.rows and f in tape.ends,'UPPER_STREAM')
        stops = tuple(end for end in expected_intraday_ends(sessions,f) if end+TICK<at)
        first = bisect_left(tape.ends[f],sessions[0].start)
        last = bisect_left(tape.ends[f],at-TICK)
        elapsed = [row for row in tape.rows[f][first:last] if row['trading_day']==str(day)]
        require(tuple(_at(r['bar_end']) for r in elapsed)==stops,'UPPER_ENDPOINTS')
        for row in elapsed:
            _complete(row,('ema','close'))
        pair = tape.pair(f,at,earlier=True)
        if pair is None:
            continue
        prev,cur = pair
        old, old_known = _complete(prev,('ema','close'))
        end, known = _complete(cur,('ema','close'))
        require(old<=old_known<end<=known<at and
                (not stops or end==stops[-1]),'UPPER_CLOCK')
        usable.add(f)
    return usable


def admit(tape, cross, sessions, library) -> dict:
    """Return the exact admission87 row, with the actual volume and signal confirmation."""
    canonical = _authenticate(library)
    require(type(tape) is admission.TAPE and tape.product=='jm' and
            _CONTRACTS['jm'].fullmatch(tape.contract),'PHYSICAL_TAPE')
    require(all(k in cross for k in FIELDS),'REQUIRED_CROSS_FIELDS')
    cross = {key:cross[key] for key in FIELDS}
    require((cross['product'],cross['physical_contract'],cross['frequency'])==('jm',tape.contract,'15m')
            and cross['direction'] in ('LONG','SHORT') and _source(cross['source']),'PHYSICAL_CROSS')
    at,known = map(_at,(cross['bar_end'],cross['confirmed_at']))
    require(known==at+TICK,'SIGNAL_CLOCK')
    day = admission.DAY(cross['trading_day'])
    windows = _sessions(sessions,tape.contract,day,at)
    local = tape.pair('15m',at)
    require(local is not None,'LOCAL_PAIR')
    previous,current = local
    prev_end,prev_known = _complete(previous,('ema','dif','dea','close','volume'))
    end, confirmed = _complete(current,('ema','dif','dea','close','volume'))
    require(prev_end<=prev_known<end==at and confirmed==known and
            D(current['close'])>0 and D(previous['close'])>0 and
            min(D(current['volume']),D(previous['volume']))>=0,'LOCAL_CLOCK_OR_FACT')
    usable = _upper(tape,windows,day,at)
    proof = admission._signal(tape,cross,windows,canonical)
    row = admission._row(proof)
    if row['action'].startswith('OPEN_'):
        needed = {'30m','60m'} if row['side']=='LONG' else {'30m'}
        require(needed<=usable,'MISSING_UPPER_EVIDENCE')
    return row


def verify_historical(prepared):
    """Recompute each authorized development signal with both strict entry routes."""
    check_plan()
    old = admission.build(prepared)
    ex,physical,_ = prepared
    calendar = {(item.contract,item.sessions[0].trading_day):item for item in ex.calendar}
    reviews = load_library()
    rows = {}
    for contract,part in physical.items():
        tape = admission.TAPE(part.item)
        for cross in part.item['crossings']['15m']:
            at = _at(cross['bar_end'])
            day = admission.DAY(cross['trading_day'])
            require(ex.rank1_by_day[day]==contract and at not in rows,'HISTORICAL_OWNERSHIP')
            row = admit(tape,cross,calendar[contract,day],reviews)
            require(row==old[at],'ORIGINAL87_ROW')
            rows[at] = row
    ordered = dict(sorted(rows.items()))
    summary = admission.summary(ordered)
    require(summary['evidence']==MARKET87 and summary['n']==1379,'HISTORICAL_IDENTITY')
    validation = payload_hash((PLAN,POLICY,LIBRARY,summary))
    require(validation==VALIDATION,'VALIDATION_IDENTITY')
    return dict(protocol=PLAN,policy=POLICY,library=LIBRARY,market=summary,validation=validation)


if __name__ == '__main__':
    print(json.dumps(_wire(verify_historical(admission.chain.h.prepare(market_only=True))),sort_keys=True))
