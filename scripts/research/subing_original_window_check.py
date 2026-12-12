"""Bind a window to the loaded checkout and verify each predecessor before public rendering."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta
import importlib
import json
from pathlib import Path
import sys

from scripts.research import subing_original_window as w

LOCK = 'b2d94bc1f9b0105a400127e3d1bc184c64f0886ef9a825debab9887dc7807500'
DEVELOPMENT_LAST = '8caecb7723855a99a5419bb287f57ed014475eea1d298e02a700efbf41657a95'
SOURCE = '600ecc91471ae3257b6bf8ab55409c94014d7dbb'
ROOTS = {'app': 'services/quant-api', 'guiyi_quant': 'packages/quant-core', 'scripts': '.'}


def check_imports():
    for name in ('app.db.readonly', 'app.db.url', 'app.private_settings', 'app.market_data.market_data_service',
                 'app.market_data.research_inputs', 'app.market_data.aggregation',
                 'guiyi_quant.subing_original_learned_entry', 'scripts.research.subing_original_entry_study'):
        importlib.import_module(name)
    paths = set()
    for name, module in tuple(sys.modules.items()):
        package = name.partition('.')[0]
        file = getattr(module, '__file__', None)
        if not file or package not in ROOTS or name == __name__ or name.endswith('.subing_original_window_check'):
            continue
        path = Path(file).resolve()
        expected = w.ROOT / ROOTS[package] / name.replace('.', '/')
        if path not in {expected.with_suffix('.py'), expected / '__init__.py'}:
            raise ValueError('IMPORT_LOCATION_MISMATCH')
        paths.add(str(path.relative_to(w.ROOT)))
    tracked = set(w._git('ls-tree', '-r', '--name-only', SOURCE, '--', *sorted(paths)).splitlines())
    if paths != tracked or w._git('diff', '--name-only', SOURCE, '--', *sorted(paths)):
        raise ValueError('IMPORT_SOURCE_MISMATCH')
    return len(paths)


def verify(lane, last, *, output=w.OUTPUT):
    model = w.verified_model(output, LOCK)
    stamp = datetime.fromisoformat(json.loads((output / 'freeze.json').read_bytes())['frozen_at'])
    prior = LOCK
    stats = Counter()
    start, end = w.WINDOWS[lane]
    for i in range((end - start).days + 1):
        key = (start + timedelta(days=i)).isoformat()
        path = output / lane / f'{key}.json'
        raw = path.read_bytes()
        record = json.loads(raw)
        body, prior = w._record(path.parent, key, LOCK, model, prior, None)
        current = datetime.fromisoformat(record['sealed_at'])
        if current <= stamp or prior != w.seal.digest(raw):
            raise ValueError('UNORDERED_SEALS')
        stamp = current
        status = body['status']
        if status == w.seal.HAS_CASE:
            if lane == 'blind':
                stats['SEALED'] += 1
                break
            status = record['forecasts']['actual']['status']
        stats[status] += 1
    if last != prior:
        raise ValueError('WRONG_TERMINAL_DIGEST')
    return dict(stats)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('development', 'capture', 'blind'))
    parser.add_argument('--sha256')
    args = parser.parse_args()
    print('Verified imports', check_imports())
    if args.operation == 'capture':
        w.capture('blind', LOCK)
    else:
        print(verify(args.operation, DEVELOPMENT_LAST if args.operation == 'development' else args.sha256))
    print('Verified imports', check_imports())
