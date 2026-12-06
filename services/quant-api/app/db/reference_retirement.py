"""Detect the complete legacy Reference schema during and after retirement."""

from sqlalchemy import bindparam, text


REFERENCE_TABLES = (
    "reference_actions",
    "reference_activation_receipts",
    "reference_batches",
    "reference_capture_reconciliations",
    "reference_inbox_deliveries",
    "reference_inbox_inputs",
    "reference_inbox_recovery_results",
    "reference_marks",
    "reference_revisions",
    "reference_streams",
    "reference_trades",
)

_INVENTORY = text("""
    SELECT c.relname, c.relkind::text
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relname IN :names
""").bindparams(bindparam("names", expanding=True))


def reference_storage_present(session) -> bool:
    present = set(session.execute(_INVENTORY, {"names": REFERENCE_TABLES}))
    if present and present != {(name, "r") for name in REFERENCE_TABLES}:
        raise ValueError("REFERENCE_STORAGE_PARTIAL")
    return bool(present)
