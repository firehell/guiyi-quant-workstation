-- Existing dedicated SimNow database. Pass the registered observer role and workstation reader with psql -v writer_role=... -v reader_role=...
BEGIN;
ALTER TABLE guiyi_simulation.accounts ADD COLUMN IF NOT EXISTS last_readback_failure jsonb;
GRANT UPDATE (last_readback_failure) ON guiyi_simulation.accounts TO :"writer_role";
GRANT SELECT (last_readback_failure) ON guiyi_simulation.accounts TO :"reader_role";
COMMIT;
