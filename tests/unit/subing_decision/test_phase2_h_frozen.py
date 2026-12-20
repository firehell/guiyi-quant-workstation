import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.market_data.research_inputs import ResearchInputError, payload_hash
from scripts.research import subing_phase2_h_frozen as runner


@pytest.fixture
def frozen(monkeypatch, tmp_path):
    code = {'native-engine': 'v3', 'native-factors': 'same'}
    archive = {'fees': 'historic-1'}
    freeze = dict(freeze_hash='frozen', execution_code=code, execution_input_hashes=archive,
                  training_execution_input_hashes={'fees': 'train-1'})
    path = tmp_path/'freeze.json'
    path.write_text(json.dumps(freeze), encoding='utf-8')
    monkeypatch.setattr(runner, 'verify_history_freeze', lambda value: value == freeze)
    monkeypatch.setattr(runner.native, 'code_identity', lambda: code)
    monkeypatch.setattr(runner, 'load_archive', lambda *args: SimpleNamespace(source_hashes=archive))
    return freeze, code, archive, path


def test_changed_native_dependency_refuses_before_source_load(monkeypatch, tmp_path, frozen):
    _, code, _, path = frozen
    monkeypatch.setattr(runner.native, 'code_identity', lambda: {**code, 'native-factors': 'drift'})

    def never_opened(*args):
        pytest.fail('a changed native dependency must be detected before loading term archives')

    monkeypatch.setattr(runner, 'load_archive', never_opened)
    output = tmp_path/'result.json'
    with pytest.raises(ResearchInputError, match='NATIVE_H_FROZEN_CODE_MISMATCH'):
        runner.run(freeze_path=path, output=output, window=runner.HISTORY)
    assert not output.exists()


def test_train_uses_separate_frozen_archive_and_does_not_run_on_mismatch(monkeypatch, tmp_path, frozen):
    freeze, _, archive, path = frozen
    runner.verify_native_archive(freeze, {'fees': 'train-1'}, window=runner.TRAIN)

    def never_run(*args, **kwargs):
        pytest.fail('archive drift must be detected before spawning native replay')

    monkeypatch.setattr(runner.subprocess, 'run', never_run)
    output = tmp_path/'result.json'
    with pytest.raises(ResearchInputError, match='NATIVE_H_FROZEN_ARCHIVE_MISMATCH'):
        runner.run(freeze_path=path, output=output, window=runner.TRAIN)
    assert not output.exists()


@pytest.mark.parametrize('drifts', (False, True))
def test_only_publish_the_verified_original_output(monkeypatch, tmp_path, frozen, drifts):
    freeze, code, archive, path = frozen
    from_child = dict(identity=runner.native.H_VERSION, window=list(map(str, runner.HISTORY)), freeze_hash='frozen',
                      code=code, archive={'fees': 'changed-midrun'} if drifts else archive,
                      results=[{'tier': 'baseline'}])
    from_child['result_hash'] = payload_hash(from_child)
    rendered = json.dumps(from_child, indent=2)+'\n'

    def child(command, *, check):
        assert check and command[3] == runner.native.__name__
        frozen_copy = Path(command[command.index('--history-freeze')+1])
        assert json.loads(frozen_copy.read_text()) == freeze
        Path(command[command.index('--output')+1]).write_text(rendered, encoding='utf-8')

    monkeypatch.setattr(runner.subprocess, 'run', child)
    output = tmp_path/'result.json'
    if drifts:
        with pytest.raises(ResearchInputError, match='NATIVE_H_RESULT_IDENTITY_MISMATCH'):
            runner.run(freeze_path=path, output=output, window=runner.HISTORY, tier='baseline')
        assert not output.exists()
    else:
        runner.run(freeze_path=path, output=output, window=runner.HISTORY, tier='baseline')
        assert output.read_text() == rendered
