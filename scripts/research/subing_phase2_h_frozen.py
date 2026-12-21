"""Run the frozen native SuBing H and publish only a verified local result."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from app.market_data.research_inputs import ResearchInputError, payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_phase2_native_h as native
from scripts.research.subing_phase2_replay import COST_TIERS
from scripts.research.subing_phase2_replay_inputs import load_archive
from scripts.research.subing_phase2_signal_study import HISTORY, ROOT, TRAIN, verify_history_freeze


def verify_native_dependencies(freeze, code, *, window):
    verify_history_freeze(freeze)
    if window not in (TRAIN, HISTORY):
        raise ResearchInputError('NATIVE_H_WINDOW_UNREGISTERED')
    if not code or code != {path: freeze['execution_code'].get(path) for path in code}:
        raise ResearchInputError('NATIVE_H_FROZEN_CODE_MISMATCH')


def verify_native_archive(freeze, archive, *, window):
    archive_key = 'execution_input_hashes' if window == HISTORY else 'training_execution_input_hashes'
    if not archive or archive != freeze.get(archive_key):
        raise ResearchInputError('NATIVE_H_FROZEN_ARCHIVE_MISMATCH')


def verify_native_result(result, freeze, code, archive, *, window, tier=None):
    expected_tiers = [cost.name for cost in COST_TIERS if tier is None or cost.name == tier]
    if (result.get('result_hash') != payload_hash({k: v for k, v in result.items() if k != 'result_hash'})
            or result.get('identity') != native.H_VERSION
            or result.get('window') != list(map(str, window))
            or result.get('freeze_hash') != (freeze['freeze_hash'] if window == HISTORY else None)
            or result.get('code') != code or result.get('archive') != archive
            or [row.get('tier') for row in result.get('results', ())] != expected_tiers):
        raise ResearchInputError('NATIVE_H_RESULT_IDENTITY_MISMATCH')


def run(*, freeze_path: Path, output: Path, window, tier=None):
    if output.exists() or output.is_symlink():
        raise ResearchInputError('NATIVE_H_RESULT_ALREADY_EXISTS')
    frozen_text = freeze_path.read_text(encoding='utf-8')
    freeze = json.loads(frozen_text)
    code = native.code_identity()
    verify_native_dependencies(freeze, code, window=window)
    archive = load_archive(ROOT/'output/newow-full-execution-inputs-20261202', TRADING_PRODUCTS, *window).source_hashes
    verify_native_archive(freeze, archive, window=window)
    with TemporaryDirectory(prefix='.subing-h-', dir=output.parent) as temporary:
        staged = Path(temporary)/'native-h.json'
        cmd = [sys.executable, '-B', '-m', native.__name__, '--output', str(staged)]
        if window == HISTORY:
            exact_freeze = Path(temporary)/'freeze.json'
            exact_freeze.write_text(frozen_text, encoding='utf-8')
            cmd.extend(('--history-freeze', str(exact_freeze)))
        if tier is not None:
            cmd.extend(('--tier', tier))
        subprocess.run(cmd, check=True)
        if native.code_identity() != code:
            raise ResearchInputError('NATIVE_H_FROZEN_CODE_MISMATCH')
        result = json.loads(staged.read_text(encoding='utf-8'))
        verify_native_result(result, freeze, code, archive, window=window, tier=tier)
        os.link(staged, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--freeze', required=True, type=Path)
    parser.add_argument('--window', required=True, choices=('train', 'historical'))
    parser.add_argument('--tier', choices=[tier.name for tier in COST_TIERS])
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        run(freeze_path=args.freeze, output=args.output, window=TRAIN if args.window == 'train' else HISTORY,
            tier=args.tier)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print('NATIVE_H_FROZEN_RUN_FAILED', getattr(exc, 'code', type(exc).__name__), flush=True)
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()
