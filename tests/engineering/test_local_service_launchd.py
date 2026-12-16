from __future__ import annotations

import os
from pathlib import Path
import plistlib
import shutil
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("web_concurrency", [None, "2", "8"])
def test_api_launcher_uses_one_snapshot_owner(tmp_path: Path, web_concurrency: str | None) -> None:
    repo = _copy_fixture(tmp_path / "repo")
    python = repo / "services/quant-api/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    python.chmod(0o700)
    runtime_env = tmp_path / "project.env"
    runtime_env.write_text("POSTGRES_PASSWORD=test-only\n", encoding="utf-8")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "GUIYI_PROJECT_ROOT": str(repo),
        "GUIYI_RUNTIME_ENV": str(runtime_env),
    }
    if web_concurrency is not None:
        env["WEB_CONCURRENCY"] = web_concurrency
    result = subprocess.run(
        [str(repo / "scripts/ops/macos/run-local-service.sh"), "api"],
        cwd=repo, env=env, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "-m", "uvicorn", "app.main:app", "--app-dir", str(repo / "services/quant-api"),
        "--host", "127.0.0.1", "--port", "8000", "--workers", "1", "--no-access-log",
    ]


def test_failed_second_market_label_boots_out_every_touched_service(
    tmp_path: Path,
) -> None:
    repo = _copy_fixture(tmp_path / "repo")
    _market_preflight_ready(repo)
    home, fake_bin = _fake_runtime(tmp_path)

    result = _run(
        repo,
        home,
        fake_bin,
        "--confirm-market-runtime",
        extra_env={"GUIYI_FAKE_FAIL_LIVE_ENABLE": "1"},
        check=False,
    )

    assert result.returncode == 1
    assert not (repo / ".run/market-runtime-enabled").exists()
    recorded = (home / "launchctl-calls.log").read_text().splitlines()
    failed_enable = next(
        index
        for index, call in enumerate(recorded)
        if call.startswith("enable ") and "com.guiyi.quant-live" in call
    )
    cleanup = recorded[failed_enable + 1 :]
    cleanup_bootouts = [call for call in cleanup if call.startswith("bootout ")]
    assert [call.rsplit("/", 1)[-1] for call in cleanup_bootouts] == [
        "com.guiyi.quant-live",
        "com.guiyi.quant-late-provider-recovery",
        "com.guiyi.quant-after-market",
    ]


def test_rendered_active_topology_has_no_retired_launcher(tmp_path):
    repo = _copy_fixture(tmp_path / "repo")
    home, fake_bin = _fake_runtime(tmp_path / "runtime")
    _run(repo, home, fake_bin, "--render-only")
    rendered = repo / ".run/launchd"
    assert not (rendered / "com.guiyi.quant-alert.plist").exists()
    for retired in ("reference-worker", "log-rotate", "home-projection"):
        assert not (rendered / f"com.guiyi.quant-{retired}.plist").exists()
    for service in ("api", "web"):
        values = plistlib.loads((rendered / f"com.guiyi.quant-{service}.plist").read_bytes())
        assert "GUIYI_ALERT_NOTIFICATION_CONFIG_PATH" not in values["EnvironmentVariables"]
    result = _run(repo, home, fake_bin, "--confirm-alert-runtime", check=False)
    assert result.returncode == 2
    assert not (home / "launchctl-calls.log").exists()


def _copy_fixture(destination: Path) -> Path:
    for relative in (
        "deploy/launchd",
        "scripts/ops/macos/install-local-services.sh",
        "scripts/ops/macos/run-local-service.sh",
    ):
        source = REPO_ROOT / relative
        target = destination / relative
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    return destination


def _market_preflight_ready(repo: Path) -> None:
    (repo / ".env").write_text("POSTGRES_PASSWORD=fixture-only\n", encoding="utf-8")
    python = repo / "services/quant-api/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' '{\"schema_version\":1,\"command\":\"runtime.market-promotion-preflight\",\"status\":\"passed\",\"reason\":\"non_trading_interval\",\"trading_day\":null,\"operational_count\":0,\"snapshot_count\":0}'\n",
        encoding="utf-8",
    )
    python.chmod(0o700)


def _fake_runtime(root: Path) -> tuple[Path, Path]:
    home = root / "home"
    fake_bin = root / "bin"
    fake_bin.mkdir(parents=True)
    launchctl = fake_bin / "launchctl"
    launchctl.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> "$HOME/launchctl-calls.log"\n'
        'state_dir="$HOME/fake-launchctl-state"\n'
        'mkdir -p "$state_dir"\n'
        'if [ "${1:-}" = "bootstrap" ]; then\n'
        '  label="${3##*/}"; label="${label%.plist}"; touch "$state_dir/$label"\n'
        'fi\n'
        'if [ "${1:-}" = "bootout" ]; then\n'
        '  label="${2##*/}"; rm -f "$state_dir/$label"; exit 0\n'
        'fi\n'
        'if [ "${1:-}" = "print" ] && [ "${2:-}" = "gui/$UID" ]; then echo "domain = gui/$UID"; exit 0; fi\n'
        'if [ "${1:-}" = "enable" ] && [ "${GUIYI_FAKE_FAIL_AFTER_MARKET_ENABLE:-0}" = "1" ]; then\n'
        '  case "$*" in *com.guiyi.quant-after-market*) exit 8 ;; esac\n'
        'fi\n'
        'if [ "${1:-}" = "enable" ] && [ "${GUIYI_FAKE_FAIL_LIVE_ENABLE:-0}" = "1" ]; then\n'
        '  case "$*" in *com.guiyi.quant-live*) exit 8 ;; esac\n'
        'fi\n'
        'case "${1:-}" in bootstrap|enable|kickstart) exit 0 ;; print) printf \'Could not find service "%s" in domain for user gui: %s\\n\' "${2##*/}" "$UID" >&2; exit 113 ;; bootout) exit 1 ;; *) exit 2 ;; esac\n',
        encoding="utf-8",
    )
    launchctl.chmod(0o755)
    git = fake_bin / "git"
    git.write_text(
        "#!/bin/sh\n"
        'if [ "${1:-}" = "-C" ] && [ "${3:-}" = "rev-parse" ] && [ "${4:-}" = "HEAD" ]; then\n'
        "  printf '1111111111111111111111111111111111111111\\n'\n"
        "  exit 0\n"
        "fi\n"
        "exit 2\n",
        encoding="utf-8",
    )
    git.chmod(0o755)
    return home, fake_bin


def _run(
    repo: Path,
    home: Path,
    fake_bin: Path,
    mode: str,
    *,
    extra_env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    _install_python_authority_fixture(repo)
    result = subprocess.run(
        [str(repo / "scripts/ops/macos/install-local-services.sh"), mode],
        cwd=repo,
        env={
            **os.environ,
            "HOME": str(home),
            "PATH": f"{fake_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "GUIYI_ALLOW_EXTERNAL_VOLUME_LAUNCHD": "1",
            **(extra_env or {}),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    if check:
        assert result.returncode == 0, result.stderr
    return result


def _install_python_authority_fixture(repo: Path) -> None:
    python = repo / "services/quant-api/.venv/bin/python"
    behavior = python.with_name("python-test-behavior")
    if behavior.exists():
        return
    python.parent.mkdir(parents=True, exist_ok=True)
    if python.exists():
        shutil.copy2(python, behavior)
    else:
        behavior.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
        behavior.chmod(0o700)
    python.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = -m ] && [ "$2" = app.market_data.after_market_history ]; then\n'
        '  if [ "$5" = --install ]; then\n'
        '    export GUIYI_MARKET_INSTALL_GUARD_FD=fixture\n'
        '    exec /bin/bash "$4/scripts/ops/macos/install-local-services.sh" --confirm-market-runtime\n'
        '  fi\n'
        '  [ "$5" != --verify-install-guard ] || exit 0\n'
        '  printf "%s\\n" "$*" >> "$HOME/history-retention-calls"\n'
        '  [ ! -f "$HOME/history-retention-blocked" ] || exit 1\n'
        '  exit 0\n'
        'fi\n'
        'if [ "$1" = -m ] && [ "$2" = app.market_data.runtime_status_authority ] '
        '&& [ "$3" = launchd-service-state ]; then\n'
        '  label="$4"\n'
        '  state_file="$HOME/authority-state/$label"\n'
        '  if [ -f "$state_file" ]; then state="$(/bin/cat "$state_file")"\n'
        '  elif [ -f "$HOME/fake-launchctl-state/$label" ]; then state=loaded\n'
        "  else state=absent\n"
        "  fi\n"
        '  case "$state" in loaded|absent) printf \'%s\\n\' "$state" ;; *) exit 1 ;; esac\n'
        "  exit 0\n"
        "fi\n"
        'exec "$(dirname "$0")/python-test-behavior" "$@"\n',
        encoding="utf-8",
    )
    python.chmod(0o700)
