-- Additive migration on the dedicated SimNow database only, after simulation_schema.sql.
-- Supply the existing reader_role and writer_role via psql -v.
BEGIN;
CREATE TABLE IF NOT EXISTS guiyi_simulation.pilot_evidence (
    alias text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('checkpoint', 'order', 'fill')),
    identity text NOT NULL,
    observed_at timestamptz NOT NULL,
    facts jsonb NOT NULL,
    PRIMARY KEY (alias, kind, identity),
    FOREIGN KEY (alias, observed_at) REFERENCES guiyi_simulation.readbacks (alias, observed_at)
);
CREATE INDEX IF NOT EXISTS pilot_evidence_latest
    ON guiyi_simulation.pilot_evidence (alias, kind, observed_at DESC);
GRANT SELECT, INSERT ON guiyi_simulation.pilot_evidence TO :"writer_role";
GRANT SELECT ON guiyi_simulation.pilot_evidence TO :"reader_role";
COMMIT;
