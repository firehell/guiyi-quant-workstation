"""Exact running-process verification shared by Tick and workstation controllers."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import time

from app.runtime_cohort import CALENDARS, require
from app.runtime_cohort_errors import CohortError
from app.runtime_deployment import owner_process_matches
from app.runtime_handover import owner_lock_available, read_service_state
from app.runtime_identity import read_launchd_service
from app.runtime_workstation_forward import WorkstationHost, PAIR


class RecoveryHost(WorkstationHost):
    def free(self, name):
        return not os.path.lexists(self.directory / f"{name}.owner.lock") or owner_lock_available(
            name, runtime_dir=self.directory
        )

    def prove_running(self, item, *, wait=False):
        budget = 50
        # Feed and Live clear ready during every poll. A matching live owner can
        # be sampled repeatedly without changing any service or accepting stale proof.
        observe_poll = not wait and item.service in {"market-feed", "live"}
        until = time.monotonic() + (budget if wait else 8 if observe_poll else 0)
        sampled_pid = None
        suffix = item.service.upper().replace("-", "_")
        while True:
            out = read_launchd_service(item.label, root=Path(item.root))
            if out:
                self.verify_loaded(item, out)
                if item.service in CALENDARS:
                    self.verify_calendar(item)
                    return
                state = read_service_state(item.service, runtime_dir=self.directory) or {}
                same_owner = (
                    state.get("phase") == "active"
                    and state.get("generation") == item.generation
                    and owner_process_matches(state, item)
                    and 0 <= (self.now() - datetime.fromisoformat(state["at"])).total_seconds() <= 30
                )
                if observe_poll:
                    require(
                        same_owner and not self.free(item.service), "MARKET_POLL_OWNER_UNPROVEN_" + suffix
                    )
                    pid = state["pid"]
                    require(sampled_pid in (None, pid), "MARKET_POLL_OWNER_CHANGED_" + suffix)
                    sampled_pid = pid
                if (
                    same_owner
                    and state.get("ready") is True
                    and (item.service not in PAIR or self.owns_http(item, state["pid"]))
                ):
                    if observe_poll:
                        proof = state.get("proof")
                        require(
                            isinstance(proof, dict)
                            and "failure_code" not in proof
                            and (
                                proof.get("cycle_ok") is True
                                or item.service == "market-feed"
                                and isinstance(proof.get("closed_cleaned"), dict)
                                and proof["closed_cleaned"].get("status") == "CLOSED_CLEANED"
                                or item.service == "live"
                                and {"input_read_frontier", "trading_day"} <= proof.keys()
                            ),
                            "MARKET_POLL_SUCCESS_UNPROVEN_" + suffix,
                        )
                    return {"pid": state["pid"], "ready_at": state["at"]}
                if observe_poll:
                    require(
                        state.get("ready") is False and state.get("proof") == {},
                        "MARKET_POLL_FAILURE_" + suffix,
                    )
            elif sampled_pid is not None:
                raise CohortError("MARKET_POLL_OWNER_CHANGED_" + suffix)
            if not out and not wait or time.monotonic() >= until:
                if sampled_pid is not None:
                    raise CohortError("MARKET_COMPLETED_POLL_UNPROVEN_" + suffix)
                raise CohortError("MARKET_OWNER_NOT_READY_" + suffix)
            time.sleep(0.25)
