"""Reconcile the original 75 price differences against the two independently refreshed feeds."""
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig

from app.backtest_center.codec import digest, encode
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_inputs import NativeConfig, preflight
from scripts.research.subing_v5_revision import BASE, REV, PRODUCTS, BUNDLE, VERIFIED, research_market
from scripts.research.subing_v5_universe import OUT, DAY, check, scope, seal, source

FIELDS = ('open','high','low','close','volume','open_interest','turnover')
LABELS = ('开盘价','最高价','最低价','收盘价','成交量','持仓量','成交额')


def read_market():
    from app.market_data.domain import BarFrequency
    from scripts.research.subing_adaptive_universe47 import phase2, payload_hash
    from zoneinfo import ZoneInfo

    with research_market() as market:
        for p in PRODUCTS:
            rank, *_ = source(p, scope()[p])
            segments = json.loads((REV/'inputs'/(p+'.json')).read_bytes())['pins']
            for key, pin in segments.items():
                days = {DAY(x['trading_day']) for x in rank if x['contract'] == key}
                result = market.query_contract_trading_days(phase2.ContractTradingDayQuery(
                    p, key, BarFrequency('1m'), min(days), max(days)))
                bars = [b for b in result.bars if b.trading_day in days]
                raw = gzip.decompress((REV/'segments'/(pin+'.gz')).read_bytes())
                prices = payload_hash([(b.bar_end,b.trading_day,b.open,b.high,b.low,b.close) for b in bars])
                check(sha256(raw).hexdigest() == pin and prices == json.loads(raw)['minute_prices'], 'MARKET_REVISION')
                data = [[b.bar_end.astimezone(ZoneInfo('Asia/Shanghai')).isoformat(), str(b.trading_day),
                         *[str(getattr(b, f)) for f in FIELDS]] for b in bars]
                seal(REV/'minutes'/(key+'.json.gz'),gzip.compress(encode(data).encode(),mtime=0))


def differences(old_market, old_plus, market, plus):
    check(len(old_market) == len(old_plus) == len(market) == len(plus) == len(FIELDS), 'MINUTE_FIELDS')
    check(market == plus, 'REFRESH_CONFLICT')
    for i, (a, b, c) in enumerate(zip(old_market, old_plus, market, strict=True)):
        if a == b == c:
            continue
        tag = '持仓量' if i == 5 else ('原有价差' if a != b else '扩查价差')
        yield tag, LABELS[i], a, b, c


def native_values(packet, at, day):
    minute = packet.minutes[datetime.fromisoformat(at)]
    check(str(minute.session.day) == day, 'TRADING_DAY')
    return tuple(Decimal(getattr(minute, f)) for f in FIELDS)


def audit():
    import hdf5plugin  # noqa: F401
    from app.market_data.research_inputs import payload_hash
    from datetime import timezone

    old_bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']).parent/'.guiyi-plus-previous'
    files, counts, detail, requests = {}, {}, [], {}
    with bundle_access(BUNDLE), bundle_access(old_bundle):
        for p in PRODUCTS:
            item = scope()[p]
            rank, proof, snapshot, _ = source(p, item)
            old_pins = json.loads((OUT/'inputs'/(p+'.json')).read_bytes())['pins']
            for leg in proof['rollover']['legs']:
                raw = leg['config']
                if raw['start'] > item['end']:
                    break
                cfg = NativeConfig.from_effective(dict(raw, end=min(item['end'],raw['end'])))
                k = cfg.contract
                old = preflight(cfg, old_bundle)
                new = preflight(cfg, BUNDLE)
                check(old.days == new.days and old.sessions == new.sessions, 'DAY_OR_SESSION_CHANGED')
                check(old.snapshot()['data_files'][k+'.h5'] == snapshot['data_files'][k+'.h5'], 'OLD_MINUTE_FILE')
                for name, h in new.snapshot()['data_files'].items():
                    check(files.setdefault(name, h) == h, 'BUNDLE_DRIFT')
                before = json.loads(gzip.decompress((BASE/(k+'.json.gz')).read_bytes()))
                rows = json.loads(gzip.decompress((REV/'minutes'/(k+'.json.gz')).read_bytes()))
                pin = old_pins[k]
                segment = gzip.decompress((OUT/'segments'/(pin+'.gz')).read_bytes())
                old_hash = payload_hash([(datetime.fromisoformat(t).astimezone(timezone.utc), DAY(d),
                                          *map(Decimal, values[:4])) for t,d,*values in before])
                check(sha256(segment).hexdigest() == pin and old_hash == json.loads(segment)['minute_prices'],
                      'OLD_MARKET_DIGEST')
                days = {x['trading_day'] for x in rank if x['contract']==k}
                expected = [m.end for m in new.minutes.values() if str(m.session.day) in days]
                for stamp, prior, row in zip(expected, before, rows, strict=True):
                    at, d, *values = row
                    check(prior[:2] == [at,d] and stamp == datetime.fromisoformat(at), 'ROW_ID')
                    old_market = tuple(map(Decimal,prior[2:]))
                    market = tuple(map(Decimal,values))
                    plus = native_values(new,at,d)
                    for tag, field, a, b, c in differences(old_market,native_values(old,at,d),market,plus):
                        if (k,d) not in requests:
                            requests[k,d] = json.loads((BASE/(k+'-'+d+'-rq.json')).read_bytes())
                        direct = tuple(map(Decimal,requests[k,d][at]))
                        check(direct == market, 'RQDATA_CONFLICT')
                        i = LABELS.index(field)
                        detail.append([tag,k,d,at,field,a,b,direct[i],c,plus[i]])
                counts[k] = len(rows)
                old.verify_unchanged()
                new.verify_unchanged()
                print(k, len(rows), flush=True)
    stats = Counter(r[0] for r in detail)
    check(stats == {'原有价差':75, '扩查价差':110, '持仓量':1} and sum(counts.values()) == 410160, 'TOTALS')
    doc = dict(native=files, counts=counts, market=sha256((REV/'published.json').read_bytes()).hexdigest(),
               factors={p:sha256((REV/'inputs'/(p+'.json')).read_bytes()).hexdigest() for p in PRODUCTS})
    check(digest(doc) == VERIFIED, 'UNREVIEWED_REVISION')
    seal(REV/'verified.json', encode(doc).encode())
    with (OUT/'V5-分钟差异复核.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['类别','实月','交易日','北京时间','字段','原行情中心','原回测中心',
                         '米筐直查','重建后行情中心','重建后回测中心'])
        writer.writerows(sorted(detail, key=lambda r:(r[0]!='原有价差',r[1],r[3])))
    print(stats, digest(doc))


if __name__ == '__main__':
    if '--native' not in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        read_market()
        values, _ = profile(runtime_directory()/PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe,[exe,'-B','-u',__file__,'--native'],
                  {**os.environ,**{k:values[k] for k in PLUS},'V5_API_LIB':sysconfig.get_path('purelib')})
    sys.path.append(os.environ['V5_API_LIB'])
    audit()
