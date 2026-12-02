"""Stopped Runtime cutover from the exact v2.0.10 workstation deployment."""

import os
from pathlib import Path

from app.market_data.newow.market_reference_after_close import (
    DEFERRED_REFERENCE_FILE,
    deferred_reference_receipt,
)
from app.runtime_cohort import CALENDARS, registry, require
from app.runtime_handover import _write, owner_lock_available
from app.runtime_tick_cohort import CONSUMERS, TickCohortHost, owner_process_matches


class ColdCutoverHost(TickCohortHost):
    """Reuse the existing durable stop, binding CAS, and forward recovery."""

    def session_proof(self):
        return self._session_proof(same_day=False)

    def reference_material(self, archive, reference, *, check_budget):
        # The receipt remains present and unacknowledged. Its identity is frozen
        # by the existing archive read in frontier and compared at commit.
        return None

    def prewarm(self, plan):
        return {"reference_archive_deferred": plan["tick"]["frontier"]["reference_receipt"]}

    def prove_alert_predecessor(self, binding, day, *, pid=None, restarted=False):
        if restarted:
            return super().prove_alert_predecessor(binding, day, pid=pid, restarted=True)
        owner = self.restored_owner_state(binding.service) or {}
        require(
            owner.get("phase") == "active" and owner.get("generation") == binding.generation
            and owner.get("pid") is not None and (pid is None or str(owner["pid"]) == str(pid))
            and owner_process_matches(owner, binding)
            and not owner_lock_available(binding.service, runtime_dir=self.directory, alert_predecessor=True),
            "COLD_CUTOVER_ALERT_OWNER_UNPROVEN",
        )

    def install(self, plan, attempt):
        old, new = registry(plan["old"]), registry(plan["new"])
        # Old API/Web may use candidate labels from the sequential installer.
        # Their exact plists are in the durable plan for pre-commit restoration.
        for name in ("api", "web"):
            previous, successor = old.services[name], new.services[name]
            if previous.label != successor.label:
                path = self.path(previous)
                require(self.definition_absent(previous) and
                        self.bytes(path) == bytes.fromhex(plan["installed"][name]["plist_hex"]),
                        "COLD_CUTOVER_OLD_DEFINITION_DRIFT")
                path.unlink()
                self._sync_directory(path.parent)
        result = super().install(plan, attempt)
        root = Path(new.services["reference-worker"].root)
        receipt = plan["tick"]["frontier"]["reference_receipt"]
        require(deferred_reference_receipt(root) in (None, receipt),
                "COLD_CUTOVER_REFERENCE_DEFER_DRIFT")
        if receipt and deferred_reference_receipt(root) is None:
            _write(root / ".run" / DEFERRED_REFERENCE_FILE, {"receipt": receipt})
        return result

    def _verify_deferred(self, plan):
        target = registry(plan["new"]).services["reference-worker"]
        require(deferred_reference_receipt(Path(target.root)) == plan["tick"]["frontier"]["reference_receipt"],
                "COLD_CUTOVER_REFERENCE_DEFER_DRIFT")

    def check_commit(self, plan):
        target = super().check_commit(plan)
        self._verify_deferred(plan)
        return target

    def restore_old(self, plan):
        # Remove only newly staged definitions with our known bytes, before
        # restoring originals. Old registry ownership is checked by the caller.
        old, new = registry(plan["old"]), registry(plan["new"])
        require(self.bindings() == old, "COHORT_OLD_RESTORE_REGISTRY_UNKNOWN")
        for name in ("api", "web"):
            previous, successor = old.services[name], new.services[name]
            path = self.path(successor)
            if previous.label != successor.label and os.path.lexists(path):
                require(self.definition_absent(successor) and self.bytes(path) == self._plist(successor),
                        "COLD_CUTOVER_TARGET_DEFINITION_DRIFT")
                path.unlink()
                self._sync_directory(path.parent)
        return super().restore_old(plan)

    def consumers_ready(self, plan, proof):
        self.verify_alert_retired(plan)
        self._verify_deferred(plan)
        new = registry(plan["new"])
        return {name: self._wait_ready(new.services[name]) for name in CONSUMERS}

    def start_feed(self, plan):
        # The exact prior journal was verified under locks before commit.
        # New consumers are allowed to advance their preserved cursors.
        require(self.session_proof() == plan["window"], "TICK_COHORT_SESSION_CHANGED")
        self._start_bound(registry(plan["new"]).services["market-feed"])
        return {"started": "market-feed"}

    def verify(self, plan, proof):
        feed = self._wait_ready(registry(plan["new"]).services["market-feed"])
        return {"continuous_identity": "matched", "consumers": self.consumers_ready(plan, proof),
                "feed": feed, "reference_archive_deferred": plan["tick"]["frontier"]["reference_receipt"]}
