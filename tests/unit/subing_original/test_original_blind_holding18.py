from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.util import find_spec
from pathlib import Path

import pytest

from scripts.research import subing_original_blind_holding18 as h
from scripts.research import subing_original_continue18 as continuation
from scripts.research import subing_original_owner18 as registry
from scripts.research import subing_original_review01_replay as opened


class OpenedPrefix:
    def __init__(self, data, *, alter_minute=None, alter_context=None, skip_open_minute=False):
        case, self.model, anchor, tape, pairs, self.identity = data
        self.case = case
        self.target = datetime.fromisoformat(pairs["15m"][0][-1]["bar_end"])
        self.rows = {row.execution.bar.bar_end: row for row in (anchor, *tape)
                     if row.execution.bar.bar_end <= self.target}
        self.context_rows = case["context"][1:] + [pairs["15m"][0][-1]]
        self.alter_minute, self.alter_context = alter_minute, alter_context
        self.skip_open_minute = skip_open_minute
        self.requests = []
        self.entries = 0

    @contextmanager
    def source(self):
        self.entries += 1
        yield self

    def next_endpoint(self, frequency, day, after):
        assert after < self.target
        if frequency.value == "15m":
            return self.target, self.rows[self.target].execution.bar.trading_day
        times = [at for at in self.rows if at > after]
        at = times[int(self.skip_open_minute)]
        return at, self.rows[at].execution.bar.trading_day

    def minute(self, end, day):
        self.requests.append(("1m", end))
        row = self.rows[end]
        assert row.execution.bar.trading_day == day
        return self.alter_minute(end, row) if self.alter_minute else row

    def context(self, frequency, day, cutoff):
        assert day.isoformat() == self.case["trading_day"]
        assert frequency.value == "15m" and cutoff == self.target
        self.requests.append(("15m", cutoff))
        rows = self.alter_context(self.context_rows) if self.alter_context else self.context_rows
        return rows, {"rank1": h.holding.CONTRACT, "prefix_sha256": h.holding.digest(h.holding.encoded(rows))}


@pytest.fixture(scope="module")
def data():
    return opened._read_tape(h.holding.OUTPUT)


def replay(source):
    return h._first_point(source.case, source.model, source.identity, {"status": source.model["status"]}, source.source)


def test_opened_real_march_2_replays_first_model_question_without_touching_the_rest(data, tmp_path):
    source = OpenedPrefix(data)
    result = replay(source)
    assert result["status"] == "AWAITING_ANSWER"
    owner, model = result["opening"]["projection"].values()
    assert not model["fills"] and len(owner["fills"]) == 1
    fill = owner["fills"][0]
    assert (fill["bar_end"], fill["quantity"], Decimal(fill["price"])) == (
        "2026-03-02T05:31:00+00:00", 4, Decimal("1088"),
    )
    question = result["first_management"]
    assert datetime.fromisoformat(question["cutoff"]) == source.target == datetime.fromisoformat("2026-03-02T13:45:00+08:00")
    historical, _ = h.holding.read_json(h.holding.case_directory(h.holding.OUTPUT, source.case["case"]) / "step-0001.json")
    assert question["forecast"] == historical["forecast"]
    assert question["forecast"]["owner_position"]["quantity"] == 4
    assert question["forecast"]["autonomous_model_decision"] is None
    assert source.requests[-1] == ("15m", source.target)
    assert all(at <= source.target for _, at in source.requests)

    status, lock = continuation._store_holding(tmp_path, result)
    assert status == "HOLDING"
    original_files = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert continuation._store_holding(tmp_path, replay(OpenedPrefix(data))) == (status, lock)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == original_files
    assert (tmp_path / "locks/step-0001.sha256").read_text().strip() == lock

    restored = h.holding.Study(source.case, source.model, source.identity)
    opening, prior_lock = h.holding.read_json(tmp_path / "open.json")
    number, parent, contexts, waiting = h.holding.restore(
        tmp_path, restored, opening, initial_context=source.case["context"],
    )
    assert (number, parent) == (1, prior_lock)
    assert waiting[1] == lock and waiting[0]["forecast"] == question["forecast"]
    assert contexts == question["contexts"]
    assert restored.projection() == question["projection"]

    if find_spec("matplotlib") is not None and Path("/System/Library/Fonts/Hiragino Sans GB.ttc").is_file():
        image = tmp_path / "step-0001.png"
        with pytest.raises(ValueError, match="RENDER_LOCK_MISMATCH"):
            h.holding.render(tmp_path, 1, expected="0" * 64)
        assert not image.exists()
        h.holding.render(tmp_path, 1, expected=lock)
        assert image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_first_ineligible_minute_leaves_open_pending_and_never_reads_a_management_chart(data):
    def late_terms(end, row):
        if end == first:
            return replace(row, facts_known_at=end)
        return row

    source = OpenedPrefix(data, alter_minute=late_terms)
    first = min(end for end in source.rows if end > datetime.fromisoformat(source.case["cutoff"]))
    result = replay(source)
    assert result["status"] == "OPEN_STILL_PENDING"
    assert source.requests == [("1m", datetime.fromisoformat(source.case["cutoff"])), ("1m", first)]
    owner = next(iter(result["opening"]["projection"].values()))
    assert owner["pending_open"] and not owner["fills"]
    assert result["first_management"]["status"] == "NO_MANAGEMENT_QUESTION"


def test_skipped_first_physical_minute_retains_order_without_inventing_a_fill(data):
    source = OpenedPrefix(data, skip_open_minute=True)
    result = replay(source)
    assert result["status"] == "DATA_INSUFFICIENT"
    assert result["first_management"]["reason"] == "BLIND_HOLDING18_PHYSICAL_MINUTE_GAP"
    owner = next(iter(result["opening"]["projection"].values()))
    assert owner["pending_open"] and not owner["fills"]


def test_first_physical_minute_terminal_rejection_has_no_management_chart(data):
    def scarce_liquidity(end, row):
        if end == first:
            return replace(row, execution=replace(row.execution, bar=replace(row.execution.bar, volume=Decimal(2))))
        return row

    source = OpenedPrefix(data, alter_minute=scarce_liquidity)
    first = min(end for end in source.rows if end > datetime.fromisoformat(source.case["cutoff"]))
    result = replay(source)
    assert result["status"] == "OPEN_TERMINATED_NO_FILL"
    assert source.requests[-1] == ("1m", first) and len(source.requests) == 2
    owner = next(iter(result["opening"]["projection"].values()))
    assert not owner["pending_open"] and not owner["fills"]
    assert owner["order_events"][-1]["reason"] == "INSUFFICIENT_VOLUME_FOR_OPEN"


def test_bad_current_aggregation_retains_real_open_but_does_not_offer_model_question(data):
    source = OpenedPrefix(data, alter_context=lambda rows: [*rows[:-1], {**rows[-1], "close": "1"}])
    result = replay(source)
    assert result["opening"]["status"] == "OPEN_FILLED"
    assert result["status"] == "DATA_INSUFFICIENT"
    assert result["first_management"]["reason"] == "BLIND_HOLDING18_MANAGEMENT_AGGREGATION"
    assert "forecast" not in result["first_management"]


def test_public_entry_denies_wrong_actual_answer_or_receipt_before_loading_any_minutes(monkeypatch, data):
    source = OpenedPrefix(data)
    body = {**source.case, "protocol_sha256": h.PROTOCOL_SHA256}
    monkeypatch.setattr(h, "CASE", body["case"])
    sealed_at = datetime.now(UTC) - timedelta(days=1)
    rendered_at = sealed_at + timedelta(minutes=1)
    recorded_at = rendered_at + timedelta(minutes=1)
    sealed = h.holding.encoded(dict(input=body, input_sha256=h.holding.digest(h.holding.encoded(body)),
        lane="blind", freeze_sha256=h.check.LOCK, sealed_at=sealed_at.isoformat(),
        forecasts=dict(actual=dict(status="WAIT_EVIDENCE", counterfactual=False, reasons=["FIXTURE"], intent=None),
                       equal=dict(status="OPEN", counterfactual=True, intent=None))))
    seal = h.holding.digest(sealed)
    monkeypatch.setattr(h, "FIRST_SEAL", seal)
    receipt = h.holding.encoded(dict(seal_sha256=seal, image_sha256=h.IMAGE_SHA256, cutoff=body["cutoff"],
        sealed_at=sealed_at.isoformat(), rendered_at=rendered_at.isoformat()))
    monkeypatch.setattr(h, "RECEIPT_SHA256", h.holding.digest(receipt))
    base = dict(case_sha256=seal, public_image_sha256=h.IMAGE_SHA256, n2="OPEN_LONG", response="开多",
                recorded_at=recorded_at.isoformat(), source_sha256="b" * 64)

    official = h.holding.encoded(base)
    monkeypatch.setattr(registry, "verified_opening", lambda: (sealed, official))

    def prepare(answer, shown=receipt, expected=None):
        raw = h.holding.encoded(answer)
        return h.prepare_first_holding(sealed, raw, source.source, public_receipt=shown,
                                       answer_sha256=expected or h.holding.digest(raw))

    with pytest.raises(ValueError, match="UNREGISTERED_OWNER_OPENING"):
        prepare(base | {"source_sha256": "f" * 64})
    for change in ({"n2": "OBSERVE", "n3": "OPEN_LONG"}, {"response": "先观察"}, {"case_sha256": "a" * 64},
                   {"recorded_at": rendered_at.isoformat()}, {"recorded_at": recorded_at.replace(tzinfo=None).isoformat()},
                   {"recorded_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()}):
        candidate = h.holding.encoded(base | change)
        with pytest.raises(ValueError):
            monkeypatch.setattr(registry, "verified_opening", lambda: (sealed, candidate))
            prepare(base | change)
    duplicate = official.replace(b'{', b'{"n2":"OBSERVE",', 1)
    monkeypatch.setattr(registry, "verified_opening", lambda: (sealed, duplicate))
    with pytest.raises(ValueError, match="DUPLICATE_JSON"):
        h.prepare_first_holding(sealed, duplicate, source.source, public_receipt=receipt,
                                answer_sha256=h.holding.digest(duplicate))
    monkeypatch.setattr(registry, "verified_opening", lambda: (sealed, official))
    with pytest.raises(ValueError, match="DIGEST"):
        prepare(base, receipt + b" ")
    with pytest.raises(ValueError, match="DIGEST"):
        prepare(base, expected="a" * 64)
    assert source.entries == 0 and source.requests == []

    result = prepare(base)
    assert result["status"] == "AWAITING_ANSWER" and source.entries == 1
    assert not list(result["opening"]["projection"].values())[1]["fills"]
