from copy import deepcopy
from pathlib import Path

import pytest

from scripts.ops import reference_retirement as retire


def test_exact_restrict_scope():
    assert len(retire.TABLES) == 11
    assert retire.TRUNCATE == (
        "TRUNCATE TABLE "
        + ", ".join(f"ONLY public.{name}" for name in retire.TABLES)
        + " CONTINUE IDENTITY RESTRICT;"
    )


def test_readback_requires_all_table_storage_to_change_and_zero_rows():
    tables = [{"name": table, "oid": index, "node": index, "rows": index % 2,
               "kind": "r", "persistence": "p", "rls": False}
              for index, table in enumerate(retire.TABLES, 1)]
    plan = {"definitions": {"example": True}, "tables": tables}
    empty = deepcopy(plan)
    for item in empty["tables"]:
        item.update(node=item["node"] + 1000, rows=0)

    assert retire.outcome(plan, plan) == "PREIMAGE"
    assert retire.outcome(plan, empty) == "COMMITTED"
    empty["tables"][0]["node"] = plan["tables"][0]["node"]
    assert retire.outcome(plan, empty) == "UNKNOWN"


def test_private_artifacts_refuse_replacement_and_symlinks(tmp_path):
    with retire.private_directory(tmp_path) as artifacts:
        artifacts.write_json("plan.json", {"proof": True})
        assert artifacts.read_json("plan.json") == {"proof": True}
        with pytest.raises(retire.Blocked):
            artifacts.write_json("plan.json", {"proof": False})
        (tmp_path / "alias").symlink_to(Path("plan.json"))
        with pytest.raises(retire.Blocked):
            artifacts.read_json("alias")


def test_isolated_postgresql_round_trip_and_dependency_gates(tmp_path):
    from argparse import Namespace
    import os
    import subprocess
    import time
    from uuid import uuid4

    context = os.environ.get("GUIYI_REFERENCE_RETIREMENT_TEST_DOCKER_CONTEXT")
    if context not in {"default", "desktop-linux"}:
        pytest.skip("requires explicit Docker context for an isolated PostgreSQL container")
    docker = [retire.DOCKER, "--context", context]
    name = "guiyi-reference-retirement-test-" + uuid4().hex
    container = retire.command(docker + [
        "run", "-d", "--rm", "--network", "none", "--name", name,
        "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "-e", "POSTGRES_USER=postgres",
        "-e", "POSTGRES_DB=guiyi_quant", "postgres:16",
    ]).decode().strip()
    pg = retire.Pg(docker, container)
    try:
        deadline = time.monotonic() + 90
        while subprocess.run(pg.base + ["pg_isready", "-q", "-h", "127.0.0.1"], timeout=5).returncode:
            if deadline <= time.monotonic():
                pytest.fail("disposable test cluster did not become ready")
            time.sleep(1)
        with pg.transaction(readonly=False) as query:
            query("CREATE TABLE public.alembic_version (version_num text PRIMARY KEY);"
                  "INSERT INTO public.alembic_version VALUES ('isolated');")
            for table in retire.TABLES:
                query(f"CREATE TABLE public.{table} (id bigint PRIMARY KEY, body text NOT NULL);")
            query("ALTER TABLE public.reference_actions ADD CONSTRAINT revisions_fk"
                  " FOREIGN KEY (id) REFERENCES public.reference_revisions (id);"
                  "INSERT INTO public.reference_revisions VALUES (1, E'line\\nvalue');"
                  "INSERT INTO public.reference_actions VALUES (1, 'original');"
                  "CREATE TABLE public.other (id bigint PRIMARY KEY);"
                  "INSERT INTO public.other VALUES (99);"
                  "ALTER TABLE public.other ADD FOREIGN KEY (id)"
                  " REFERENCES public.reference_inbox_inputs (id) NOT VALID;")
        with pg.transaction() as query:
            with pytest.raises(retire.Blocked, match="TARGET_EXTERNAL_DEPENDENCY:.*external_fk"):
                retire.schema_inventory(query)
        with pg.transaction(readonly=False) as query:
            query("ALTER TABLE public.other DROP CONSTRAINT other_id_fkey;"
                  "CREATE VIEW public.legacy_reader AS SELECT * FROM public.reference_actions;")
        with pg.transaction() as query:
            with pytest.raises(retire.Blocked, match="TARGET_EXTERNAL_DEPENDENCY:dependency"):
                retire.schema_inventory(query)
        with pg.transaction(readonly=False) as query:
            query("DROP VIEW public.legacy_reader;"
                  "CREATE FUNCTION public.reference_inbox_guard() RETURNS trigger LANGUAGE plpgsql AS"
                  " $$ BEGIN RAISE EXCEPTION 'immutable'; END $$;"
                  "CREATE TRIGGER reference_inbox_immutable BEFORE UPDATE OR DELETE "
                  "ON public.reference_inbox_inputs FOR EACH ROW "
                  "EXECUTE FUNCTION public.reference_inbox_guard();"
                  "CREATE TRIGGER unexpected BEFORE TRUNCATE ON public.reference_inbox_inputs "
                  "FOR EACH STATEMENT EXECUTE FUNCTION public.reference_inbox_guard();")
        with pg.transaction() as query:
            with pytest.raises(retire.Blocked, match="TARGET_TRIGGER_UNPROVEN"):
                retire.schema_inventory(query)
        with pg.transaction(readonly=False) as query:
            query("DROP TRIGGER unexpected ON public.reference_inbox_inputs;")
        with pg.transaction() as query:
            identity, = query(retire.IDENTITY)

        def runtime():
            return {"deployed_indicator_release": "isolated"}

        with retire.private_directory(tmp_path) as artifacts:
            args = Namespace(phase="plan", docker_context=context, database_identity=identity,
                             plan_hash=None, retry_after_readback=False, archive_product="ag")

            def phase(name):
                args.phase = name
                return retire.execute(args, artifacts, pg, binding=runtime, maintenance_key=100,
                                      smoke=lambda product: {"verified": product})

            plan = phase("plan")
            args.plan_hash = plan["plan_hash"]
            assert phase("backup")["status"] == "ISOLATED_RESTORE_VERIFIED"
            with pytest.raises(retire.Blocked, match="COMMITTED_READBACK_REQUIRED"):
                phase("dispose")
            with pytest.raises(RuntimeError, match="simulated interruption"):
                with pg.transaction(readonly=False) as query:
                    query(retire.TRUNCATE)
                    assert query("SELECT count(*) FROM public.reference_actions;") == ["0"]
                    raise RuntimeError("simulated interruption")
            assert phase("readback")["status"] == "PREIMAGE"
            with pg.transaction(readonly=False) as query:
                query("UPDATE public.reference_actions SET body = 'modified';")
            with pytest.raises(retire.Blocked, match="BACKUP_PREIMAGE_CHANGED"):
                phase("apply")
            with pg.transaction(readonly=False) as query:
                query("UPDATE public.reference_actions SET body = 'original';")
            assert phase("apply")["status"] == "COMMITTED"
            assert phase("readback")["status"] == "COMMITTED"
            assert phase("apply")["status"] == "ALREADY_COMMITTED"
            with pg.transaction() as query:
                assert query("SELECT id FROM public.other;") == ["99"]
                assert query("SELECT count(*) FROM public.reference_actions;") == ["0"]
                assert query("SELECT conname FROM pg_constraint WHERE conname = 'revisions_fk';") == ["revisions_fk"]
            assert phase("dispose")["status"] == "BACKUP_DISPOSED"
            assert not artifacts.exists(retire.DUMP)
            assert phase("dispose")["status"] == "BACKUP_DISPOSED"
    finally:
        retire.command(docker + ["stop", container], timeout=90)


def test_indicator_smoke_checks_archive_identity_and_retired_routes(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError
    from urllib.parse import urlsplit

    archive = {
        "status": "ready", "receipt": "receipt", "revision": "revision", "trading_day": "2026-12-04",
        "cutoff": "2026-12-04T15:00:00+08:00", "pane_data": {name: {"value": 1} for name in "abcd"},
    }
    computed = dict(archive)
    resurrected = []

    class Opener:
        def open(self, url, timeout):
            path = urlsplit(url).path
            if path == "/healthz":
                return BytesIO(retire.encode({"status": "ok", "service": "guiyi-quant-api", "version": "2.0.41"}))
            if path.endswith("/archived-indicators"):
                return BytesIO(retire.encode(archive))
            if path.endswith("/indicators"):
                return BytesIO(retire.encode(computed))
            raise HTTPError(url, 422 if path in resurrected else 404, "route status", None, None)

    monkeypatch.setattr(retire, "build_opener", lambda _proxy: Opener())
    proof = retire.indicator_smoke("ag", "v2.0.41")
    assert (proof["receipt"], proof["cutoff"]) == (archive["receipt"], archive["cutoff"])
    computed["cutoff"] = "2026-12-04T15:15:00+08:00"
    with pytest.raises(retire.Blocked, match="INDICATOR_PANES_MISMATCH"):
        retire.indicator_smoke("ag", "v2.0.41")
    resurrected.append("/api/v1/reference-trading/streams")
    with pytest.raises(retire.Blocked, match="REFERENCE_ROUTE_PRESENT"):
        retire.indicator_smoke("ag", "v2.0.41")
