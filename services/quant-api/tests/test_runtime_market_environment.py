import json
from types import SimpleNamespace

import pytest

from app.runtime_market_environment import MARKET_PROJECT, service_python_command, verify_market_environments


def test_market_environment_selection_preserves_previous_roots_and_application(tmp_path):
    arguments = ("app.runtime_entry", "market-feed")
    api_python = str(tmp_path / "services/quant-api/.venv/bin/python")
    assert service_python_command(tmp_path, "market-feed", *arguments) == [api_python, "-m", *arguments]

    project = tmp_path / MARKET_PROJECT
    project.mkdir(parents=True)
    (project / "uv.lock").touch()
    assert service_python_command(tmp_path, "market-feed", *arguments) == [
        str(project / ".venv/bin/python"), "-IB", str(project / "launch.py"), *arguments,
    ]
    assert service_python_command(tmp_path, "api", "app.runtime_deployment", "port-service", "api") == [
        api_python, "-m", "app.runtime_deployment", "port-service", "api",
    ]


def test_scheduled_runtime_requires_environment_before_adoption(tmp_path):
    project = tmp_path / MARKET_PROJECT
    project.mkdir(parents=True)
    (project / "uv.lock").touch()
    binding = SimpleNamespace(root=str(tmp_path), commit="a" * 40, enabled=True, service="after-market")
    with pytest.raises(ValueError, match="MARKET_RELEASE_ENVIRONMENT_UNPROVEN"):
        verify_market_environments([binding])


def test_live_preparation_handoff_refuses_unresolved_attempt(tmp_path):
    from app.market_data.contract_preparation_runtime import preparation_handoff_digest

    path = tmp_path / "state.json"
    assert preparation_handoff_digest(path) is None
    status = {"status": "INFLIGHT", "attempts": 1}
    state = {"version": "contract_preparation_v1", "requests": {"test": {"units": {"1m": status}}},
             "budgets": {"test": {"requests": 1}}}
    path.write_text(json.dumps(state))
    path.chmod(0o600)
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_READBACK_REQUIRED"):
        preparation_handoff_digest(path)
    status["status"] = "READBACK_REQUIRED"
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_READBACK_REQUIRED"):
        preparation_handoff_digest(path)
    status["attempts"] = 0
    path.write_text(json.dumps(state))
    assert len(preparation_handoff_digest(path)) == 64
    status["status"] = "READY"
    path.write_text(json.dumps(state))
    assert len(preparation_handoff_digest(path)) == 64
