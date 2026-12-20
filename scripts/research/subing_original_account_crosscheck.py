"""Check the original signed journals, then replay their recorded inputs on today's account."""

from decimal import Decimal
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from scripts.research import subing_original_account_journal as journal

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / 'output/subing-original-account/version3'
COMMIT = '4fad518620c68960977b63f4bfb6b18bb90ea6cd'
EXPECTED = {
    'witness.json': '0fbaecc4dc0b848fcd773498094f99410d3e7cecff6064e2d8e9e0d21dd53afa',
    'restart-readback.json': '3f3107d1cde725450aa1a019812b9000d228db77dc3ac7bb685ef7fc64a28c4e',
    'settlement-shadow-readback.json': 'fe9d58d66c6f045760fa47a0410d5d98841afe27c7df189a77810ba07e2decde',
}


def _old_readback(directory):
    # Run restore unchanged on a temporary export. Never rebind an old journal to a newer code hash.
    packages = ('packages/quant-core', 'services/quant-api')
    export = subprocess.check_output([
        'git', '-c', 'core.fsmonitor=false', 'archive', COMMIT, 'packages/quant-core/guiyi_quant',
        'services/quant-api/app', 'scripts/research/subing_original_account_journal.py',
    ], cwd=ROOT)
    with TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(export), mode='r:') as archive:
            archive.extractall(tmp, filter='data')
        env = {'PYTHONPATH': os.pathsep.join(str(Path(tmp) / package) for package in packages)}
        result = Path(tmp) / 'recovered.json'
        subprocess.run([sys.executable, '-B', '-m', 'scripts.research.subing_original_account_journal',
                        '--witness', str(directory / 'witness.json'), '--output', str(result)],
                       cwd=tmp, env=env, check=True, stdout=subprocess.PIPE)
        if result.read_bytes() != (directory / 'restart-readback.json').read_bytes():
            raise ValueError('ORIGINAL_HISTORICAL_READBACK_CHANGED')


def _compare_current(descriptor, directory, out):
    identity = descriptor['identity']
    policy = journal.ResearchPolicy(**{
        name: tuple(value) if name == 'products' else int(value) if name == 'slippage_ticks' else Decimal(value)
        for name, value in identity['policy'].items()
    })
    run_id = identity['run_id']
    prefix = descriptor['prefix']
    account = journal.OriginalAccount(run_id, policy)
    journal._restore_part(account, directory, prefix, 1, journal.digest(identity))
    if journal.digest(journal.projection(account)) != descriptor['checkpoint_projection']:
        raise ValueError('NEW_CODE_CHECKPOINT_DIFFERENCE')
    resumed = journal.replay_account(run_id, policy, account.tape)
    for state in (account, resumed):
        journal._restore_part(state, directory, descriptor['suffix'], prefix['count'] + 1, prefix['tail'])
    batch = journal.replay_account(run_id, policy, account.tape)
    for state in (account, resumed, batch):
        if journal.digest(journal.projection(state)) != descriptor['final_projection']:
            raise ValueError('NEW_CODE_FINAL_DIFFERENCE')
    current = journal.persist(batch, out)
    if (current['checkpoint_projection'] != descriptor['checkpoint_projection']
            or current['final_projection'] != descriptor['final_projection']):
        raise ValueError('CURRENT_PERSIST_MISMATCH')
    return current, dict(run=run_id, inputs=len(batch.tape), fills=len(batch.fills),
                positions=len(batch.positions), pending=len(batch.pending_exits),
                final=descriptor['final_projection'])


def _marks(case, result, prices):
    day = result['date']
    openings = [f for f in case['fills'] if f['trading_day'] == day]
    cash = Decimal(case['policy']['initial_cash']) - sum(Decimal(f['fee']) for f in openings)
    legs = {row['contract']: row for row in result['legs']}
    if (result['run_id'] != case['run_id'] or day != '2026-02-04' or len(legs) != len(openings)
            or set(legs) != {f['contract'] for f in openings} or len(legs) != len(result['legs'])
            or cash != Decimal(result['account_cash']) or cash != Decimal(case['daily'][day]['cash'])):
        raise ValueError('VALUATION_SCOPE')
    close, settled = cash, cash
    for fill in openings:
        leg = legs[fill['contract']]
        if (fill['side'], fill['action'], fill['quantity']) != ('LONG', 'OPEN', leg['qty']):
            raise ValueError('VALUATION_POSITION')
        basis = Decimal(fill['price'])
        scale = Decimal(leg['multiplier']) * fill['quantity']
        end, settlement = prices[fill['contract']]
        move, shadow = (end - basis) * scale, (settlement - basis) * scale
        if (end, settlement, move, shadow) != tuple(Decimal(leg[k]) for k in
                                                   ('close', 'settlement', 'close_upnl', 'settlement_upnl')):
            raise ValueError('VALUATION_LEG')
        close += move
        settled += shadow
    if (close != Decimal(case['daily'][day]['equity']) or close != Decimal(result['account_close_equity'])
            or close != Decimal(result['archive_close_equity'])
            or settled != Decimal(result['archive_settlement_equity_shadow'])):
        raise ValueError('VALUATION_TOTAL')
    return dict(run=case['run_id'], close=str(close), settlement_only=str(settled))


def _fresh_process(directory, descriptors):
    path = directory / 'descriptors.json'
    path.write_text(json.dumps(descriptors))
    command = (
        'import json,sys; from pathlib import Path; '
        'from scripts.research.subing_original_account_journal import restore; '
        'p=Path(sys.argv[1]); print(json.dumps([restore(d,p.parent) for d in json.loads(p.read_bytes())]))'
    )
    env = {'PYTHONPATH': os.pathsep.join(('.', 'services/quant-api', 'packages/quant-core'))}
    runs = json.loads(subprocess.check_output([sys.executable, '-B', '-c', command, str(path)], env=env, cwd=ROOT))
    if runs != json.loads((DIRECTORY / 'restart-readback.json').read_bytes())['runs']:
        raise ValueError('NEW_PROCESS_RESTART_DIFFERENCE')


def audit():
    for name, expected in EXPECTED.items():
        if sha256((DIRECTORY / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'INPUT_DRIFT {name}')
    _old_readback(DIRECTORY)
    witness = json.loads((DIRECTORY / 'witness.json').read_bytes())
    cases = [witness['case']['result'], *witness['all_15_explicit_requests'],
             witness['owner_confirmed_top']['result'],
             *(item for roll in witness['rollover'] for item in roll['runs'])]
    with TemporaryDirectory() as tmp:
        descriptors, runs = zip(*(_compare_current(case['journal'], DIRECTORY, Path(tmp)) for case in cases), strict=True)
        _fresh_process(Path(tmp), descriptors)
    if len({r['run'] for r in runs}) != 8:
        raise ValueError('ORIGINAL_RUN_COVERAGE')
    shadow = json.loads((DIRECTORY / 'settlement-shadow-readback.json').read_bytes())
    raw = (ROOT / 'output/newow-full-execution-inputs-20261202/native-daily-limits-settlement.json.gz').read_bytes()
    if sha256(raw).hexdigest() != shadow['archive_sha256']:
        raise ValueError('DAILY_PRICE_ARCHIVE')
    prices = {contract: (Decimal(str(end)), Decimal(str(settlement)))
              for contract, day, _, _, settlement, _, end in json.loads(gzip.decompress(raw))
              if str(day) in ('2026-02-04', '20260204')}
    marks = [_marks(case, result, prices) for case, result in
             zip(witness['all_15_explicit_requests'], shadow['runs'], strict=True)]
    return dict(historical_commit=COMMIT, historical_receipts=EXPECTED, current_code=journal._code_hashes(),
                valuations=marks, separate_process_restart=True,
                runs=runs, scope='RECORDED_REQUESTS_NOT_AUTONOMOUS_SIGNALS')


if __name__ == '__main__':
    print(json.dumps(audit(), indent=2))
