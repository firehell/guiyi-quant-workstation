"""Upgrade the existing formal receipt-only Newow indicator archive worker."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import plistlib

from sqlalchemy.engine import make_url

from app.db.url import normalize_database_url
from app.market_data.after_market_history import _bytes
from app.market_data.live_recovery_guard import after_market_recovery_guard
from app.market_data.market_archive import (
    current_retained_receipt, formal_after_market_status_path, formal_archive_root,
)
from app.market_data.market_foundation_scope import require_formal_minute_binding
from app.market_data.newow.market_reference_after_close import REFERENCE_CALCULATION_PAUSED
from app.market_data.observation_stream import ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.runtime_bindings import (
    BindingRegistry, authorized_program_arguments, contract_fingerprints, verify_release,
)
from app.runtime_cohort import _require_forward_application_release
from app.runtime_fault_recovery_host import FaultRecoveryHost
from app.runtime_formal_home_activation import FormalHomeActivationHost, main as _run_upgrade
from app.runtime_handover import owner_lock_available, read_service_state
from app.runtime_identity import file_snapshot, launchd_arguments
from app.runtime_market_cohort_host import _private_configuration, _redis
from app.runtime_optional_service import require
from app.runtime_repository import repository_common_dir


class FormalReferenceUpgradeHost(FormalHomeActivationHost):
    service = "reference-worker"
    activation_kind = None
    upgrade_kind = "formal_minute_reference_archive_upgrade_v1"

    def verify_forward_version(self, tag, registry):
        # The ports may already be on this release. Advance the archive worker.
        previous = registry.services[self.service]
        _require_forward_application_release(tag, BindingRegistry(1, {self.service: previous}))

    def verify(self, binding):
        root = Path(binding.root)
        verify_release(root, binding.tag, binding.commit)
        previous = self.bindings().services[self.service]
        require(repository_common_dir(root) == repository_common_dir(Path(previous.root)),
                "FORMAL_REFERENCE_REPOSITORY_DRIFT")
        require(binding.contracts == contract_fingerprints(root), "FORMAL_REFERENCE_CONTRACTS_UNPROVEN")
        dispatcher, _ = file_snapshot(root / "scripts/ops/macos/runtime-service-dispatch.sh")
        installed, _ = file_snapshot(self.directory / "run-local-service.sh")
        require(dispatcher == installed, "FORMAL_REFERENCE_LAUNCHER_DRIFT")

    def _declares_minute(self, binding, loaded):
        return super()._declares_minute(binding, loaded) and (
            binding.service != self.service or launchd_arguments(loaded) == authorized_program_arguments(binding, self.home)
        )

    def marker(self, binding):
        return Path(binding.root) / ".run/reference-worker-enabled"

    def switch_guard(self):
        return after_market_recovery_guard(wait=False)

    def previous_plist(self, binding):
        raw, _ = file_snapshot(self.path(binding), limit=8192)
        payload = plistlib.loads(raw)
        FaultRecoveryHost.verify_plist(self, binding, payload)
        require(
            payload.get("Disabled") is False and payload.get("Program", "/bin/bash") == "/bin/bash"
            and payload["EnvironmentVariables"].get("GUIYI_RUNTIME_ENV") == str(self.target_config)
            and payload.get("RunAtLoad") is True and payload.get("KeepAlive") is True,
            "FORMAL_REFERENCE_PREVIOUS_PLIST_UNPROVEN",
        )
        return raw

    def plist(self, binding):
        payload = plistlib.loads(super().plist(binding))
        path = str(self.home / "Library/Logs/GuiyiQuant/reference-worker.log")
        payload.update(Disabled=False, StandardOutPath=path, StandardErrorPath=path)
        return plistlib.dumps(payload)

    def handover_proof(self):
        from app.market_data.after_market import public_after_market_status

        status = public_after_market_status(json.loads(_bytes(formal_after_market_status_path())))
        require(status and status.get("current_run") is None
                and (status.get("last_run") or {}).get("error_code") != "COMMIT_OUTCOME_UNKNOWN",
                "FORMAL_REFERENCE_MARKET_ARCHIVE_BUSY")
        receipt = current_retained_receipt(formal_archive_root(), now=self.now())
        require(receipt is not None and set(receipt.revisions) == set(load_operational_products()),
                "FORMAL_REFERENCE_ARCHIVE_RECEIPT_UNPROVEN")
        _raw, settings = _private_configuration(self.target_config)
        database = make_url(normalize_database_url(settings["DATABASE_URL"]))
        canonical = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
        with _redis(settings["REDIS_URL"]) as client:
            fingerprint = require_formal_minute_binding(client, database, canonical)
            stream = ObservationStream(client, kind="completed")
            require(client.get(stream.registration_key("reference")) is None,
                    "FORMAL_REFERENCE_LEGACY_CURSOR_REGISTERED")
        return {"receipt": receipt.identity, "trading_day": receipt.trading_day.isoformat(),
                "market_binding": fingerprint, "reference_cursor": None}

    def _archive_owner(self, binding, pid):
        state = read_service_state(self.service, runtime_dir=self.directory)
        if (state is None or state.get("phase") != "active" or state.get("generation") != binding.generation
                or state.get("pid") != pid or state.get("ready") is not True):
            return False
        proof = state.get("proof") or {}
        heartbeat = datetime.fromisoformat(state["at"])
        receipt = self.handover_proof()["receipt"]
        return (timedelta(0) <= self.now() - heartbeat <= timedelta(seconds=30)
                and proof.get("reference_retired") is True
                and proof.get("reference_receipts") == REFERENCE_CALCULATION_PAUSED
                and proof.get("indicator_archive_receipt") == proof.get("market_archive_receipt") == receipt
                and proof.get("indicator_archive") in {"calculating", "partial", "current"})

    def running_owner(self, binding):
        pid = super().running_owner(binding)
        require(self._archive_owner(binding, pid), "FORMAL_REFERENCE_PREVIOUS_RECEIPT_OWNER_UNPROVEN")
        return pid

    def ready(self, binding):
        if not super().ready(binding):
            return False
        pid = self._owner_pid(binding, "active")
        return (
            type(pid) is int and not owner_lock_available(self.service, runtime_dir=self.directory)
            and self._archive_owner(binding, pid)
        )


def main(argv=None):
    return _run_upgrade(argv, host_class=FormalReferenceUpgradeHost, description=__doc__)


if __name__ == "__main__":
    raise SystemExit(main())
