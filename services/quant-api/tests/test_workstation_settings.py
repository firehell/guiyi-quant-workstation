import json
import os

import pytest

from app.api import workstation_settings as config
from app.runtime_bindings import CONTRACTS, ServiceBinding


def write(path, value):
    path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return path


def plus():
    return {**{k: "/configured/" + k for k in config.PLUS_PATHS}, "RQSDK_LICENSE": "private-placeholder"}


def test_api_profile_only_composes_for_exact_supervised_owner(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    home = tmp_path / "private"
    source = write(home / "plus", plus())
    key = config.install(source, home)
    assert config.install(source, home) == key
    monkeypatch.setattr(config, "runtime_directory", lambda: home)
    monkeypatch.delenv("GUIYI_RUNTIME_HANDOVER_ENABLED", raising=False)
    assert config.configured_environment() == {}
    binding = service("api", tmp_path)
    monkeypatch.setattr(config, "resolve_service_binding", lambda _: binding)
    monkeypatch.setenv("GUIYI_RUNTIME_HANDOVER_ENABLED", "1")
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    for k, v in {"GUIYI_PROJECT_ROOT": str(tmp_path), "GUIYI_RUNTIME_GENERATION": "1",
                 "GUIYI_RUNTIME_TAG": binding.tag, "GUIYI_RUNTIME_COMMIT": binding.commit}.items():
        monkeypatch.setenv(k, v)
    for k in config.PLUS:
        monkeypatch.delenv(k, raising=False)
    assert config.configured_environment() == plus()
    monkeypatch.setenv("RQSDK_LICENSE", "conflict")
    with pytest.raises(ValueError, match="ENV_CONFLICT"):
        config.configured_environment()
    monkeypatch.setenv("GUIYI_RUNTIME_GENERATION", "2")
    with pytest.raises(ValueError, match="OWNER_MISMATCH"):
        config.configured_environment()
    reader = {config.READER: "reader-placeholder"}
    assert config.install(write(home / "reader", reader), home) != key
    assert config.profile(home / config.PROFILE)[0] == plus() | reader
    with pytest.raises(ValueError, match="PROFILE_CONFLICT"):
        config.install(write(home / "reader", {config.READER: "changed"}), home)
    assert config.profile(home / config.PROFILE)[0] == plus() | reader


def test_profile_rejects_untrusted_or_extra_settings(tmp_path):
    tmp_path = tmp_path.resolve()
    p = write(tmp_path / "input", {"PATH": "/tmp"})
    for value in ({"PATH": "/tmp"}, {"RQSDK_LICENSE": "a"}, plus() | {"GUIYI_BACKTEST_PLUS_PYTHON": "relative"}):
        write(p, value)
        with pytest.raises(ValueError, match="PROFILE_INVALID"):
            config.profile(p)
    write(p, plus()).chmod(0o644)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.profile(p)
    link = p.with_name("link")
    link.symlink_to(p)
    p.chmod(0o600)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.profile(link)
    link.unlink()
    os.link(p, link)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.profile(p)


def service(name, root):
    return ServiceBinding(name, str(root), "v1.0.0", "a" * 40, 1, True, dict.fromkeys(CONTRACTS, "0" * 64))
