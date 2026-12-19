"""Read-only release worktree retention proof; this module never deletes a tree."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import stat
from typing import Any

from app.market_release_identity import valid_release_tag
from app.runtime_bindings import SERVICES, RuntimeBindingError, _git, market_start_preimage, read_bindings, verify_release


class RetentionError(ValueError):
    pass


MARKET_TARGET_REDIS_LABEL = "com.guiyi.quant-market-target-redis"
MARKET_MINUTE_REDIS_LABEL = "com.guiyi.quant-market-minute-redis"
SIMULATION_OBSERVER_LABEL = "com.guiyi.quant-simulation-observer"
MARKET_REDIS_DIRECTORIES = {
    MARKET_TARGET_REDIS_LABEL: "market-tick-redis",
    MARKET_MINUTE_REDIS_LABEL: "market-minute-redis",
}
SIMNOW_JM_SHARED_LABEL = "com.guiyi.quant-simnow-jm-shared"
HTDY_FORWARD_LABEL = "com.guiyi.quant-htdy-local-forward"
SHARED_FORWARD_LABEL = "com.guiyi.quant-shared-local-forward"
_FORWARD_LABELS = {HTDY_FORWARD_LABEL, SHARED_FORWARD_LABEL}
STANDALONE_LABELS = {*MARKET_REDIS_DIRECTORIES, SIMULATION_OBSERVER_LABEL, SIMNOW_JM_SHARED_LABEL, *_FORWARD_LABELS}
_DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
_FORWARD_PATH = _DEFAULT_PATH + ":/opt/homebrew/bin"
_LAUNCHD_ENV_KEYS = {"PATH", "SSH_AUTH_SOCK", "OSLogRateLimit", "XPC_SERVICE_NAME"}


def _read_standalone_launchd(label: str, *, root: Path) -> str | None:
    """Read a recognized standalone owner or prove exact launchd absence."""
    from app.runtime_identity import command_result, read_command

    if label not in STANDALONE_LABELS:
        raise RetentionError("CLEANUP_LOADED_LABEL_UNSUPPORTED")
    domain = f"gui/{os.getuid()}"
    read_command(["/bin/launchctl", "print", domain], root=root)
    result = command_result(
        ["/bin/launchctl", "print", f"{domain}/{label}"],
        root=root,
        capture_stderr=True,
    )
    if result.returncode == 0:
        return result.stdout.strip()
    unavailable = result.stdout + result.stderr
    explicit_absence = (
        f'Could not find service "{label}" in domain for user gui: {os.getuid()}'
    )
    if result.returncode == 113 and unavailable in {
        explicit_absence,
        f"{explicit_absence}\n",
        f"Bad request.\n{explicit_absence}",
        f"Bad request.\n{explicit_absence}\n",
    }:
        return None
    raise RetentionError("CLEANUP_STANDALONE_DEFINITION_UNPROVEN")


def _standalone_loaded_paths(output, program, error):
    keys = ("working directory", "stdout path", "stderr path")
    paths = {}
    for key in (*keys, "program", "root directory"):
        values = re.findall(rf"^\t{key} = (.*)$", output, flags=re.M)
        if len(values) > 1 or key == "program" and values != [program] or key == "root directory" and values:
            raise RetentionError(error)
        if key in keys and values:
            paths[key] = values[0]
    return paths


def _standalone_loaded_definition(label, output):
    from app.runtime_identity import launchd_arguments, launchd_environments

    if output is None:
        return None
    error = ("CLEANUP_MARKET_REDIS_DEFINITION_UNPROVEN" if label in MARKET_REDIS_DIRECTORIES
             else "CLEANUP_SIMULATION_OBSERVER_DEFINITION_UNPROVEN")
    arguments = launchd_arguments(output)
    if not arguments:
        raise RetentionError(error)
    env = {}
    for block in launchd_environments(output):
        # This job declares its own PATH alongside launchd's default scope.
        if label in _FORWARD_LABELS and block == {"PATH": _DEFAULT_PATH}:
            continue
        if env.keys() & block.keys():
            raise RetentionError(error)
        env.update(block)
    if ("PATH" in env and env["PATH"] != (_FORWARD_PATH if label in _FORWARD_LABELS else _DEFAULT_PATH)
            or "XPC_SERVICE_NAME" in env and env["XPC_SERVICE_NAME"] != label):
        raise RetentionError(error)
    environment = {key: value for key, value in env.items() if key not in _LAUNCHD_ENV_KEYS}
    if label in _FORWARD_LABELS and "PATH" in env:
        environment["PATH"] = env["PATH"]
    return arguments, environment, _standalone_loaded_paths(output, arguments[0], error)


def _simulation_paths(label, arguments, directory, environment, home):
    """Verify native launch contracts without importing or running either account process."""
    error = "CLEANUP_SIMULATION_OBSERVER_DEFINITION_UNPROVEN"
    if not arguments or not isinstance(directory, str):
        raise RetentionError(error)
    root = Path(directory)
    python = Path(arguments[0])
    runtime = home / "Library/Application Support/GuiyiQuant"
    if label in _FORWARD_LABELS:
        shared = label == SHARED_FORWARD_LABEL
        account_dir = runtime / ("shared-forward" if shared else "htdy-forward")
        modules = (root, root / "services/quant-api", root / "packages/quant-core", root / "scripts/research")
        script = root / "scripts/research/htdy_forward.py"
        if (len(arguments) not in (5, 8) or tuple(arguments[1:5]) != ("-B", "-u", str(script), "shared-run" if shared else "run")
                or python.parts[-5:] != ("services", "quant-api", ".venv", "bin", "python")
                or len(arguments) == 8 and (not re.fullmatch("[0-9a-f]{32}", arguments[5])
                    or not all(re.fullmatch("[0-9a-f]{40}", value) for value in arguments[6:]))
                or environment != {"LANG": "en_US.UTF-8", "OPENBLAS_NUM_THREADS": "1", "PATH": _FORWARD_PATH,
                                   "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
                                   "PYTHONPATH": os.pathsep.join(map(str, modules))}):
            raise RetentionError("CLEANUP_HTDY_FORWARD_DEFINITION_UNPROVEN")
        return list(map(str, (python, script, *modules, account_dir / "accounts", account_dir / "terms")))
    sdk_root = runtime / "simulation-center-sdk"
    if not python.is_relative_to(sdk_root):
        raise RetentionError(error)
    sdk = python.relative_to(sdk_root).parts
    module_paths = (root / "services/quant-api", root / "packages/quant-core")
    if label == SIMNOW_JM_SHARED_LABEL:
        host = root / "services/newow-vnpy"
        if (len(arguments) != 6 or tuple(arguments[1:3]) != ("-B", "-u")
                or arguments[3] != str(host / "simnow_continuous.py")
                or arguments[4] != "--previous-code" or not re.fullmatch(r"[0-9a-f]{64}", arguments[5])):
            raise RetentionError(error)
        module_paths = (host, *module_paths, root, root / "services/quant-api/.venv/lib/python3.13/site-packages")
        dependencies = [arguments[3], host / "subing_simnow_host.py", runtime / "simnow-jm-shared-pilot",
                        runtime / "simulation-center-local/observer.json"]
    elif label == SIMULATION_OBSERVER_LABEL:
        if (len(arguments) != 10 or arguments[1] != "-B" or arguments[3] != "--observe"
                or tuple(arguments[4::2]) != ("--account-config", "--workdir", "--writer-dsn-file")
                or Path(arguments[2]) != root / "services/newow-vnpy/simulation_observer.py"):
            raise RetentionError(error)
        dependencies = [arguments[index] for index in (2, 5, 7, 9)]
    else:
        raise RetentionError(error)
    if (len(sdk) != 3 or sdk[1:] != ("bin", "python")
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-ctp-[0-9]+(?:\.[0-9]+){2,3}", sdk[0])
            or environment != {"PYTHONDONTWRITEBYTECODE": "1", "PYTHON_DOTENV_DISABLED": "1",
                               "PYTHONPATH": os.pathsep.join(map(str, module_paths))}):
        raise RetentionError(error)
    return [arguments[0], *map(str, dependencies), *map(str, module_paths)]

def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _references(value: str, root: Path) -> bool:
    # A conservative prefix match retains descendants and ambiguous shell quoting.
    return str(root) in value


class _SimNowReferences:
    """Only named SimNow configuration anchors; never load settings or Broker code."""
    PATH_FIELDS = frozenset({"project_root", "api_env", "sdk_python", "state_root",
        "state_project_root", "ordinary_takeover_permit", "deployment_connection_permit",
        "preparation_recovery_permit", "infrastructure_recovery_permit"})

    def __init__(self, roots, result):
        self.roots, self.result = roots, result
        self.snapshots = {}
        self.limits = {}
        self.absent = set()
        self.service_seen = False
        self.dependencies = {}
        self.infrastructure_permits = set()

    @staticmethod
    def snapshot(path, *, limit):
        from app.runtime_identity import file_snapshot, safe_directory
        if not path.is_absolute() or path != path.resolve(strict=True):
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_INVALID")
        with safe_directory(path.parent) as directory:
            info = os.fstat(directory)
            parent_identity = (info.st_dev, info.st_ino, info.st_mode, info.st_uid)
        info = path.lstat()
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_INVALID")
        raw, identity = file_snapshot(path, limit=limit)
        if identity != (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns):
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
        with safe_directory(path.parent) as directory:
            info = os.fstat(directory)
            if parent_identity != (info.st_dev, info.st_ino, info.st_mode, info.st_uid):
                raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
        return raw, identity, parent_identity

    def read(self, path, *, limit=64 * 1024 * 1024):
        path = Path(path)
        snapshot = self.snapshot(path, limit=limit)
        if path in self.snapshots and self.snapshots[path] != snapshot:
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
        self.snapshots[path] = snapshot
        self.limits[path] = min(limit, self.limits.get(path, limit))
        def unique(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise RetentionError("CLEANUP_SIMNOW_PRIVATE_INVALID")
                value[key] = item
            return value
        value = json.loads(snapshot[0], object_pairs_hook=unique)
        if not isinstance(value, dict):
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_INVALID")
        return value

    def pin(self, values, reason):
        for root in self.roots:
            if any(_references(value, root) for value in values):
                self.result[str(root)].append(reason)

    @staticmethod
    def dependency_snapshot(path):
        """Follow named aliases, recording link/entry identity but no directory timestamps."""
        def walk():
            current = Path(path.anchor)
            pending = list(reversed(path.parts[1:]))
            entries = []
            links = 0
            while pending:
                part = pending.pop()
                if part == ".":
                    continue
                if part == "..":
                    current = current.parent
                    continue
                entry = current / part
                try:
                    info = entry.lstat()
                except FileNotFoundError:
                    entries.append((str(entry), None))
                    current = entry
                    continue
                identity = (info.st_dev, info.st_ino, info.st_mode, info.st_uid)
                if stat.S_ISLNK(info.st_mode):
                    links += 1
                    if links > 40:
                        raise RetentionError("CLEANUP_SIMNOW_ALIAS_UNPROVEN")
                    target = os.readlink(entry)
                    entries.append((str(entry), (*identity, info.st_size, info.st_mtime_ns, info.st_ctime_ns, target)))
                    destination = Path(target)
                    if destination.is_absolute():
                        current = Path(destination.anchor)
                        pending.extend(reversed(destination.parts[1:]))
                    else:
                        pending.extend(reversed(destination.parts))
                else:
                    # Journals can change contents within state_root during this read-only scan.
                    entries.append((str(entry), identity))
                    current = entry
            return str(current), tuple(entries)
        try:
            before = walk()
            if before != walk() or before[0] != str(path.resolve(strict=False)):
                raise RetentionError("CLEANUP_SIMNOW_ALIAS_DRIFT")
            return before
        except RuntimeError:
            raise RetentionError("CLEANUP_SIMNOW_ALIAS_UNPROVEN") from None

    def config(self, path, reason):
        value = self.read(path, limit=1024 * 1024)
        required = {"schema", "account_id", "state_root", "project_root", "sdk_python", "api_env", "mode", "enabled"}
        schema = value.get("schema")
        if type(schema) is not int or schema not in (1, 2, 3):
            raise RetentionError("CLEANUP_SIMNOW_CONFIG_UNPROVEN")
        if schema in (2, 3):
            required.add("state_project_root")
        optional = {"account_profile", "account_takeover_pending", "ordinary_takeover_permit", "deployment_connection_permit", "account_recovery_hold", "preparation_recovery_permit", "infrastructure_recovery_permit"} if schema == 2 else set()
        if (not required <= value.keys() or value.keys() - (required | optional)
                or not isinstance(value["account_id"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["account_id"])
                or type(value["enabled"]) is not bool
                or type(value.get("account_recovery_hold", False)) is not bool
                or value["mode"] not in (("observe", "manage", "trade") if schema == 2 else ("observe", "manage"))
                or schema == 3 and (value["mode"] != "observe" or value["enabled"] is not False)):
            raise RetentionError("CLEANUP_SIMNOW_CONFIG_UNPROVEN")
        paths = []
        for key in self.PATH_FIELDS & value.keys():
            item = value[key]
            if not isinstance(item, str) or not item.startswith("/") or any(ord(c) < 32 for c in item):
                raise RetentionError("CLEANUP_SIMNOW_PRIVATE_INVALID")
            dependency = Path(item)
            if key == "infrastructure_recovery_permit" and os.path.lexists(dependency):
                self.infrastructure_permits.add(dependency)
            observed = self.dependency_snapshot(dependency)
            if dependency in self.dependencies and self.dependencies[dependency] != observed:
                raise RetentionError("CLEANUP_SIMNOW_ALIAS_DRIFT")
            self.dependencies[dependency] = observed
            paths.extend((item, observed[0], *(entry for entry, _identity in observed[1])))
        self.pin([str(path), *paths], reason)

    def candidate_plist(self, path, reason):
        """An uninstalled executable candidate still pins its code and config."""
        path = Path(path)
        snapshot = self.snapshot(path, limit=1024 * 1024)
        if path in self.snapshots and self.snapshots[path] != snapshot:
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
        self.snapshots[path], self.limits[path] = snapshot, 1024 * 1024
        try:
            value = plistlib.loads(snapshot[0])
            arguments = value["ProgramArguments"]
            directory = value["WorkingDirectory"]
            indices = [i for i, item in enumerate(arguments) if item == "--config"]
            allowed = {"Label", "ProgramArguments", "WorkingDirectory", "RunAtLoad", "KeepAlive",
                       "ThrottleInterval", "StandardOutPath", "StandardErrorPath"}
            if (set(value) - allowed or value.get("Label") != "com.guiyi.quant-simnow"
                or type(arguments) is not list or len(arguments) != 6
                or arguments[1] != "-I" or arguments[3] != "--config"
                or arguments[5] not in {"--trade", "--observe-only"}
                or "KeepAlive" in value and value["KeepAlive"] != {"SuccessfulExit": False}
                or any(type(item) is not str for item in arguments)
                or type(directory) is not str or not directory.startswith("/")
                or len(indices) != 1 or indices[0] + 1 >= len(arguments)
                or Path(arguments[indices[0] + 1]) != path.parent / "candidate.private.json"):
                raise ValueError
        except (KeyError, TypeError, ValueError, plistlib.InvalidFileException):
            raise RetentionError("CLEANUP_SIMNOW_CONFIG_UNPROVEN") from None
        self.config(Path(arguments[indices[0] + 1]), reason + ":config")
        values = [directory, *arguments]
        for key in ("StandardOutPath", "StandardErrorPath"):
            if key in value:
                item = value[key]
                if type(item) is not str or not item.startswith("/"):
                    raise RetentionError("CLEANUP_SIMNOW_CONFIG_UNPROVEN")
                values.append(item)
        for item in tuple(values):
            if not item.startswith("/"):
                continue
            dependency = Path(item)
            observed = self.dependency_snapshot(dependency)
            if dependency in self.dependencies and self.dependencies[dependency] != observed:
                raise RetentionError("CLEANUP_SIMNOW_ALIAS_DRIFT")
            self.dependencies[dependency] = observed
            values.extend((observed[0], *(entry for entry, identity in observed[1])))
        self.pin(values, reason)

    def arguments(self, arguments, label, source):
        if not re.fullmatch(r"com\.guiyi\.quant-simnow(?:-candidate-[0-9a-f]{32})?", label):
            return
        self.service_seen = True
        switches = [i for i, value in enumerate(arguments) if value.startswith("--config")]
        if (len(switches) != 1 or arguments[switches[0]] != "--config"
                or switches[0] + 1 >= len(arguments) or arguments[switches[0] + 1].startswith("-")):
            raise RetentionError("CLEANUP_SIMNOW_CONFIG_UNPROVEN")
        self.config(Path(arguments[switches[0] + 1]), f"{source}-config:{label}")

    def monitor(self, home):
        path = home / "Library/Application Support/GuiyiQuant/simnow-monitor.private.json"
        if os.path.lexists(path):
            self.config(path, "simnow-monitor")
        else:
            self.absent.add(path)
            # A SimNow service requires its stable monitoring identity anchor.
            if self.service_seen:
                raise RetentionError("CLEANUP_SIMNOW_MONITOR_UNPROVEN")

    def private_intents(self, home):
        """Bounded named evidence only; stable UNKNOWN/complete words never unpin."""
        if home is None:
            return set()
        base = Path(home) / "Library/Application Support/GuiyiQuant"
        if not base.exists():
            return set()
        pattern = re.compile(
            r"(?:simnow-(?:preparation-recovery|session-diagnostic)|feed-session-recovery)-[0-9]{8}"
            r"|simnow-stable-migration-candidate-v[0-9]+(?:\.[0-9]+){0,2}"
            r"|simnow-stable-migration-v[0-9]+(?:\.[0-9]+){0,2}-[0-9]{8}"
            r"|simnow-infrastructure-recovery-v[0-9]+(?:\.[0-9]+){0,2}(?:-start-continuation)?-[0-9]{8}")
        parents = []
        for number, path in enumerate(base.iterdir()):
            if number >= 4096:
                raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
            if pattern.fullmatch(path.name):
                parents.append(path)
                if len(parents) > 32:
                    raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
        result = set()
        examined = 0
        from app.runtime_identity import safe_directory
        for parent in parents:
            directories = [parent]
            resume = parent / "pre-native-resume"
            if os.path.lexists(resume):
                directories.append(resume)
            for directory in directories:
                if directory != directory.resolve(strict=True):
                    raise RetentionError("CLEANUP_SIMNOW_PRIVATE_INVALID")
                with safe_directory(directory):
                    pass
                observed = self.dependency_snapshot(directory)
                if directory in self.dependencies and self.dependencies[directory] != observed:
                    raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
                self.dependencies[directory] = observed
                for path in directory.iterdir():
                    examined += 1
                    if examined > 1024:
                        raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
                    if path.is_dir() and path != resume:
                        raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
                    if path.is_dir() and directory != parent:
                        raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
                    name = path.name
                    # Logs, compressed source copies and SQLite backups are not
                    # executable recovery authority. Config preimages are JSON.
                    if (name.endswith(".private.json") or name in {"state.json", "candidate.private.plist"}
                        or name.endswith((".run-claim", ".attempt-claim"))
                        or name in {"config.before", "failure.before"}
                        or name.startswith("candidate.private.json.") and name.endswith(".preimage")):
                        result.add(path)
        if len(result) > 1024:
            raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
        return result

    def intents(self, repo_root, *, home=None):
        """Inspect only operator SimNow switch artifacts at their documented paths."""
        locations = {repo_root}
        if os.path.lexists(repo_root / ".git"):
            common = Path(_git(repo_root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
            locations.add(common.resolve(strict=True).parent)
        def inventory():
            paths = set()
            for location in locations:
                for leaf in ("switch-intent.private.json", "ordinary-recovery-intent.private.json"):
                    paths.update((location / "output").glob(f"simnow*/{leaf}"))
            private_paths = self.private_intents(home)
            self.private_intent_paths = private_paths
            paths.update(private_paths)
            if len(paths) > 1024:
                raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
            return paths
        self.intent_inventory = inventory
        self.intent_paths = inventory()
        for path in sorted(self.intent_paths):
            if path in self.private_intent_paths:
                reason = f"simnow-private:{path.parent.name}:{path.name}"
                if path.name == "candidate.private.plist":
                    self.candidate_plist(path, reason)
                elif path.name in {"candidate.private.json", "config.before"} or path.name.endswith(".preimage"):
                    self.config(path, reason)
                else:
                    value = self.read(path)
                    self.pin([json.dumps(value, sort_keys=True, ensure_ascii=False)], reason)
                continue
            value = self.read(path)
            if self.closed_intent(path, value):
                continue
            # Preserve every named recovery path, including preimages and permits.
            self.pin([json.dumps(value, sort_keys=True, ensure_ascii=False)], f"simnow-recovery:{path.parent.name}:{path.name}")

    def closed_intent(self, path, value):
        """A terminal word alone is never proof. Unknown recovery schemas stay pinned."""
        if (value.get("schema") != "simnow_trade_switch_plan_v7" or value.get("stage") != "COMPLETE"
                or value.get("result") not in {"HOST_SWITCH_VERIFIED", "HOST_SWITCH_LATE_VERIFIED"}):
            return False
        plan_path = path.parent / "switch-plan.private.json"
        plan = self.read(plan_path)
        if (plan.get("schema") != value["schema"] or plan.get("plan_hash") != value.get("plan_hash")
                or _hash({key: item for key, item in plan.items() if key != "plan_hash"}) != plan.get("plan_hash")):
            raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
        snapshot = value.get("snapshot", {})
        original = plan.get("snapshot", {})
        pid, run_id = value.get("pid"), value.get("run_id")
        if (not isinstance(snapshot, dict) or not isinstance(original, dict)
                or not isinstance(snapshot.get("candidate"), dict) or not snapshot["candidate"]
                or snapshot.get("candidate") != original.get("candidate")
                or not isinstance(snapshot.get("host"), dict) or not snapshot["host"]
                or snapshot.get("host") != original.get("host")
                or type(pid) is not int or pid <= 1 or not isinstance(run_id, str) or not run_id
                or pid == snapshot["host"].get("pid") or run_id == snapshot["host"].get("run_id")):
            raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
        if value["result"] == "HOST_SWITCH_VERIFIED":
            candidate = snapshot["candidate"]
            identities = candidate.get("identities", {})
            preimage = snapshot.get("preimage")
            release = preimage.get("release") if isinstance(preimage, dict) else None
            original_preimage = original.get("preimage")
            frozen_release = original_preimage.get("release") if isinstance(original_preimage, dict) else None
            if (value.get("error") or value.get("native_recovery_complete") is not False
                    or type(plan.get("created_at")) not in (int, float)
                    or type(plan.get("expires_at")) not in (int, float)
                    or plan["expires_at"] - plan["created_at"] != 60
                    or plan.get("execution_permitted") is not False or plan.get("broker_io") is not False
                    or not isinstance(release, dict)
                    or release != frozen_release
                    or not isinstance(release.get("root"), str) or not release["root"].startswith("/")
                    or release.get("tag") != candidate.get("tag")
                    or release.get("commit") != candidate.get("commit")
                    or "root" in candidate and candidate["root"] != release["root"]
                    or not isinstance(candidate.get("tag"), str) or not valid_release_tag(candidate["tag"])
                    or not isinstance(candidate.get("commit"), str) or not re.fullmatch(r"[0-9a-f]{40}", candidate["commit"])
                    or any(candidate.get(key) is not True for key in ("annotated_exact", "clean", "sdk_check", "preflight_valid"))
                    or not isinstance(identities, dict)
                    or identities.get("release") != release
                    or identities.get("code") != candidate["commit"]
                    or any(not identities.get(key) for key in ("code", "sdk", "config", "plist", "old_config", "old_plist", "monitor"))):
                raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
            return True
        receipt_path = path.parent / "late-started-receipt.private.json"
        before_path = path.parent / "late-started-beforeimage.private.json"
        receipt, before = self.read(receipt_path), self.read(before_path)
        def sha(path):
            return hashlib.sha256(self.snapshots[path][0]).hexdigest()
        if (value.get("reconciliation_receipt") != {"path": str(receipt_path), "sha256": sha(receipt_path)}
                or value.get("initial_failure") != {"path": str(before_path), "sha256": sha(before_path)}
                or receipt.get("schema") != "simnow_late_started_reconciliation_v1"
                or receipt.get("original_intent_sha256") != sha(before_path)
                or receipt.get("original_plan_sha256") != sha(plan_path)
                or receipt.get("plan_hash") != plan["plan_hash"]
                or before.get("plan_hash") != plan["plan_hash"]
                or before.get("snapshot") != snapshot or receipt.get("target") != snapshot["candidate"]
                or receipt.get("runtime_restart") is not False):
            raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
        proofs = receipt.get("proofs")
        if not isinstance(proofs, list) or len(proofs) != 2:
            raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
        for proof in proofs:
            if (not isinstance(proof, dict) or proof.get("pid") != pid or proof.get("run_id") != run_id
                    or proof.get("mode") != "trade" or proof.get("opening_enabled") is not False
                    or any(proof.get(key) is not True for key in ("verified", "dual_locks_held_by_pid",
                        "config_bound", "monitor_bound", "account_takeover_pending"))):
                raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
        claim = self.read(path.parent / "late-started-reconciliation-claim.private.json")
        if claim != {"source_sha256": sha(before_path), "receipt_hash": _hash(receipt)}:
            raise RetentionError("CLEANUP_SIMNOW_CLOSURE_UNPROVEN")
        return True

    def verify(self):
        # Candidate/preimage configs are discovered after installed configs.
        # Validate only after every config has registered its existing permits.
        if not self.infrastructure_permits <= getattr(self, "private_intent_paths", set()):
            raise RetentionError("CLEANUP_SIMNOW_INTENTS_UNPROVEN")
        for path, expected in self.dependencies.items():
            if self.dependency_snapshot(path) != expected:
                raise RetentionError("CLEANUP_SIMNOW_ALIAS_DRIFT")
        for path, expected in self.snapshots.items():
            if self.snapshot(path, limit=self.limits[path]) != expected:
                raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
        if hasattr(self, "intent_inventory") and self.intent_inventory() != self.intent_paths:
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")
        if any(os.path.lexists(path) for path in self.absent):
            raise RetentionError("CLEANUP_SIMNOW_PRIVATE_DRIFT")


def build_cleanup_plan(roots: tuple[Path, ...], *, backend=None) -> dict[str, Any]:
    """Freeze exact deletion candidates, and fail closed on incomplete host evidence."""
    if not roots or len(set(roots)) != len(roots):
        raise RetentionError("CLEANUP_TARGETS_INVALID")
    for root in roots:
        if not isinstance(root, Path) or not root.is_absolute() or root != root.resolve(strict=True):
            raise RetentionError("CLEANUP_TARGETS_INVALID")
    backend = backend or RetentionBackend()
    identities = {}
    invalid = set()
    for root in roots:
        try:
            identities[str(root)] = backend.candidate_identity(root)
        except (OSError, ValueError, subprocess.SubprocessError):
            invalid.add(str(root))
    try:
        references = backend.references_by_root(roots)
        probe_unknown = False
    except (OSError, ValueError, subprocess.SubprocessError):
        references = {}
        probe_unknown = True
    targets = []
    for root in roots:
        key = str(root)
        reasons = sorted(set(references.get(key, [])))
        unknown = probe_unknown or key in invalid or key not in references
        targets.append({"root": key, "identity": identities.get(key),
            "status": "blocked" if unknown else "retained" if reasons else "eligible",
            "references": reasons, "error_code": "CLEANUP_EVIDENCE_UNAVAILABLE" if unknown else None})
    plan = {"schema_version": 1, "readonly": True, "dry_run": True, "targets": targets,
            "eligible_roots": [row["root"] for row in targets if row["status"] == "eligible"],
            "recovery": "git worktree removal only after an unchanged exact plan readback; never force"}
    plan["plan_sha256"] = _hash(plan)
    return plan


class RetentionBackend:
    def __init__(self, *, home: Path | None = None):
        self.home = Path.home() if home is None else home

    def candidate_identity(self, root: Path) -> dict[str, str]:
        # Both supported release layouts retain exact clean detached tag checks.
        from app.runtime_repository import shared_release_owner, repository_common_dir, verify_shared_release_identity
        clone = shared_release_owner(root)
        if (root / ".git").is_symlink() or (clone is None and not (root / ".git").is_file()):
            raise RetentionError("CLEANUP_MANAGED_WORKTREE_REQUIRED")
        from app.core.env import PROJECT_ROOT
        common = repository_common_dir(root)
        authorized_common = repository_common_dir(PROJECT_ROOT)
        if Path(common).resolve(strict=True) != Path(authorized_common).resolve(strict=True):
            raise RetentionError("CLEANUP_REPOSITORY_IDENTITY_INVALID")
        commit = _git(root, "rev-parse", "HEAD")
        tags = [tag for tag in _git(root, "tag", "--points-at", "HEAD").splitlines()
                if valid_release_tag(tag)]
        release_directory = root.parent.name if root.name == PROJECT_ROOT.name else root.name
        named = [tag for tag in tags if release_directory == "release-" + tag.replace("/", "-")]
        choices = named or tags
        if len(choices) != 1:
            raise RetentionError("CLEANUP_RELEASE_TAG_AMBIGUOUS")
        tag = choices[0]
        verify_release(root, tag, commit)
        if clone is not None:
            verify_shared_release_identity(root, tag, commit)
            if not named or _git(root, "branch", "--show-current"):
                raise RetentionError("CLEANUP_WORKTREE_IDENTITY_INVALID")
            return {"root": str(root), "commit": commit, "tag": tag}
        listed = _git(root, "worktree", "list", "--porcelain")
        blocks = [dict((line.partition(" ")[0], line.partition(" ")[2]) for line in block.splitlines())
                  for block in listed.split("\n\n") if block]
        matching = [item for item in blocks if item.get("worktree") == str(root)]
        if len(matching) != 1 or matching[0].get("HEAD") != commit or "detached" not in matching[0]:
            raise RetentionError("CLEANUP_WORKTREE_IDENTITY_INVALID")
        return {"root": str(root), "commit": commit, "tag": tag}

    def _command(self, arguments: list[str]) -> str:
        try:
            result = subprocess.run(arguments, capture_output=True, text=True, timeout=15, check=True)
            return result.stdout
        except (OSError, subprocess.SubprocessError):
            raise RetentionError("CLEANUP_PROBE_UNAVAILABLE") from None

    def _binding_inventory(self):
        try:
            return read_bindings(home=self.home), None
        except RuntimeBindingError:
            from app.core.env import PROJECT_ROOT
            from app.runtime_workstation_forward import WorkstationHost
            from app.workstation_port_release import RETIRED

            registry, digest, _ = market_start_preimage(home=self.home)
            if registry is None:
                raise
            missing = {name for name, binding in registry.services.items() if not os.path.lexists(binding.root)}
            if not missing or not missing <= RETIRED:
                raise
            present = registry.services.keys() - missing
            if read_bindings(home=self.home, services=present).services != {
                name: registry.services[name] for name in present
            }:
                raise RetentionError("CLEANUP_REGISTRY_DRIFT")
            host = WorkstationHost()
            if host.home != self.home:
                raise RetentionError("CLEANUP_REGISTRY_HOME_UNPROVEN")
            # The retired job may still be registered. This verifies its exact Git
            # contracts, installed definition, idle state and free owner lock.
            retired = host.evidence(registry, PROJECT_ROOT, peers_only=True, skip_names=present)
            return registry, (digest, retired)

    def references_by_root(self, roots: tuple[Path, ...]) -> dict[str, list[str]]:
        from app.runtime_identity import (
            SUBING_DEVELOPMENT_LABEL, SUBING_PAPER_LABEL,
            launchd_arguments as _arguments, launchd_environments as _environments,
            file_snapshot as _snapshot, read_launchd_service as _read_launchd_service,
        )
        result: dict[str, list[str]] = {str(root): [] for root in roots}
        simnow = _SimNowReferences(roots, result)
        inventory = self._binding_inventory()
        registry, _ = inventory
        redis_snapshots = {}
        standalone_plists = {}
        standalone_loaded = {}
        runtime = self.home / "Library/Application Support/GuiyiQuant"
        redis_binary = runtime / MARKET_REDIS_DIRECTORIES[MARKET_TARGET_REDIS_LABEL] / "redis-server"

        def redis_paths(label, arguments):
            redis_root = runtime / MARKET_REDIS_DIRECTORIES[label]
            redis_config = redis_root / "redis.conf"
            if tuple(arguments) != (str(redis_binary), str(redis_config)) or any(
                path != path.resolve(strict=True) or not path.is_file() for path in (redis_binary, redis_config)
            ):
                raise RetentionError("CLEANUP_MARKET_REDIS_CONFIG_UNPROVEN")
            snapshot = _snapshot(redis_config, private=True, limit=64 * 1024)
            if label in redis_snapshots and snapshot != redis_snapshots[label]:
                raise RetentionError("CLEANUP_MARKET_REDIS_CONFIG_DRIFT")
            redis_snapshots[label] = snapshot
            try:
                directives = [shlex.split(line, comments=True) for line in snapshot[0].decode().splitlines()]
            except ValueError:
                raise RetentionError("CLEANUP_MARKET_REDIS_CONFIG_UNPROVEN") from None
            active = [row for row in directives if row]
            allowed = {"appendfsync", "appendonly", "bind", "daemonize", "dir", "maxmemory-policy",
                       "port", "protected-mode", "requirepass"}
            dirs = [row for row in active if row[0].lower() == "dir"]
            if any(row[0].lower() not in allowed for row in active) or len(dirs) != 1 or len(dirs[0]) != 2:
                raise RetentionError("CLEANUP_MARKET_REDIS_CONFIG_UNPROVEN")
            data_root = Path(dirs[0][1])
            if (not data_root.is_relative_to(redis_root) or data_root != data_root.resolve(strict=True)
                    or not data_root.is_dir()):
                raise RetentionError("CLEANUP_MARKET_REDIS_CONFIG_UNPROVEN")
            return [*arguments, str(data_root)]

        def standalone_paths(paths, error):
            values = []
            for value in paths:
                if not isinstance(value, str) or any(ord(char) < 32 for char in value):
                    raise RetentionError(error)
                path = Path(value)
                if not path.is_absolute() or ".." in path.parts:
                    raise RetentionError(error)
                observed = simnow.dependency_snapshot(path)
                if path in simnow.dependencies and simnow.dependencies[path] != observed:
                    raise RetentionError(error)
                simnow.dependencies[path] = observed
                values.extend((value, observed[0], *(entry for entry, _ in observed[1])))
            return values

        if registry is not None:
            for service, binding in registry.services.items():
                if binding.root in result:
                    result[binding.root].append(f"binding:{service}")
        from app.api.workstation_settings import RESEARCH_MODEL_PATHS, RESEARCH_PROFILE, RESEARCH_WORKER_PATHS, profile

        research_path = self.home / "Library/Application Support/GuiyiQuant" / RESEARCH_PROFILE
        if os.path.lexists(research_path):
            try:
                research, research_digest = profile(research_path, research=True)
                for key in sorted(research.keys() & (RESEARCH_MODEL_PATHS | RESEARCH_WORKER_PATHS)):
                    value = Path(research[key])
                    resolved = value.resolve(strict=True)
                    for root in roots:
                        if _references(str(value), root) or _references(str(resolved), root):
                            result[str(root)].append(f"research:{key}")
                if profile(research_path, research=True)[1] != research_digest:
                    raise ValueError
            except (OSError, ValueError):
                raise RetentionError("CLEANUP_RESEARCH_PROFILE_UNPROVEN") from None
        directory = self.home / "Library/LaunchAgents"
        labels = set()
        if directory.exists():
            if directory != directory.resolve(strict=True):
                raise RetentionError("CLEANUP_PLIST_DIRECTORY_INVALID")
            for path in directory.glob("com.guiyi.quant-*.plist"):
                content, identity = _snapshot(path)
                try:
                    payload = plistlib.loads(content)
                    label = payload["Label"]
                    if label != path.stem:
                        raise ValueError
                    labels.add(label)
                    environment = payload.get("EnvironmentVariables", {})
                    if not isinstance(environment, dict):
                        raise ValueError
                    values = [payload.get("WorkingDirectory", ""), *(environment.get(key, "") for key in ("GUIYI_PROJECT_ROOT", "PYTHONPATH", "VIRTUAL_ENV"))]
                    arguments = payload.get("ProgramArguments", [])
                    if not isinstance(arguments, list) or any(not isinstance(value, str) for value in arguments):
                        raise ValueError
                    values.extend(arguments)
                    simnow.arguments(arguments, label, "plist")
                    if any(not isinstance(value, str) for value in values):
                        raise ValueError
                except (KeyError, TypeError, ValueError, plistlib.InvalidFileException):
                    raise RetentionError("CLEANUP_PLIST_UNAVAILABLE") from None
                if label in STANDALONE_LABELS:
                    standalone_plists[path] = (content, identity)
                    path_keys = {"WorkingDirectory", "StandardOutPath", "StandardErrorPath"}
                    known = path_keys | {"Label", "ProgramArguments", "Program", "KeepAlive", "RunAtLoad", "Umask"}
                    paths = [payload[key] for key in path_keys & payload.keys()]
                    if label in MARKET_REDIS_DIRECTORIES:
                        error = "CLEANUP_MARKET_REDIS_DEFINITION_UNPROVEN"
                        if set(payload) - known or payload.get("Program", str(redis_binary)) != str(redis_binary):
                            raise RetentionError(error)
                        paths.extend(redis_paths(label, arguments))
                    else:
                        error = "CLEANUP_SIMULATION_OBSERVER_DEFINITION_UNPROVEN"
                        if label in _FORWARD_LABELS:
                            known.add("ThrottleInterval")
                        if (not arguments or set(payload) - (known | {"ProcessType", "EnvironmentVariables"})
                                or payload.get("Program", arguments[0]) != arguments[0]):
                            raise RetentionError(error)
                        paths.extend(_simulation_paths(label, arguments, payload.get("WorkingDirectory"), environment, self.home))
                    values.extend(standalone_paths(paths, error))
                for root in roots:
                    if any(_references(value, root) for value in values):
                        result[str(root)].append(f"plist:{label}")
        # Inventory loaded labels as well as installed plists; stale candidate jobs are pins.
        output = self._command(["/bin/launchctl", "list"])
        for line in output.splitlines()[1:]:
            parts = line.split()
            if len(parts) != 3:
                raise RetentionError("CLEANUP_LOADED_INVENTORY_INVALID")
            if parts[2].startswith("com.guiyi.quant-"):
                labels.add(parts[2])
        valid_label = re.compile(r"com\.guiyi\.quant-(?:" + "|".join(re.escape(item) for item in (*SERVICES, "simnow", "tqkq-simulation")) + r")(?:-candidate-[0-9a-f]{32})?")
        for label in labels:
            if (label not in STANDALONE_LABELS and label not in (SUBING_DEVELOPMENT_LABEL, SUBING_PAPER_LABEL)
                    and not valid_label.fullmatch(label)):
                raise RetentionError("CLEANUP_LOADED_LABEL_UNSUPPORTED")
            observed = (_read_standalone_launchd(label, root=self.home) if label in STANDALONE_LABELS
                        else _read_launchd_service(label, root=self.home))
            if label in STANDALONE_LABELS:
                standalone_loaded[label] = _standalone_loaded_definition(label, observed)
            if observed is None:
                continue
            if label in STANDALONE_LABELS:
                arguments, env, paths = standalone_loaded[label]
                if label in MARKET_REDIS_DIRECTORIES:
                    error = "CLEANUP_MARKET_REDIS_DEFINITION_UNPROVEN"
                    if env:
                        raise RetentionError(error)
                    dependencies = redis_paths(label, arguments)
                else:
                    error = "CLEANUP_SIMULATION_OBSERVER_DEFINITION_UNPROVEN"
                    dependencies = _simulation_paths(label, arguments, paths.get("working directory"), env, self.home)
                values = standalone_paths([*dependencies, *paths.values()], error)
            else:
                values = list(_arguments(observed))
                simnow.arguments(values, label, "loaded")
                values.extend(environment.get(key, "") for environment in _environments(observed)
                              for key in ("GUIYI_PROJECT_ROOT", "PYTHONPATH", "VIRTUAL_ENV"))
                values.extend(re.findall(r"^\s*working directory = (.*)$", observed, flags=re.M))
            for root in roots:
                if any(_references(value, root) for value in values):
                    result[str(root)].append(f"loaded:{label}")
        simnow.monitor(self.home)
        # A configured TqKq worker pins its exact source even while stopped.
        # The account state and credentials never live under a release root.
        tq_path = self.home / "Library/Application Support/GuiyiQuant/tqkq-simulation/config.json"
        if os.path.lexists(tq_path):
            try:
                from guiyi_quant.tq_simulation.runtime import read_private
                tq = read_private(tq_path, limit=8192)
                if (set(tq) != {"schema", "provider", "account_id", "root", "commit", "tag"}
                        or tq["provider"] != "TQKQ" or tq["schema"] != 1
                        or not re.fullmatch(r"[0-9a-f]{64}", tq["account_id"])
                        or not re.fullmatch(r"[0-9a-f]{40}", tq["commit"])
                        or not re.fullmatch(r"v\d+\.\d+\.\d+", tq["tag"])
                        or Path(tq["root"]) != Path(tq["root"]).resolve(strict=True)):
                    raise ValueError
                for root in roots:
                    if _references(tq["root"], root):
                        result[str(root)].append("tqkq-private:configured-source")
            except Exception:
                raise RetentionError("CLEANUP_TQKQ_CONFIGURATION_UNPROVEN") from None
        # Unmanaged foreground commands may still hold code from a retired release.
        commands = self._command(["/bin/ps", "-ww", "-axo", "pid=,command="])
        for line in commands.splitlines():
            fields = line.strip().split(None, 1)
            if len(fields) != 2 or not fields[0].isdigit():
                raise RetentionError("CLEANUP_PROCESS_INVENTORY_INVALID")
            pid = int(fields[0])
            if pid == os.getpid():
                continue
            for root in roots:
                if _references(fields[1], root):
                    result[str(root)].append(f"process:{pid}")
        # A foreground Python process may use relative argv; its cwd is still a pin.
        cwd_inventory = self._command(["/usr/sbin/lsof", "-a", "-d", "cwd", "-F", "pn"])
        cwd_pid: int | None = None
        for line in cwd_inventory.splitlines():
            if line.startswith("p") and line[1:].isdigit():
                cwd_pid = int(line[1:])
            elif line == "fcwd" and cwd_pid is not None:
                continue
            elif line.startswith("n") and cwd_pid is not None:
                for root in roots:
                    if _references(line[1:], root):
                        result[str(root)].append(f"cwd:{cwd_pid}")
            else:
                raise RetentionError("CLEANUP_CWD_INVENTORY_INVALID")
        from app.core.env import PROJECT_ROOT
        simnow.intents(PROJECT_ROOT, home=self.home)
        simnow.verify()
        for label in redis_snapshots:
            redis_paths(label, (str(redis_binary), str(runtime / MARKET_REDIS_DIRECTORIES[label] / "redis.conf")))
        if any(_snapshot(path) != snapshot for path, snapshot in standalone_plists.items()):
            raise RetentionError("CLEANUP_STANDALONE_DEFINITION_DRIFT")
        if any(_standalone_loaded_definition(label, _read_standalone_launchd(label, root=self.home)) != definition
               for label, definition in standalone_loaded.items()):
            raise RetentionError("CLEANUP_STANDALONE_DEFINITION_DRIFT")
        if self._binding_inventory() != inventory:
            raise RetentionError("CLEANUP_REGISTRY_DRIFT")
        return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only exact release cleanup plan")
    parser.add_argument("command", choices=["cleanup-plan"])
    parser.add_argument("roots", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        payload = build_cleanup_plan(tuple(args.roots))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        print(json.dumps({"status": "blocked", "readonly": True,
                          "error_code": "CLEANUP_TARGETS_INVALID"}))
        return 1
    print(json.dumps(payload, sort_keys=True))
    return 1 if any(item["status"] == "blocked" for item in payload.get("targets", [])) else 0


if __name__ == "__main__":
    raise SystemExit(main())
