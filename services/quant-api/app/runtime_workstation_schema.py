"""Installed PostgreSQL 16 contract for the additive workstation revisions."""

from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.db.url import normalize_database_url
from app.runtime_cohort import require

HEAD = "20261203_0062"
MIGRATIONS = {
    "20261124_0055_newow_backtest_results.py": "d198601aedbbbfb84804624bf13b8863b58ec27ee7585efba9c27f3559e9e6e5",
    "20261124_0056_newow_publication_watermark.py": "7e01be93bce40e7cd7c1147c43ade2f6dec94c29d2749fa1c02a724ff82a0de7",
    "20261128_0057_trade_journal.py": "9f0d36621d34b73e537e9c98e3f7596c9b8670f056cee9342f4c787f36ccb4e6",
    "20261128_0058_research_tasks.py": "8c154e3238f9dc16a31126085452f3d52ec9d9a52f435d10d75693967342a4d9",
    "20261128_0059_trade_journal_observations.py": "90e97a9964f96e7101c2fa516d3801e83e6ecc7fcd5bc834a603cf7c061dcbe7",
    "20261128_0060_trade_journal_observation_links.py": "7408a262cadc66003ebd306fb86b4d4c8fe0e2b2eefeccc2b54f8720038d8f70",
    "20261202_0061_observation_decisions.py": "9f101e33916c81c4de92899213258fe30852bb2ce1aaec48ecbaec80aad12b45",
    "20261203_0062_trade_journal_review.py": "8282092d35e1a20cf3bfdca660ab72cfb04e5201fb2b74d6e46e5237beaae8e0",
}
# PG16 catalogs from the isolated, migrated reference schema. Includes every column,
# default, key, check constraint, foreign key and index for each new table.
TABLES = {
    "newow_backtest_runs": "af0f9d43534f56dfc7294514a23e8ee920c653c27db856eb93c2f7bd5b33a579",
    "trade_journal_summaries": "078c3964bb60fced670b443da0d66d7c751725785a347ef45d5309e0ef4d2029",
    "trade_journal_plans": "ec55f60aa7bab0c10bf1fa59c4a0bbf4f8fadc0a15009e06fa3b3fc5f6fe39e7",
    "trade_journal_cases": "f4b4afb43100286dfe3e00df94b2a9ed6fe2905ee245317e9683b18fe731df70",
    "trade_journal_observations": "e4c835a5f99bc0c4f84037126e7525d54d1317cceef82b65402b0ae50321fc63",
    "newow_backtest_equity": "c43492ab02de3ba77980043c667917cd7e221ef86f1ae629a34cd10e7beb8624",
    "trade_journal_observation_decisions": "528a3dc31067b036e4a25db3e33c4854e5c2097bf4867cdedc100547e4c8270d",
    "trade_journal_library": "f56ab364d2ef70ed131a98371102261a40517bb8dc6724bcb1f4532222b6c652",
    "trade_journal_tag_preferences": "92ae030453bd58d173fadffef1db3481c0af6e8bdbb396895a6a4cefbd866c09",
    "trade_journal_observation_links": "e861d09bbf547cab5bf23da006b8c1f599d849f98423d7232d8e290dc5a8a6a9",
    "statistics_research_tasks": "f289b584b5ff3c5fe1c029fda146e2a8ab298aa5b92bac2385bb91ee4a97fa30",
    "trade_journal_mutations": "01ac1dfe279753ba8f9cf7d63e5ee2033a2e6f0d553628752217d6af7cbaa401",
    "trade_journal_plan_revisions": "9301deb7c88785ec8a5c0492d379b4cf38921fc78af8d8843b6db54958a6d816",
    "trade_journal_events": "bf88b86ef267757b5d5c77e9d096ff154a3ad90d44569f2157fa37e029950eb6",
    "newow_backtest_trades": "78702fa558abba3e678da43008765abf4f96e2003e7de6612a5bd3a70dfdbe6f",
    "newow_backtest_series": "d3b4df8bc210118563ff2c5cfc6303046e53d876193af176f519ecedd52906f8",
}

LAYOUT = text("""
SELECT t.relname, jsonb_build_object(
  'columns',(SELECT jsonb_agg(jsonb_build_array(a.attname,format_type(a.atttypid,a.atttypmod),
    a.attnotnull,a.attidentity,pg_get_expr(d.adbin,d.adrelid)) ORDER BY a.attnum)
    FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
    WHERE a.attrelid=t.oid AND a.attnum>0 AND NOT a.attisdropped),
  'constraints',(SELECT jsonb_agg(jsonb_build_array(k.conname,pg_get_constraintdef(k.oid)) ORDER BY k.conname)
    FROM pg_constraint k WHERE k.conrelid=t.oid),
  'indexes',(SELECT jsonb_agg(pg_get_indexdef(i.indexrelid) ORDER BY pg_get_indexdef(i.indexrelid))
    FROM pg_index i WHERE i.indrelid=t.oid)
)::text FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE n.nspname='public' AND t.relkind IN ('r','p') AND t.relname = ANY(:names) ORDER BY t.relname
""")


def catalog_digest(value):
    # A restored varchar literal array may be deparsed with the cast on each item.
    pattern = r"\(ARRAY\[((?:'[A-Za-z0-9_]+'::character varying)(?:, '[A-Za-z0-9_]+'::character varying)*)\]\)::text\[\]"
    normalized = re.sub(
        pattern,
        lambda m: "ARRAY[" + ", ".join("(" + item + ")::text" for item in m[1].split(", ")) + "]",
        value,
    )
    return sha256(normalized.encode()).hexdigest()


def verify_installed_schema(root: Path, dsn: str):
    folder = root / "services/quant-api/alembic/versions"
    require(
        all(
            sha256((folder / name).read_bytes()).hexdigest() == expected
            for name, expected in MIGRATIONS.items()
        ),
        "WORKSTATION_MIGRATION_SOURCE_DRIFT",
    )
    url = make_url(normalize_database_url(dsn))
    require(url.host == "127.0.0.1" and url.database == "guiyi_quant", "WORKSTATION_CATALOG_UNPROVEN")
    engine = create_engine(
        url,
        hide_parameters=True,
        connect_args={
            "connect_timeout": 3,
            "options": "-c default_transaction_read_only=on -c statement_timeout=8000",
        },
    )
    try:
        with engine.connect() as db:
            require(
                db.scalar(text("SHOW transaction_read_only")) == "on"
                and db.execute(text("SELECT version_num FROM public.alembic_version")).scalars().all()
                == [HEAD],
                "WORKSTATION_SCHEMA_NOT_INSTALLED",
            )
            shape = {
                name: catalog_digest(value) for name, value in db.execute(LAYOUT, {"names": list(TABLES)})
            }
            require(shape == TABLES, "WORKSTATION_SCHEMA_LAYOUT_DRIFT")
    finally:
        engine.dispose()
    return HEAD


# The live v2.0.12 and v2.0.16 database contracts both end at 0060.
# A stopped Tick cohort may adopt 0062 only when these two migrations
# are the entire source delta and their resulting layout is installed.
PREDECESSOR_HEAD = "20261128_0060"
JOURNAL_REVISIONS = {
    "services/quant-api/alembic/versions/20261202_0061_observation_decisions.py":
        "2ae76f84eefb612247ae81191133450a767606ea",
    "services/quant-api/alembic/versions/20261203_0062_trade_journal_review.py":
        "ca6190643e13cf7b72d295daaddff35c44a9e3f0",
}


def journal_schema_transition(old_db, new_db):
    from app.runtime_schema_compatibility import digest

    return {
        "old_db": old_db,
        "new_db": new_db,
        "old_head": PREDECESSOR_HEAD,
        "new_head": HEAD,
        "added_migrations": dict(JOURNAL_REVISIONS),
        "installed_layout_sha256": digest(TABLES),
    }


def prove_preinstalled_journal_sources(old_files, new_files, old_heads, new_heads):
    from app.runtime_schema_compatibility import digest

    require(
        tuple(old_heads) == (PREDECESSOR_HEAD,) and tuple(new_heads) == (HEAD,)
        and not (old_files.keys() & JOURNAL_REVISIONS.keys())
        and new_files == {**old_files, **JOURNAL_REVISIONS},
        "TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED",
    )
    return journal_schema_transition(digest(old_files), digest(new_files))


_AUTOGENERATE_PATH = "services/quant-api/alembic/env.py"
_AUTOGENERATE_BEFORE = "1b0415a8cf96b6d9336198801e077c5c869a1369"
_REFERENCE_SCHEMA_SOURCES = {
    _AUTOGENERATE_PATH: "57672ba1bac898469767b7be99120305b0e11ab9",
    "services/quant-api/app/db/reference_retirement.py": "ec898206e11d7bf7d47e891bcd62606ccb8d4744",
}


def reference_autogenerate_transition(old_db, new_db):
    """Freeze the source-only retirement exclusion at unchanged revision 0062."""
    from app.runtime_schema_compatibility import digest

    return {
        "old_db": old_db,
        "new_db": new_db,
        "old_head": HEAD,
        "new_head": HEAD,
        "alembic_env_before": _AUTOGENERATE_BEFORE,
        "reference_schema_sources": dict(_REFERENCE_SCHEMA_SOURCES),
        "installed_layout_sha256": digest(TABLES),
    }


def prove_tick_schema_sources(old_files, new_files, old_heads, new_heads):
    from app.runtime_schema_compatibility import digest

    if (tuple(old_heads) == tuple(new_heads) == (HEAD,)
            and old_files.get(_AUTOGENERATE_PATH) == _AUTOGENERATE_BEFORE
            and (old_files.keys() & _REFERENCE_SCHEMA_SOURCES.keys()) == {_AUTOGENERATE_PATH}
            and new_files == {**old_files, **_REFERENCE_SCHEMA_SOURCES}):
        return reference_autogenerate_transition(digest(old_files), digest(new_files))
    return prove_preinstalled_journal_sources(old_files, new_files, old_heads, new_heads)
