-- Existing dedicated SimNow database. Pass the registered observer role with psql -v writer_role=...
BEGIN;
ALTER TABLE guiyi_simulation.accounts ADD COLUMN IF NOT EXISTS last_readback_failure jsonb;
GRANT UPDATE (last_readback_failure) ON guiyi_simulation.accounts TO :"writer_role";
COMMIT;
