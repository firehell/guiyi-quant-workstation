"""Bind the historical holdout to the exact native rank, dated costs and MDS training prefix."""
from decimal import localcontext
from hashlib import sha256
import json

from app.backtest_center.codec import digest, encode
from scripts.research import subing_evolve_inputs as index, subing_relearn_hour as hour
from scripts.research.subing_course_market import check

INVENTORY = '60af9889676999914f81e8a738fc48bb65e7a6111689595c862f84a65dcdc330'
PRIOR = 'fa8a9503a1de646de42647c5e8f8f94096a5d5d9e263cbca0f69809b25ee924d'
LOCK = index.DATA / 'holdout.json'


def read(path):
    check(path.resolve() == path, 'HISTORY_PATH')
    return json.loads(path.read_bytes())


def freeze():
    from scripts.research.subing_dynamic_behavior import _physical
    check(digest(read(index.DATA / 'inventory.json')) == INVENTORY, 'INVENTORY')
    prior = read(hour.study.ROOT / ('study-' + PRIOR + '.json'))
    check(digest(prior) == PRIOR and prior['hour'] == hour.protocol(), 'PRIOR_STUDY')
    missing, manifests = {}, {}
    for p in index.PRODUCTS:
        rank, *_ = index.verified(p)
        path = index.DATA / 'inputs' / (p + '.json')
        if not path.exists():
            check(p == 'pk', 'HISTORY_NOT_PREPARED')
            gaps = index.daily_gaps(p)
            check(gaps and gaps[-1]['contract'] == 'PK2703' and gaps[-1]['continuous'] < 120, 'NEW_DATA')
            missing[p] = dict(status='DATA_INSUFFICIENT', reason='WARMUP_PK2703_1d', gaps=gaps)
            continue
        meta = manifests[p] = read(path)
        check(meta['rank'] == digest(rank) and set(meta['pins']) == {r['contract'] for r in rank}, 'FACTORS')
        for key, pin in meta['pins'].items():
            data = _physical(index.DATA, p, key, pin)
            check(all(s['owned_status'] == 'VERIFIED' for s in data['frequencies'].values()), 'OWNED')
    result = dict(inventory=INVENTORY, prior=PRIOR, protocol=index.protocol(), manifests=manifests,
                  missing=missing, pins=hour.pins(), audit=hour.study.old.audit_pins())
    index.market.seal(LOCK, encode(result).encode())
    print('HISTORY_READY', digest(result), sum(len(v['pins']) for v in manifests.values()), digest(hour.pins()))


def locked(pin):
    proof = read(LOCK)
    check(digest(proof) == pin and proof['inventory'] == digest(read(index.DATA / 'inventory.json')) == INVENTORY
          and proof['prior'] == PRIOR and proof['protocol'] == index.protocol()
          and proof['pins'] == hour.pins() and proof['audit'] == hour.study.old.audit_pins(), 'HISTORY_LOCK')
    return proof


def load(product, bundle, lock):
    from app.backtest_center.plus_inputs import NativeConfig, preflight
    from scripts.research.subing_v5_batch import attach
    rank, proof, snap, costs = index.verified(product)
    specs, segments = [], []
    for segment, raw in index.plan(proof):
        cfg = NativeConfig.from_effective(raw)
        check(cfg.product == product and cfg.signal_frequency == '15m' and cfg.commission_multiplier == 1
              and not cfg.minimum_order_size and cfg.execution_delay_minutes == 0, 'NATIVE_CONFIG')
        packet = preflight(cfg, bundle)
        files, profile = snap['data_files'], costs[cfg.contract]
        check(all(files[k] == v for k, v in packet.snapshot()['data_files'].items()) and
              files[cfg.contract + '.dated_cost_profile.json'] == profile['cost_artifact_sha256'], 'NATIVE_FILES')
        previous = index.forward.OUTPUT
        try:
            index.forward.OUTPUT = index.DATA
            terms = index.forward.terms(cfg, packet, profile)
        finally:
            index.forward.OUTPUT = previous
        check(sha256(terms.path.read_bytes()).hexdigest() == terms.artifact_sha256, 'COST_PIN')
        specs.append((cfg, packet, terms))
        segments.append(segment)
    meta = lock['manifests'][product]
    check(meta['rank'] == digest(rank), 'RANK')
    minutes, _, physical, _ = attach(product, meta, specs, rank, directory=index.DATA, expected_days=index.DAYS)
    check({k: part.identity for k, part in physical.items()} == meta['pins'], 'PHYSICAL')
    return specs, segments, rank, minutes, physical


if __name__ == '__main__':
    with localcontext() as ctx:
        ctx.prec = 28
        freeze()
