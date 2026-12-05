#!/usr/bin/env python3
"""Purge exact legacy Reference files after the formal database purge is read back.

Use the same private directory and release/database arguments as
reference_retirement.py. Run plan with --db-plan-hash, then apply with the
printed --file-plan-hash as well. The plan and interruption record stay in
the private directory. No archive receipts, audit records or account files
are included. A partial apply can resume with the same plan hash.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess

import reference_retirement as retirement


HISTORICAL = re.compile(
    r"newow-historical-refresh-state(?:\.json(?:\.plans|\.recovery-[0-9a-f]{64}\.json(?:\.parts)?)?|\.lock)"
)
RB_FILES = {
    "canonical-compute-windows.json":
        "63340ea10e08dd2eb7da4cd379038da0352f62ece07d22fd6cd90e867f686276",
    "canonical-compute-progress-v2.json":
        "3906292ff1ad3568f2a300a08a3ae83c71602168dfca4ceef21b910467fb763e",
}
HTDY_ROOT = Path("/Volumes/扩展盘/guiyi-quant-workstation/.run")
HTDY_STORE = "htdy-snapshots"
MAX_LOCAL_PLAN_BYTES = 4 * 1024 * 1024
HEX = r"[0-9a-f]{64}"
HTDY_CHILD = re.compile(rf"(?:[a-z]{{1,4}}\.(?:lock)|[a-z]{{1,4}}-latest\.json|{HEX}\.json)")
require = retirement.require


@contextmanager
def directory(fd, name):
    child = os.open(name, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
    try:
        safety(os.fstat(child))
        yield child
    finally:
        os.close(child)


def safety(info):
    require(info.st_uid == os.getuid() and not info.st_mode & 0o022,
            "LOCAL_REFERENCE_ARTIFACT_UNSAFE")


def classify(group, parts, stream, checksum):
    name = parts[-1]
    if group == "market" and name in RB_FILES and len(parts) == 1:
        require(checksum == RB_FILES[name], "RB_SUBSCRIPTION_CHANGED")
    elif group == "htdy":
        require(len(parts) == 2 and HTDY_CHILD.fullmatch(name), "HTDY_SCOPE_CHANGED")
        if name.endswith(".lock"):
            require(os.fstat(stream.fileno()).st_size == 0, "HTDY_LOCK_CONTENT_CHANGED")
            return
        require(os.fstat(stream.fileno()).st_size <= 32 * 1024 * 1024,
                "HTDY_SNAPSHOT_TOO_LARGE")
        body = json.load(stream)
        if name.endswith("-latest.json"):
            require(set(body) == {"snapshot_id"} and re.fullmatch(HEX, body["snapshot_id"]),
                    "HTDY_POINTER_UNPROVEN")
            return
        payload = body["payload"]
        def htdy_digest(data):
            encoded = json.dumps(data, ensure_ascii=True, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False).encode()
            return sha256(encoded).hexdigest()
        require(set(body) == {"payload", "sha256"} and body["sha256"] == htdy_digest(payload)
                and payload["snapshot_id"] == name.removesuffix(".json")
                and payload["snapshot_id"] == htdy_digest({key: value for key, value in payload.items()
                                                         if key not in {"snapshot_id", "generated_at"}})
                and payload["source"] == "canonical" and payload["frequency"] == "60m"
                and payload["recording_mode"] == "historical_replay"
                and payload["schema_version"] == "htdy_historical_reference_v1"
                and payload["executable"] is False and payload["auto_order"] is False,
                "HTDY_SNAPSHOT_UNPROVEN")
    elif len(parts) > 1:
        require(Path(name).suffix in {".json", ".bin"}, "HISTORICAL_SCOPE_CHANGED")


def inventory(roots):
    result = []

    def walk(group, parent, name, parts):
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        safety(info)
        require(info.st_dev == os.fstat(parent).st_dev, "REFERENCE_ARTIFACT_MOUNT_BOUNDARY")
        row = {"group": group, "parts": list(parts), "inode": info.st_ino,
               "device": info.st_dev, "size": info.st_size, "mtime_ns": info.st_mtime_ns,
               "ctime_ns": info.st_ctime_ns, "sha256": None}
        if stat.S_ISDIR(info.st_mode):
            require(group != "htdy" or parts == (HTDY_STORE,), "HTDY_SCOPE_CHANGED")
            require(len(parts) > 1 or name == HTDY_STORE
                    or name.endswith((".plans", ".parts")), "UNEXPECTED_REFERENCE_DIRECTORY")
            with directory(parent, name) as child:
                require(os.fstat(child).st_ino == info.st_ino, "REFERENCE_ARTIFACT_CHANGED")
                for item in sorted(os.listdir(child)):
                    walk(group, child, item, (*parts, item))
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                    "LOCAL_REFERENCE_ARTIFACT_UNSAFE")
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                require(before == info, "REFERENCE_ARTIFACT_CHANGED")
                sha = file_digest(stream, "sha256").hexdigest()
                stream.seek(0)
                classify(group, parts, stream, sha)
                after = os.fstat(stream.fileno())
                require((after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                        == (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns),
                        "REFERENCE_ARTIFACT_CHANGED")
                row["sha256"] = sha
        result.append(row)

    for group, root in sorted(roots.items()):
        for name in sorted(os.listdir(root)):
            selected = name == HTDY_STORE if group == "htdy" else (
                HISTORICAL.fullmatch(name) or (group == "market" and name in RB_FILES))
            if selected:
                walk(group, root, name, (name,))
    return result


def remove(roots, observed):
    folders = {(row["group"], tuple(row["parts"])): row
               for row in observed if row["sha256"] is None}
    for row in sorted(observed, key=lambda item: len(item["parts"]), reverse=True):
        parts = row["parts"]
        with ExitStack() as parents:
            parent = roots[row["group"]]
            for depth, name in enumerate(parts[:-1], 1):
                parent = parents.enter_context(directory(parent, name))
                owner = folders[(row["group"], tuple(parts[:depth]))]
                inode = os.fstat(parent)
                require((inode.st_ino, inode.st_dev) == (owner["inode"], owner["device"]),
                        "REFERENCE_ARTIFACT_REPLACED")
            info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            safety(info)
            require((info.st_ino, info.st_dev) == (row["inode"], row["device"]),
                    "REFERENCE_ARTIFACT_REPLACED")
            if row["sha256"] is None:
                require(stat.S_ISDIR(info.st_mode), "REFERENCE_ARTIFACT_REPLACED")
                os.rmdir(parts[-1], dir_fd=parent)
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                        and (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                            == (row["size"], row["mtime_ns"], row["ctime_ns"]),
                        "REFERENCE_ARTIFACT_REPLACED")
                os.unlink(parts[-1], dir_fd=parent)
            os.fsync(parent)


def indexed(rows):
    # Directory size and timestamps change after partial apply.
    return {(row["group"], tuple(row["parts"])):
            {key: item for key, item in row.items() if key not in {"size", "mtime_ns", "ctime_ns"} or row["sha256"] is not None}
            for row in rows}


def main():
    from app.market_data.catalog import _MAINTENANCE_LOCK_KEY
    from app.runtime_handover import deployment_lock, runtime_directory
    from app.runtime_identity import read_command, safe_directory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "apply"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--release-root", type=Path, required=True)
    parser.add_argument("--release-tag", required=True)
    parser.add_argument("--release-commit", required=True)
    parser.add_argument("--docker-context", choices=("default", "desktop-linux"), required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--database-identity", required=True)
    parser.add_argument("--db-plan-hash", required=True)
    parser.add_argument("--file-plan-hash")
    parser.add_argument("--archive-product", default="ag")
    args = parser.parse_args()
    require(args.release_root == Path(__file__).resolve().parents[2]
            and re.fullmatch(HEX, args.container) and re.fullmatch(HEX, args.db_plan_hash)
            and re.fullmatch(r"guiyi_quant:[a-zA-Z0-9_]+:[0-9a-f]{64}", args.database_identity)
            and re.fullmatch(r"[a-z]{1,8}", args.archive_product)
            and (args.file_plan_hash is None if args.mode == "plan"
                 else re.fullmatch(HEX, args.file_plan_hash or "")), "EXACT_LOCAL_PLAN_REQUIRED")
    args.phase = "readback"
    args.plan_hash = args.db_plan_hash
    pg = retirement.Pg([retirement.DOCKER, "--context", args.docker_context], args.container)
    host = runtime_directory()
    paths = {"host": host, "market": host / "market-foundation", "htdy": HTDY_ROOT}
    def binding():
        return retirement.release_binding(args)

    def smoke(product):
        return retirement.indicator_smoke(product, args.release_tag)

    with deployment_lock(), retirement.private_directory(args.directory) as artifacts, ExitStack() as stack:
        roots = {name: stack.enter_context(safe_directory(path)) for name, path in paths.items()}
        running = read_command(["/bin/ps", "-ww", "-axo", "pid=,command="], root=args.release_root)
        require(not re.search(r"\bapp\.reference_trading\.htdy_snapshot_batch\b|\bguiyi\s+htdy\s+snapshot\b",
                              running), "UNMANAGED_REFERENCE_PROCESS_PRESENT")
        actual = retirement.execute(args, artifacts, pg, binding=binding,
                                    maintenance_key=_MAINTENANCE_LOCK_KEY, smoke=smoke)
        require(actual["status"] == "COMMITTED", "REFERENCE_DB_COMMIT_UNPROVEN")
        smoke(args.archive_product)
        observed = inventory(roots)
        plan = {"schema": 1, "db_plan_hash": args.db_plan_hash,
                "paths": {name: str(path) for name, path in paths.items()}, "rows": observed}
        if args.mode == "plan":
            require(len(retirement.encode(plan)) < MAX_LOCAL_PLAN_BYTES, "LOCAL_PLAN_TOO_LARGE")
            artifacts.write_json("local-files-plan.json", plan)
            print(json.dumps({"status": "DRY_RUN", "file_plan_hash": retirement.digest(plan),
                              "files": sum(row["sha256"] is not None for row in observed),
                              "bytes": sum(row["size"] for row in observed if row["sha256"] is not None)}))
            return

        with artifacts.open("local-files-plan.json", "rb") as file:
            raw = file.read(MAX_LOCAL_PLAN_BYTES + 1)
        require(len(raw) <= MAX_LOCAL_PLAN_BYTES, "LOCAL_PLAN_TOO_LARGE")
        expected = json.loads(raw)
        require(retirement.digest(expected) == args.file_plan_hash
                and {key: val for key, val in expected.items() if key != "rows"}
                    == {key: val for key, val in plan.items() if key != "rows"}, "LOCAL_PLAN_DRIFT")
        frozen = indexed(expected["rows"])
        actual = indexed(observed)
        claim = {"file_plan_hash": args.file_plan_hash}
        if artifacts.exists("local-files-intent.json"):
            require(artifacts.read_json("local-files-intent.json") == claim, "LOCAL_PLAN_DRIFT")
            require(all(frozen.get(path) == row for path, row in actual.items()), "LOCAL_PREIMAGE_DRIFT")
        else:
            require(actual == frozen, "LOCAL_PREIMAGE_DRIFT")
            artifacts.write_json("local-files-intent.json", claim)
        binding()
        remove(roots, observed)
        require(not inventory(roots), "LOCAL_REFERENCE_FILES_REMAIN")
        result = {"status": "LOCAL_REFERENCE_FILES_DISPOSED", **claim,
                  "indicators": smoke(args.archive_product)}
        if artifacts.exists("local-files-result.json"):
            require(artifacts.read_json("local-files-result.json").get("file_plan_hash")
                    == args.file_plan_hash, "LOCAL_PLAN_DRIFT")
        else:
            artifacts.write_json("local-files-result.json", result)
        print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except retirement.Blocked as error:
        raise SystemExit(str(error)) from None
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        raise SystemExit("LOCAL_REFERENCE_RETIREMENT_BLOCKED_CHECK_READBACK") from None
