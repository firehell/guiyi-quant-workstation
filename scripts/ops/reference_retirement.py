#!/usr/bin/env python3
"""One-time data purge for the retired Reference PostgreSQL tables.

Run using the deployed release's Python with its API on PYTHONPATH. Supply
the proven Docker context, full container ID, and database identity for every
phase. Use a dedicated owner-only evidence directory on disk with room for
the backup and free Docker disk capacity for the isolated restore.

Run plan, backup, apply, readback, then dispose. Every phase after plan
requires its printed plan hash. An interrupted apply requires readback before
retry. Dispose verifies the live indicator archive/query and removes only the
verified backup file. The plan and small verification records are retained.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4


TABLES = tuple("reference_" + name for name in sorted((
    "batches", "actions", "trades", "inbox_inputs", "marks", "inbox_deliveries",
    "capture_reconciliations", "revisions", "streams", "inbox_recovery_results",
    "activation_receipts",
)))
TARGETS = ", ".join(f"ONLY public.{name}" for name in TABLES)
TRUNCATE = f"TRUNCATE TABLE {TARGETS} CONTINUE IDENTITY RESTRICT;"
DOCKER = "/usr/local/bin/docker"
DUMP = "reference.tables.dump"
IDENTITY = """
SELECT current_database() || ':' || (SELECT version_num FROM public.alembic_version)
    || ':' || encode(sha256(convert_to(system_identifier::text, 'UTF8')), 'hex')
FROM pg_control_system();
"""
PREAMBLE = """
SET LOCAL search_path = pg_catalog;
SET LOCAL client_encoding = 'UTF8';
SET LOCAL TimeZone = 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';
SET LOCAL IntervalStyle = 'postgres';
SET LOCAL extra_float_digits = 3;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '4h';
SET LOCAL row_security = off;
"""


class Blocked(ValueError):
    """Safe operator-facing diagnostic."""


def require(condition, code):
    if not condition:
        raise Blocked(code)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


class Artifacts:
    def __init__(self, fd):
        self.fd = fd

    def open(self, name, mode):
        flags = os.O_NOFOLLOW | os.O_NONBLOCK
        flags |= os.O_WRONLY | os.O_CREAT | os.O_EXCL if mode == "wb" else os.O_RDONLY
        try:
            fd = os.open(name, flags, 0o600, dir_fd=self.fd)
        except OSError:
            raise Blocked("ARTIFACT_UNAVAILABLE") from None
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            os.close(fd)
            raise Blocked("ARTIFACT_UNSAFE")
        return os.fdopen(fd, mode)

    def exists(self, name):
        try:
            os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False

    def write_json(self, name, value):
        # Publish a complete immutable artifact, or leave the old one intact.
        temp = ".record-" + uuid4().hex
        with self.open(temp, "wb") as stream:
            stream.write(encode(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
        except FileExistsError:
            raise Blocked("ARTIFACT_ALREADY_EXISTS") from None
        finally:
            os.unlink(temp, dir_fd=self.fd)
            os.fsync(self.fd)

    def read_json(self, name):
        with self.open(name, "rb") as stream:
            raw = stream.read(2 * 1024 * 1024 + 1)
        require(len(raw) <= 2 * 1024 * 1024, "ARTIFACT_TOO_LARGE")
        return json.loads(raw)


@contextmanager
def private_directory(path):
    require(path.is_absolute() and path.resolve(strict=True) == path, "ARTIFACT_DIRECTORY_UNSAFE")
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        info = os.fstat(fd)
        require(stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid(),
                "ARTIFACT_DIRECTORY_UNSAFE")
        yield Artifacts(fd)
    finally:
        os.close(fd)


def command(argv, *, data=None, stdin=None, stdout=subprocess.PIPE, timeout=60):
    try:
        result = subprocess.run(argv, input=data, stdin=stdin, stdout=stdout,
                                stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        raise Blocked("COMMAND_UNAVAILABLE") from None
    require(result.returncode == 0, "COMMAND_FAILED")
    return result.stdout


class Pg:
    def __init__(self, docker, container, *, restore=False):
        self.container = container
        self.docker = docker
        self.base = docker + ["exec", "-i", container]
        self.database = "reference_retirement_isolated" if restore else "guiyi_quant"
        self.user = "-U postgres" if restore else '-U "$POSTGRES_USER"'
        self.psql = self.tool("psql -X -qAt -v ON_ERROR_STOP=1 -P pager=off")

    def tool(self, tool):
        return self.base + ["sh", "-c", f"exec {tool} {self.user} -d {self.database}"]

    @contextmanager
    def transaction(self, *, readonly=True):
        with subprocess.Popen(self.psql, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            def query(sql):
                marker = uuid4().hex.encode()
                proc.stdin.write(sql.encode() + b"\n\\echo " + marker + b"\n")
                proc.stdin.flush()
                lines = []
                for line in proc.stdout:
                    if line.rstrip(b"\n") == marker:
                        return [item.decode() for item in lines]
                    lines.append(line.rstrip(b"\n"))
                raise Blocked("POSTGRES_TRANSACTION_ENDED")

            try:
                begin = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;" if readonly else "BEGIN;"
                query(begin + PREAMBLE)
                yield query
                query("ROLLBACK;" if readonly else "COMMIT;")
            finally:
                proc.stdin.close()

    def copy_hash(self, table, columns):
        # The primary key gives COPY the same total ordering on both servers.
        order = ", ".join(quote_identifier(item) for item in columns)
        sql = ("BEGIN READ ONLY;" + PREAMBLE
               + f"COPY (SELECT * FROM ONLY public.{table} ORDER BY {order}) TO STDOUT; ROLLBACK;")
        checksum = sha256()
        lines = 0
        with subprocess.Popen(self.psql, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            proc.stdin.write(sql.encode() + b"\n")
            proc.stdin.close()
            while block := proc.stdout.read(1024 * 1024):
                lines += block.count(b"\n")  # PostgreSQL text COPY escapes embedded LF.
                checksum.update(block)
            require(proc.wait() == 0, "COPY_HASH_FAILED")
        return {"rows": lines, "sha256": checksum.hexdigest()}


def quote_identifier(name):
    return '"' + name.replace('"', '""') + '"'


def json_result(query, select):
    result, = query(f"SELECT COALESCE(jsonb_agg(to_jsonb(q) ORDER BY to_jsonb(q)), '[]') FROM ({select}) q;")
    return json.loads(result)


def schema_inventory(query, *, counts=True):
    names = ", ".join(f"'public.{name}'::regclass" for name in TABLES)
    reference_names = query("""
        SELECT relname FROM pg_class
        WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p', 'f')
          AND starts_with(relname, 'reference_')
        ORDER BY relname COLLATE "C";
    """)
    require(reference_names == list(TABLES), "TARGET_TABLE_SET_UNPROVEN")
    rels = json_result(query, f"""
        SELECT relname AS name, oid, relkind::text AS kind, relpersistence AS persistence,
            pg_relation_filenode(oid) AS node, relrowsecurity AS rls, pg_total_relation_size(oid) AS bytes
        FROM pg_class WHERE oid IN ({names})
    """)
    require(sorted(item["name"] for item in rels) == list(TABLES)
            and all(item["kind"] == "r" and item["node"] and not item["rls"]
                    and item["persistence"] == "p" for item in rels),
            "TARGET_TABLE_SET_UNPROVEN")
    triggers = json_result(query, f"""
        SELECT tgrelid::regclass::text AS tbl, tgname, tgtype, tgenabled,
            tgqual IS NULL AS unconditional, tgnargs, tgfoid::regprocedure::text AS fn,
            pg_get_triggerdef(t.oid) AS def, pg_get_functiondef(tgfoid) AS function_definition
        FROM pg_trigger t WHERE tgrelid IN ({names}) AND NOT tgisinternal
    """)
    permitted = {
        ("public.reference_inbox_inputs", "reference_inbox_immutable", "public.reference_inbox_guard()"),
        ("public.reference_inbox_deliveries", "reference_inbox_immutable", "public.reference_inbox_guard()"),
        ("public.reference_inbox_recovery_results", "reference_inbox_recovery_immutable",
         "public.reference_inbox_recovery_guard()"),
    }
    require(all((t["tbl"], t["tgname"], t["fn"]) in permitted and t["tgtype"] == 27
                and t["tgenabled"] == "O" and t["unconditional"] and t["tgnargs"] == 0
                for t in triggers), "TARGET_TRIGGER_UNPROVEN")
    external = json_result(query, f"""
        SELECT 'external_fk' AS kind, conname AS name FROM pg_constraint
          WHERE contype = 'f' AND ((conrelid IN ({names})) <> (confrelid IN ({names})))
        UNION ALL SELECT 'inheritance', inhrelid::regclass::text FROM pg_inherits
          WHERE inhrelid IN ({names}) OR inhparent IN ({names})
        UNION ALL SELECT 'publication', pubname FROM pg_publication
          WHERE puballtables OR oid IN (SELECT prpubid FROM pg_publication_rel WHERE prrelid IN ({names}))
             OR oid IN (SELECT pnpubid FROM pg_publication_namespace
                        WHERE pnnspid = 'public'::regnamespace)
        UNION ALL SELECT 'dependency', pg_describe_object(classid, objid, objsubid) FROM pg_depend
          WHERE refclassid = 'pg_class'::regclass AND refobjid IN ({names}) AND deptype = 'n'
            AND NOT (classid = 'pg_constraint'::regclass AND objid IN
                (SELECT oid FROM pg_constraint WHERE conrelid IN ({names})))
            AND NOT (classid = 'pg_trigger'::regclass AND objid IN
                (SELECT oid FROM pg_trigger WHERE tgrelid IN ({names})))
            AND NOT (classid = 'pg_class'::regclass AND objid IN
                (SELECT indexrelid FROM pg_index WHERE indrelid IN ({names})))
    """)
    require(not external, "TARGET_EXTERNAL_DEPENDENCY:" + ",".join(sorted({i["kind"] for i in external})))
    definitions = {
        "triggers": triggers,
        "columns": json_result(query, f"""
            SELECT attrelid::regclass::text AS tbl, attnum, attname,
                format_type(atttypid, atttypmod) AS typ, attnotnull, attidentity, attgenerated,
                CASE WHEN attcollation <> 0 THEN attcollation::regcollation::text END AS collation,
                pg_get_expr(adbin, adrelid) AS expr
            FROM pg_attribute LEFT JOIN pg_attrdef ON (adrelid, adnum) = (attrelid, attnum)
            WHERE attnum > 0 AND NOT attisdropped AND attrelid IN ({names})
        """),
        "constraints": json_result(query, f"""
            SELECT conrelid::regclass::text AS tbl, conname, convalidated,
                pg_get_constraintdef(oid) AS def FROM pg_constraint WHERE conrelid IN ({names})
        """),
        "indexes": json_result(query, f"""
            SELECT indrelid::regclass::text AS tbl, pg_get_indexdef(indexrelid) AS def,
                indisvalid, indisready FROM pg_index WHERE indrelid IN ({names})
        """),
        "primary_keys": json_result(query, f"""
            SELECT conrelid::regclass::text AS tbl,
                ARRAY(SELECT a.attname FROM unnest(conkey) WITH ORDINALITY k(num, ord)
                      JOIN pg_attribute a ON a.attrelid = conrelid AND a.attnum = k.num
                      ORDER BY k.ord) AS columns
            FROM pg_constraint WHERE contype = 'p' AND conrelid IN ({names})
        """),
    }
    require(len(definitions["primary_keys"]) == len(TABLES), "TARGET_PRIMARY_KEYS_UNPROVEN")
    result = {"definitions": definitions, "tables": sorted(rels, key=lambda item: item["name"])}
    if counts:
        selections = [f"SELECT '{name}', count(*) FROM ONLY public.{name}" for name in TABLES]
        row_counts = dict(row.split("|") for row in query(" UNION ALL ".join(selections) + ";"))
        for table in result["tables"]:
            table["rows"] = int(row_counts[table["name"]])
    return result


def outcome(before, observed):
    if before["definitions"] != observed["definitions"]:
        return "UNKNOWN"
    def stable(item):
        return item["name"], item["oid"], item["kind"], item["persistence"], item["rls"]

    if list(map(stable, before["tables"])) != list(map(stable, observed["tables"])):
        return "UNKNOWN"
    pairs = list(zip(before["tables"], observed["tables"], strict=True))
    if all((a["node"], a["rows"]) == (b["node"], b["rows"]) for a, b in pairs):
        return "PREIMAGE"
    if all(a["node"] != b["node"] and b["rows"] == 0 for a, b in pairs):
        return "COMMITTED"
    return "UNKNOWN"


def fingerprints(pg, inventory):
    keys = {item["tbl"].removeprefix("public."): item["columns"]
            for item in inventory["definitions"]["primary_keys"]}
    return {table: pg.copy_hash(table, keys[table]) for table in TABLES}


def file_sha(stream):
    stream.seek(0)
    result = sha256()
    while block := stream.read(1024 * 1024):
        result.update(block)
    stream.seek(0)
    return result.hexdigest()


@contextmanager
def isolated_restore(source):
    image = command(source.docker + ["inspect", "--type", "container", "--format",
                                     "{{.Image}}", source.container]).decode().strip()
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "POSTGRES_IMAGE_UNPROVEN")
    # The temporary PostgreSQL has no published port, network, or shared host mounts.
    name = "guiyi-reference-restore-" + uuid4().hex
    run = source.docker + ["run", "-d", "--rm", "--network", "none", "--name", name,
                           "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                           "-e", "POSTGRES_DB=reference_retirement_isolated", image]
    container = command(run).decode().strip()
    require(re.fullmatch(r"[0-9a-f]{64}", container) and container != source.container,
            "RESTORE_CONTAINER_UNPROVEN")
    pg = Pg(source.docker, container, restore=True)
    try:
        deadline = time.monotonic() + 90
        # The image runs a Unix-socket-only temporary server during initialization.
        # TCP readiness within the network-isolated container selects the final server.
        while subprocess.run(pg.base + ["pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres",
                                        "-d", pg.database], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, timeout=5).returncode:
            require(time.monotonic() < deadline, "RESTORE_POSTGRES_NOT_READY")
            time.sleep(1)
        yield pg
    finally:
        command(source.docker + ["stop", container], stdout=subprocess.DEVNULL, timeout=90)


def capture_backup(pg, artifacts, observed):
    selectors = " ".join(f"--table=public.{name}" for name in TABLES)
    expected = fingerprints(pg, observed)
    require(all(expected[item["name"]]["rows"] == item["rows"] for item in observed["tables"]),
            "SOURCE_COPY_COUNT_CHANGED")
    with artifacts.open(DUMP, "wb") as stream:
        command(pg.tool("pg_dump --format=custom --compress=1 --strict-names " + selectors),
                stdout=stream, timeout=4 * 60 * 60)
        stream.flush()
        os.fsync(stream.fileno())
    os.fsync(artifacts.fd)
    return expected


def rehearse_backup(pg, artifacts, observed, expected):
    with artifacts.open(DUMP, "rb") as stream:
        archive_sha = file_sha(stream)
        with isolated_restore(pg) as restore:
            # A table-selective dump includes its triggers but does not include
            # their functions. Recreate only the recorded immutable-row guards.
            functions = {item["function_definition"] for item in observed["definitions"]["triggers"]}
            if functions:
                with restore.transaction(readonly=False) as query:
                    for definition in sorted(functions):
                        query(definition + ";")
            command(restore.tool("pg_restore --exit-on-error --no-owner --no-privileges"),
                    stdin=stream, stdout=subprocess.DEVNULL, timeout=4 * 60 * 60)
            with restore.transaction() as query:
                require(query("SELECT current_database();") == [restore.database],
                        "RESTORE_DATABASE_UNPROVEN")
                after = schema_inventory(query)
                require(query("""
                    SELECT relname FROM pg_class
                    WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p', 'f')
                    ORDER BY relname COLLATE "C";
                """) == list(TABLES), "RESTORE_TABLE_SCOPE_UNPROVEN")
            require(after["definitions"] == observed["definitions"]
                    and fingerprints(restore, after) == expected, "ISOLATED_RESTORE_MISMATCH")
    return archive_sha


def verify_backup(artifacts, plan_hash):
    backup = artifacts.read_json("backup.json")
    require(backup.get("plan_hash") == plan_hash, "BACKUP_PLAN_HASH_MISMATCH")
    with artifacts.open(DUMP, "rb") as stream:
        require(file_sha(stream) == backup.get("archive_sha256"), "BACKUP_ARCHIVE_HASH_MISMATCH")
    return backup


def release_binding(args):
    from app.runtime_bindings import RETIRED_ALERT_SERVICE, read_bindings, verify_release
    from app.runtime_contracts import OPTIONAL_CONTINUOUS, SERVICES
    from app.runtime_deployment import assert_no_unknown_deployment
    from app.runtime_fault_recovery import CALENDARS
    from app.runtime_fault_recovery_host import FaultRecoveryHost
    from app.runtime_handover import owner_lock_available, read_service_state
    from app.runtime_identity import read_command

    assert_no_unknown_deployment()
    verify_release(args.release_root, args.release_tag, args.release_commit)
    registry = read_bindings()
    require(registry is not None and registry.services.keys() == SERVICES,
            "INDICATOR_RELEASE_COHORT_UNPROVEN")
    host = FaultRecoveryHost()
    result = {}
    active_labels = set()
    expected_plists = set()
    for service, binding in sorted(registry.services.items()):
        require((binding.enabled or service in OPTIONAL_CONTINUOUS)
                and (binding.root, binding.tag, binding.commit)
                == (str(args.release_root), args.release_tag, args.release_commit),
                "INDICATOR_RELEASE_BINDING_MISMATCH")
        path = host.path(binding)
        installed = host.bytes(path)
        payload = plistlib.loads(installed)
        host.verify_plist(binding, payload)
        require(payload.get("Disabled", False) is not binding.enabled, "INDICATOR_PLIST_ENABLE_DRIFT")
        pid = host.loaded(binding, allow_idle=service in CALENDARS or not binding.enabled)
        require(pid is not None or service in CALENDARS or not binding.enabled,
                "INDICATOR_RELEASE_NOT_LOADED")
        if service == "reference-worker":
            state = read_service_state(service)
            require(state is not None and state.get("phase") == "active"
                    and state.get("generation") == binding.generation
                    and state.get("pid") == int(pid)
                    and state.get("proof", {}).get("reference_retired") is True
                    and state["proof"].get("indicator_archive") in
                        {"waiting_archive", "calculating", "current", "partial"}
                    and not owner_lock_available(service), "INDICATOR_ONLY_WORKER_UNPROVEN")
            worker_pid = pid
        result[service] = {"tag": binding.tag, "commit": binding.commit, "root": binding.root,
                           "generation": binding.generation, "label": binding.label,
                           "enabled": binding.enabled,
                           "plist_sha256": sha256(installed).hexdigest()}
        expected_plists.add(binding.label)
        if binding.enabled:
            active_labels.add(binding.label)

    names = "|".join(sorted(SERVICES | {RETIRED_ALERT_SERVICE}))
    legacy_label = re.compile(rf"\bcom\.guiyi\.quant-(?:{names})(?:-candidate-[a-f0-9]{{32}})?(?=\s|$)")
    loaded = read_command(["/bin/launchctl", "print", f"gui/{os.getuid()}"], root=args.release_root)
    installed_labels = {path.stem for path in (host.home / "Library/LaunchAgents").glob("*.plist")
                        if legacy_label.fullmatch(path.stem)}
    require(set(legacy_label.findall(loaded)) == active_labels and installed_labels == expected_plists,
            "INDICATOR_RELEASE_LEGACY_JOB_PRESENT")

    processes = read_command(["/bin/ps", "-ww", "-axo", "pid=,command="], root=args.release_root)
    legacy_command = re.compile(
        r"\bapp\.reference_trading\.worker_entry\b|/scripts/(?:reference_|newow_formula_transition)"
        r"|run-local-service\.sh\s+reference-worker(?:\s|$)"
    )
    for line in processes.splitlines():
        pid, _, argv = line.strip().partition(" ")
        require(pid in {worker_pid, str(os.getpid())} or not legacy_command.search(argv),
                "UNMANAGED_REFERENCE_PROCESS_PRESENT")
    result["launcher_sha256"] = sha256(host.bytes(host.directory / "run-local-service.sh")).hexdigest()
    return result


def indicator_smoke(product, release_tag):
    opener = build_opener(ProxyHandler({}))
    base = "http://127.0.0.1:8000"

    def get(route, params=None):
        url = base + route + ("?" + urlencode(params) if params else "")
        with opener.open(url, timeout=90) as response:
            return json.load(response)

    health = get("/healthz")
    require(health.get("status") == "ok" and health.get("service") == "guiyi-quant-api"
            and health.get("version") == release_tag.removeprefix("v"), "INDICATOR_API_VERSION_MISMATCH")
    market = "/api/v1/market"
    retired = (
        "/api/v1/reference-trading/streams", "/api/v1/reference-trading/capabilities",
        f"{market}/{product}/reference-signals", f"{market}/{product}/htdy/reference",
        f"{market}/newow/strategy-detail", f"{market}/newow/historical-chart",
        f"{market}/newow/historical-snapshot",
    )
    for route in retired:
        try:
            get(route)
        except HTTPError as error:
            require(error.code == 404, "REFERENCE_ROUTE_PRESENT")
        else:
            raise Blocked("REFERENCE_ROUTE_PRESENT")

    params = {"product": product, "frequency": "1d"}
    archive = get(f"{market}/newow/archived-indicators", params)
    require(archive.get("status") == "ready" and isinstance(archive.get("pane_data"), dict)
            and len(archive["pane_data"]) == 4 and archive.get("trading_day")
            and archive.get("revision") and archive.get("receipt"), "INDICATOR_ARCHIVE_NOT_READY")
    current = get(f"{market}/newow/indicators", {**params, "trading_day": archive["trading_day"]})
    require(archive.get("cutoff") and current.get("cutoff") == archive["cutoff"]
            and current.get("trading_day") == archive["trading_day"]
            and current.get("revision") == archive["revision"]
            and current.get("pane_data") == archive["pane_data"], "INDICATOR_PANES_MISMATCH")
    return {"product": product, "frequency": "1d", "trading_day": archive["trading_day"],
            "cutoff": archive["cutoff"], "receipt": archive["receipt"],
            "revision": archive["revision"], "pane_sha256": digest(archive["pane_data"])}


def execute(args, artifacts, pg, *, binding, maintenance_key, smoke):
    runtime = binding()
    database = {"context": args.docker_context, "container": pg.container, "identity": args.database_identity}
    if args.phase != "plan":
        plan = artifacts.read_json("plan.json")
        plan_hash = digest(plan)
        require(plan_hash == args.plan_hash and plan.get("version") == 1, "PLAN_HASH_MISMATCH")
        require(plan["runtime"] == runtime and plan["database"] == database, "PLAN_BINDING_MISMATCH")
    verification = smoke(args.archive_product) if args.phase in {"apply", "dispose"} else None
    if args.phase == "backup":
        before = plan["inventory"]
        # Capture under exact table SHARE locks. An isolated restore can run
        # after releasing the source connection and without a Catalog lease.
        with pg.transaction(readonly=False) as query:
            require(query(IDENTITY) == [database["identity"]], "POSTGRES_IDENTITY_MISMATCH")
            query(f"LOCK TABLE {TARGETS} IN SHARE MODE;")
            require(outcome(before, schema_inventory(query)) == "PREIMAGE"
                    and binding() == runtime, "BACKUP_PREIMAGE_CHANGED")
            expected = capture_backup(pg, artifacts, before)
        archive_sha = rehearse_backup(pg, artifacts, before, expected)
        require(binding() == runtime, "INDICATOR_RUNTIME_CHANGED")
        artifacts.write_json("backup.json", {"plan_hash": plan_hash, "archive_sha256": archive_sha,
                                             "fingerprints": expected})
        return {"status": "ISOLATED_RESTORE_VERIFIED", "plan_hash": plan_hash, "archive_sha256": archive_sha}

    with pg.transaction() as query:
        require(query(IDENTITY) == [database["identity"]], "POSTGRES_IDENTITY_MISMATCH")
        query(f"LOCK TABLE {TARGETS} IN ACCESS SHARE MODE;")
        observed = schema_inventory(query)
        if args.phase == "plan":
            require(not artifacts.exists(DUMP), "BACKUP_ALREADY_EXISTS")
            plan = {"version": 1, "runtime": runtime, "database": database, "inventory": observed}
            artifacts.write_json("plan.json", plan)
            return {"status": "DRY_RUN", "plan_hash": digest(plan), "tables": observed["tables"]}

        before = plan["inventory"]
        state = outcome(before, observed)
        intent = {"plan_hash": plan_hash, "database": database}
        claimed = artifacts.exists("apply-intent.json")
        if claimed:
            require(artifacts.read_json("apply-intent.json") == intent, "APPLY_INTENT_MISMATCH")
        if args.phase == "readback":
            require(state != "UNKNOWN" and (state == "PREIMAGE" or claimed), "APPLY_STATE_UNKNOWN")
            return {"status": state, "plan_hash": plan_hash, "tables": observed["tables"]}
        if args.phase == "dispose":
            require(claimed and state == "COMMITTED", "COMMITTED_READBACK_REQUIRED")
            require(binding() == runtime, "INDICATOR_RUNTIME_CHANGED")
            backup = artifacts.read_json("backup.json")
            require(backup.get("plan_hash") == plan_hash, "BACKUP_PLAN_HASH_MISMATCH")
            dispose_intent = {"plan_hash": plan_hash, "archive_sha256": backup["archive_sha256"]}
            dispose_claimed = artifacts.exists("dispose-intent.json")
            if dispose_claimed:
                require(artifacts.read_json("dispose-intent.json") == dispose_intent,
                        "DISPOSE_INTENT_MISMATCH")
            if artifacts.exists(DUMP):
                with artifacts.open(DUMP, "rb") as stream:
                    require(file_sha(stream) == backup["archive_sha256"], "BACKUP_ARCHIVE_HASH_MISMATCH")
                    disk = os.stat(DUMP, dir_fd=artifacts.fd, follow_symlinks=False)
                    stored = os.fstat(stream.fileno())
                    require((disk.st_ino, disk.st_dev) == (stored.st_ino, stored.st_dev),
                            "BACKUP_FILE_REPLACED")
                    if not dispose_claimed:
                        artifacts.write_json("dispose-intent.json", dispose_intent)
                    os.unlink(DUMP, dir_fd=artifacts.fd)
                    os.fsync(artifacts.fd)
            else:
                require(dispose_claimed, "BACKUP_ARCHIVE_MISSING")
            return {"status": "BACKUP_DISPOSED", "plan_hash": plan_hash, "indicators": verification}
        if claimed and state == "COMMITTED":
            return {"status": "ALREADY_COMMITTED", "plan_hash": plan_hash}
        require(state == "PREIMAGE" and (not claimed or args.retry_after_readback),
                "APPLY_PREIMAGE_OR_READBACK_REQUIRED")

    # Verify the archive and the data outside ACCESS EXCLUSIVE; SHARE freezes
    # writers while the separate fingerprint readers retain ACCESS SHARE.
    backup = verify_backup(artifacts, plan_hash)
    with pg.transaction(readonly=False) as query:
        require(query(IDENTITY) == [database["identity"]], "POSTGRES_IDENTITY_MISMATCH")
        query(f"LOCK TABLE {TARGETS} IN SHARE MODE;")
        require(outcome(before, schema_inventory(query)) == "PREIMAGE"
                and fingerprints(pg, before) == backup["fingerprints"], "BACKUP_PREIMAGE_CHANGED")
        require(query(f"SELECT pg_try_advisory_xact_lock({maintenance_key});") == ["t"],
                "CATALOG_MAINTENANCE_BUSY")
        query(f"LOCK TABLE {TARGETS} IN ACCESS EXCLUSIVE MODE;")
        require(outcome(before, schema_inventory(query)) == "PREIMAGE"
                and binding() == runtime, "APPLY_PREIMAGE_CHANGED")
        if not claimed:
            artifacts.write_json("apply-intent.json", intent)
        try:
            query(TRUNCATE)
            require(outcome(before, schema_inventory(query)) == "COMMITTED", "TRUNCATE_POSTIMAGE_UNPROVEN")
        except (OSError, Blocked):
            raise Blocked("APPLY_READBACK_REQUIRED") from None
    with pg.transaction() as query:
        require(query(IDENTITY) == [database["identity"]], "POSTGRES_IDENTITY_MISMATCH")
        result = schema_inventory(query)
        require(outcome(before, result) == "COMMITTED", "APPLY_READBACK_REQUIRED")
    require(binding() == runtime, "INDICATOR_RUNTIME_CHANGED")
    verification = smoke(args.archive_product)
    return {"status": "COMMITTED", "plan_hash": plan_hash, "tables": result["tables"],
            "indicators": verification}


def main():
    from app.market_data.catalog import _MAINTENANCE_LOCK_KEY
    from app.runtime_handover import deployment_lock

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "backup", "apply", "readback", "dispose"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--release-tag", required=True)
    parser.add_argument("--release-commit", required=True)
    parser.add_argument("--release-root", type=Path, required=True)
    parser.add_argument("--docker-context", choices=("default", "desktop-linux"), required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--database-identity", required=True)
    parser.add_argument("--plan-hash")
    parser.add_argument("--retry-after-readback", action="store_true")
    parser.add_argument("--archive-product", default="ag")
    args = parser.parse_args()
    require(re.fullmatch(r"[0-9a-f]{64}", args.container)
            and re.fullmatch(r"guiyi_quant:[a-zA-Z0-9_]+:[0-9a-f]{64}", args.database_identity)
            and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.release_tag)
            and re.fullmatch(r"[0-9a-f]{40}", args.release_commit)
            and re.fullmatch(r"[a-z]{1,8}", args.archive_product)
            and args.release_root.is_absolute() and args.release_root == Path(__file__).resolve().parents[2],
            "EXACT_TARGET_REQUIRED")
    require(args.plan_hash is None if args.phase == "plan"
            else re.fullmatch(r"[0-9a-f]{64}", args.plan_hash or ""), "EXACT_PLAN_HASH_REQUIRED")
    pg = Pg([DOCKER, "--context", args.docker_context], args.container)
    with private_directory(args.directory) as artifacts, deployment_lock():
        result = execute(args, artifacts, pg, binding=lambda: release_binding(args),
                         maintenance_key=_MAINTENANCE_LOCK_KEY,
                         smoke=lambda product: indicator_smoke(product, args.release_tag))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Blocked as error:
        raise SystemExit(str(error)) from None
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        raise SystemExit("REFERENCE_RETIREMENT_BLOCKED_CHECK_READBACK") from None
