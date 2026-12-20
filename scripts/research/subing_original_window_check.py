"""Bind a window to the loaded checkout and verify each predecessor before public rendering."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta
import importlib
import json
from pathlib import Path
import subprocess
import sys

from scripts.research import subing_original_window as w

LOCK = 'b2d94bc1f9b0105a400127e3d1bc184c64f0886ef9a825debab9887dc7807500'
DEVELOPMENT_LAST = '8caecb7723855a99a5419bb287f57ed014475eea1d298e02a700efbf41657a95'
SOURCE = '600ecc91471ae3257b6bf8ab55409c94014d7dbb'
RECHECK = 'e62c5b712000c09d6ef5408c814e99c9aa7b5d31'
BLIND_FIRST = 'cc0c91ffacc173fd5caef84c5c663ac0af688a5b6c864e5f63882b38b17a6fc1'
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
    tracked = set(w._git('ls-tree', '-r', '--name-only', RECHECK, '--', *sorted(paths)).splitlines())
    if paths != tracked or w._git('diff', '--name-only', RECHECK, '--', *sorted(paths)):
        raise ValueError('IMPORT_SOURCE_MISMATCH')
    return len(paths)


def _model(output):
    from guiyi_quant.subing_original_learned_entry import load_entry_model

    raw = (output / 'freeze.json').read_bytes()
    if w.seal.digest(raw) != LOCK:
        raise ValueError('PRECOMMIT_MISMATCH')
    original = json.loads(raw)
    sources = w._sources(RECHECK)
    # Verify both versions independently. Historical artifacts and their source list remain immutable.
    for name in (w.FILES[2], 'packages/quant-core/guiyi_quant/subing_original_learned_entry.py'):
        old = subprocess.check_output(['git', 'show', f'{SOURCE}:{name}'], cwd=w.ROOT)
        sources[name] = w.seal.digest(old)
    if original['commit'] != SOURCE or original['sources'] != sources:
        raise ValueError('FROZEN_IDENTITY_MISMATCH')
    return load_entry_model(original['model']), datetime.fromisoformat(original['frozen_at'])


def verify(lane, last, *, output=w.OUTPUT):
    model, stamp = _model(output)
    prior = LOCK
    stats = Counter()
    start, end = w.WINDOWS[lane]
    for i in range((end - start).days + 1):
        key = (start + timedelta(days=i)).isoformat()
        path = output / lane / f'{key}.json'
        raw = path.read_bytes()
        record = json.loads(raw)
        body = record['input']
        if (body['case'] != key or body['trading_day'] != key or body['protocol_sha256'] != w.PROTOCOL_SHA
                or record['input_sha256'] != w.seal.digest(w.seal.encoded(body)) or record['previous'] != prior
                or record['freeze_sha256'] != LOCK or record['lane'] != lane):
            raise ValueError('WINDOW_LINK_MISMATCH')
        prior = w.seal.digest(raw)
        current = datetime.fromisoformat(record['sealed_at'])
        if current <= stamp:
            raise ValueError('UNORDERED_SEALS')
        stamp = current
        status = body['status']
        if status == w.seal.HAS_CASE:
            predictions = w.predict(model, body)
            archived = record['forecasts']
            # Historical presentation contained a redundant intent field. Never forward it.
            archived['actual']['intent'] = None
            if predictions != archived or predictions['actual']['intent'] is not None:
                raise ValueError('RESEARCH_FORECAST_DIFFERENCE')
            if lane == 'blind':
                stats['SEALED'] += 1
                break
            status = record['forecasts']['actual']['status']
        elif status not in w.EMPTY or record['forecasts'] is not None:
            raise ValueError('WINDOW_EMPTY_MISMATCH')
        stats[status] += 1
    if last != prior:
        raise ValueError('WRONG_TERMINAL_DIGEST')
    return dict(stats)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('development', 'blind'))
    args = parser.parse_args()
    print('Verified imports', check_imports())
    print(verify(args.operation, DEVELOPMENT_LAST if args.operation == 'development' else BLIND_FIRST))
    print('Verified imports', check_imports())
