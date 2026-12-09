"""Stopped Runtime cutover from the exact v2.0.10 workstation deployment."""

from datetime import datetime
from pathlib import Path

from app.market_data.newow.market_reference_after_close import (
    DEFERRED_REFERENCE_FILE,
    REFERENCE_CALCULATION_PAUSED,
    deferred_reference_receipt,
)
from app.runtime_cohort import registry, require
from app.runtime_handover import _write, owner_lock_available
from app.runtime_identity import read_launchd_service
from app.runtime_tick_cohort import CONSUMERS, TickCohortHost, owner_process_matches


class ColdCutoverHost(TickCohortHost):
    """Reuse the existing durable stop, binding CAS, and forward recovery."""

    retain_source_backlog = True

    def session_proof(self):
        return self._session_proof(same_day=False)

    def reference_material(self, archive, reference, *, check_budget):
        # The receipt remains present and unacknowledged. Its identity is frozen
        # by the existing archive read in frontier and compared at commit.
        return None

    def prewarm(self, plan):
        from app.runtime_market_environment import verify_market_environments

        verify_market_environments(registry(plan["new"]).services.values())
        return {"reference_archive_deferred": plan["tick"]["frontier"]["reference_receipt"]}

    def prove_predecessor(self, binding, pid):
        state = self.restored_owner_state(binding.service) or {}
        reference = binding.service == "reference-worker"
        live_failed = (
            binding.service == "live" and state.get("ready") is False
            and state.get("proof", {}).get("failure_code") == "OBSERVATION_COMMIT_UNKNOWN"
        )
        if not (reference or live_failed):
            return super().prove_predecessor(binding, pid)
        # The outgoing Reference service can stay inside an old computation
        # longer than its readiness TTL. The loaded process and held lock prove
        # whom to drain, and the native stop still requires park and exit.
        output = read_launchd_service(binding.label, root=Path(binding.root))
        require(output is not None, "COLD_CUTOVER_OLD_OWNER_UNPROVEN")
        self.verify_loaded(binding, output)
        require(
            state.get("phase") == "active" and state.get("generation") == binding.generation
            and str(state.get("pid")) == str(pid) and owner_process_matches(state, binding)
            and (reference or 0 <= (self.now() - datetime.fromisoformat(state["at"])).total_seconds() <= 30)
            and not self.free(binding.service),
            "COLD_CUTOVER_OLD_OWNER_UNPROVEN",
        )

    def park_timeout(self, item):
        if item.service == "reference-worker":
            return 120
        return super().park_timeout(item)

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
        # The retired Alert may have unresolved deliveries. Once stop effects
        # start, preserve the attempt for readback and never replay that owner.
        require(False, "COLD_CUTOVER_FORWARD_ONLY")

    def consumers_ready(self, plan, proof):
        self.verify_alert_retired(plan)
        self._verify_deferred(plan)
        new = registry(plan["new"])
        ready = {name: self._wait_ready(new.services[name]) for name in CONSUMERS}
        if plan["tick"]["frontier"]["reference_receipt"] is not None:
            state = self.restored_owner_state("reference-worker") or {}
            receipt_proof = state.get("proof", {})
            require(receipt_proof.get("reference_receipts") == REFERENCE_CALCULATION_PAUSED
                    and receipt_proof.get("reference_retired") is True,
                    "COLD_CUTOVER_REFERENCE_RETIREMENT_UNPROVEN")
        return ready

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
