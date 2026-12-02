"""Prove saved W1 actions for the complete owner histories used by fusion."""

from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from itertools import zip_longest

from app.reference_trading.contracts import manifest_sha256


def verify_weekly_source_window(
    read_window, request, source, manifest, record, expected_manifest, target_integrity
):
    """Validate each replay on its own bound window before comparing owners."""
    conflict = "REFERENCE_FUSION_SOURCE_SNAPSHOT_CONFLICT"
    saved_since = date.fromisoformat(manifest["query_since"])
    expected_request = dict(target_integrity["request"], since=saved_since.isoformat())
    if (
        request.identity.frequency != "1w"
        or saved_since >= request.since
        or not isinstance(record, dict)
        or record.get("request") != expected_request
    ):
        raise ValueError(conflict)
    narrow = replace(request, identity=source)
    with (
        closing(read_window(narrow)) as target,
        closing(read_window(replace(narrow, since=saved_since))) as published,
    ):
        if (
            target.stream != source
            or published.stream != source
            or target.source_integrity != target_integrity
            or published.source_integrity != record.get("source_integrity")
            or target.completed_through != published.completed_through
            or target.source_token != manifest_sha256(expected_manifest)
            or published.source_token != manifest_sha256(manifest)
        ):
            raise ValueError(conflict)
        # Include every warm-up and boundary row for each target owner, even
        # when that bar precedes the requested presentation window.
        owners = {(bar.physical_contract, bar.owner_segment_id) for bar in target.bars}
        matching = (
            bar
            for bar in published.bars
            if (bar.physical_contract, bar.owner_segment_id) in owners
        )
        if not owners or any(
            left != right for left, right in zip_longest(target.bars, matching)
        ):
            raise ValueError(conflict)
        from app.reference_trading.service import _advance_batch, _seed_checkpoint

        checkpoint, _ = _seed_checkpoint(source)
        expected_actions = {}
        for item in target.bars:
            points = []
            checkpoint, _, _, _ = _advance_batch(source, checkpoint, (item,), points)
            actions = [point["value"] for point in points if point["kind"] == "action"]
            if actions:
                key = (
                    item.bar_end,
                    item.physical_contract,
                    item.owner_segment_id,
                    item.calculation_segment_id,
                )
                expected_actions[key] = actions
        return published.dependency_manifest, WeeklySourceActions(
            owners, expected_actions
        )


@dataclass
class WeeklySourceActions:
    owners: set
    pending: dict

    def consume(self, action, wire):
        if (action.physical_contract, action.segment_id) not in self.owners:
            return False
        key = (
            action.bar_end,
            action.physical_contract,
            action.segment_id,
            action.calculation_segment_id,
        )
        entries = self.pending.get(key)
        if not entries or entries.pop(0) != wire:
            raise ValueError("REFERENCE_FUSION_SOURCE_SNAPSHOT_CONFLICT")
        return True
