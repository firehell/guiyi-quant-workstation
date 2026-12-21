"""Old, already reviewed candles only. None of these receipts enter the independent intake."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest

from scripts.research import subing_original_follow as follow
from tests.unit.subing_original.test_original_blind_holding18 import OpenedPrefix, opened


class History(OpenedPrefix):
    def __init__(self):
        data = opened._read_tape(follow.h.OUTPUT)
        super().__init__(data)
        self.rows.update({m.execution.bar.bar_end: m for m in data[3]})
        self.contexts = {}
        for ix in range(1, 4):
            file = follow.h.case_directory(follow.h.OUTPUT, self.case["case"]) / f"step-{ix:04d}.json"
            entry = json.loads(file.read_bytes())
            self.contexts[follow._time(entry["cutoff"])] = entry["contexts"]["15m"]
        self.limit = self.target
        self.opens = 0

    @contextmanager
    def source(self):
        self.opens += 1
        yield self

    def next_endpoint(self, frequency, day, after):
        assert frequency.value in ("15m", "1m")
        table = self.contexts if frequency.value == "15m" else self.rows
        at = min(end for end in table if end > after)
        return at, self.rows[at].execution.bar.trading_day

    def minute(self, end, day):
        assert end <= self.limit
        return super().minute(end, day)

    def context(self, frequency, day, cutoff):
        assert cutoff <= self.limit and frequency.value == "15m"
        self.requests.append(("15m", cutoff))
        rows = self.contexts[cutoff]
        return rows, dict(rank1=follow.h.CONTRACT, prefix_sha256=follow.h.digest(follow.h.encoded(rows)))


@pytest.fixture
def old(tmp_path, monkeypatch):
    source = History()
    monkeypatch.setattr(follow, "TRANSCRIPTS", tmp_path / "source")
    identity = dict(source.identity, question_number=1, entry_recorded_at="2026-03-04T00:00:00+00:00",
                    owner_source_sha256="e"*64)
    opening = source.case, source.model, identity, {"status": source.model["status"]}
    return source, (tmp_path / "isolated", opening)


def receipt(page, num, **kwargs):
    folder = follow.h.case_directory(follow.h.OUTPUT, "2026-03-02")
    raw = json.loads((folder / f"answer-{num:04d}.json").read_bytes())["owner_response"].encode()
    sha = follow.h.digest(raw)
    follow.start._once(follow.TRANSCRIPTS / f"{sha}.txt", raw)
    return follow.Answer(page["sha256"], page["rendered"], sha, datetime.now(UTC), "HOLD", **kwargs)


def test_unregistered_route_has_no_market_or_output(tmp_path, monkeypatch):
    from scripts.research import subing_original_entry_path as entries
    monkeypatch.setattr(follow.start.owner, "RECEIPTS", ())
    monkeypatch.setattr(entries, "RECEIPTS", ())
    monkeypatch.setattr(follow, "ANSWERS", ())
    monkeypatch.setattr(follow, "OUTPUT", tmp_path)
    monkeypatch.setattr(follow.h, "readonly_source", lambda *a: pytest.fail("market accessed"))
    assert follow.capture() == follow.report()
    assert follow.report()["status"] == "WAIT_FOR_INDEPENDENT_N2"
    with pytest.raises(ValueError, match="NO_REGISTERED"):
        follow.render("e"*64)
    assert not list(tmp_path.iterdir())


def test_opened_march_first_two_replies_unlock_one_bar_each_and_never_an_independent_entry(old):
    source, args = old
    folder, _ = args
    entries = []
    for n in range(1, 4):
        source.limit = sorted(source.contexts)[n-1]
        result = follow._walk(*args, entries, source.source, write=True)
        assert result["status"] == "AWAITING_ANSWER" and result["number"] == n
        assert source.opens == n and source.requests[-1] == ("15m", source.limit)
        assert not (folder / f"step-{n+1:04d}.json").exists()
        assert not (folder / "public" / f"{n:04d}.html").exists()
        again = follow._walk(*args, entries, source.source, write=True)
        assert result == again and source.opens == n
        with pytest.raises(ValueError, match="RENDER_SEAL"):
            follow._walk(*args, entries, source.source, publish_seal="d"*64)
        public = follow._walk(*args, entries, source.source, publish_seal=result["sha256"])
        html = Path(public["page"]).read_text()
        assert "JM2605" in html and "data:image/svg+xml;base64," in html
        assert not any(key in html for key in ("HOLD", "forecast", "autonomous", "decision", "script>"))
        assert public == follow._walk(*args, entries, source.source, publish_seal=result["sha256"])
        assert source.opens == n
        if n < 3:
            entries.append(receipt(public, n))
    assert result["independent"] == {"NO_MODEL_POSITION": 2}
    assert result["conditional"] == {"MATCH": 2}
    assert not result["complete_chain"] and not result["independent_chain"]
    with pytest.raises(ValueError, match="MISSING_REGISTERED"):
        follow._walk(*args, entries[:-1], source.source, write=True)
    assert source.opens == 3


def test_reply_requires_the_exact_public_view_original_text_and_clock(old):
    source, args = old
    seal = follow._walk(*args, (), source.source, write=True)["sha256"]
    public = follow._walk(*args, (), source.source, publish_seal=seal)
    first = receipt(public, 1)
    for wrong in (replace(first, seal="0"*64), replace(first, rendered="0"*64),
                  replace(first, recorded_at=first.recorded_at - timedelta(days=1)),
                  replace(first, recorded_at=first.recorded_at + timedelta(days=1)),
                  replace(first, transcript="../x"), replace(first, quantity=1),
                  replace(first, action="REDUCE", quantity=4), replace(first, handover_to="60m")):
        with pytest.raises(ValueError):
            follow._walk(*args, (wrong,), source.source, write=True)
    assert source.opens == 1
    (follow.TRANSCRIPTS / (first.transcript + ".txt")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="TRANSCRIPT"):
        follow._walk(*args, (first,), source.source, write=True)
    Path(public["page"]).write_bytes(b"wrong chart")
    with pytest.raises(ValueError, match="EXISTING_CONFLICT"):
        follow._walk(*args, (first,), source.source, write=True)
    assert source.opens == 1


@pytest.mark.parametrize("stop", ["SEEN", "UNSURE"])
def test_seen_or_unsure_never_opens_the_following_bar(old, stop):
    source, args = old
    seal = follow._walk(*args, (), source.source, write=True)["sha256"]
    public = follow._walk(*args, (), source.source, publish_seal=seal)
    item = receipt(public, 1)
    blocked = replace(item, seen=True) if stop == "SEEN" else replace(item, action=stop)
    result = follow._walk(*args, (blocked,), source.source, write=True)
    assert result["status"] == stop and not result["reviewed"] and source.opens == 1
    with pytest.raises(ValueError, match="EXISTING_CONFLICT"):
        follow._walk(*args, (item,), source.source, write=True)
    assert source.opens == 1


def test_compare_reduction_handover_and_abstention():
    answer = {"action": "REDUCE", "quantity": 1, "handover_to": None}
    exit_ = dict(status="EXIT_INTENT", exit=dict(action="REDUCE", quantity=1))
    assert follow._compare(exit_, answer) == "MATCH"
    assert follow._compare(exit_, dict(answer, quantity=2)) == "DIFFERENCE"
    change = dict(status="HANDOVER", handover=dict(period={"active_frequency": "30m"}))
    assert follow._compare(change, dict(action="HOLD", quantity=None, handover_to="30m")) == "MATCH"
    assert follow._compare(change, dict(action="HOLD", quantity=None, handover_to=None)) == "DIFFERENCE"
    assert follow._compare(dict(status="EXIT_PENDING"), answer) == "UNFILLED"
    assert follow._compare(dict(status="WAIT_EVIDENCE"), answer) == "ABSTAIN"


def test_synthetic_clear_stops_at_fill_and_replays_without_market_access(old):
    source, args = old
    seal = follow._walk(*args, (), source.source, write=True)["sha256"]
    page = follow._walk(*args, (), source.source, publish_seal=seal)
    content = b"synthetic early exit for testing only"
    sha = follow.h.digest(content)
    follow.start._once(follow.TRANSCRIPTS / f"{sha}.txt", content)
    answer = follow.Answer(seal, page["rendered"], sha, datetime.now(UTC), "CLEAR")
    # The archived execution clock allows the synthetic exit at 13:47, not 13:46.
    source.limit += timedelta(minutes=2)
    done = follow._walk(*args, (answer,), source.source, write=True)
    assert done["status"] == "FLAT" and done["complete_chain"] and not done["independent_chain"]
    assert not done["includes_reduction_or_handover"]
    fills = done["final"]["2026-03-02-holding-owner"]["fills"]
    assert [f["action"] for f in fills] == ["OPEN", "CLEAR"]
    assert follow._time(fills[-1]["fill_at"]) == source.limit
    assert source.requests[-1] == ("1m", source.limit)
    assert done == follow._walk(*args, (answer,), source.source)
    assert source.opens == 2


def test_equal_quantity_cannot_erase_a_previous_divergence():
    position = dict(basis="15m", quantity=4, confirmed_previous_low_count=0, pending=None)
    decision = dict(status="HOLD")
    forecasts = dict(owner_position=position, autonomous_model_position=position, owner_confirmed_previous_low_count=0,
                     given_owner_position=decision, autonomous_model_decision=decision)
    packet = dict(cutoff="2026-03-02T13:45:00+08:00", forecast=forecasts)
    reply = dict(action="HOLD", quantity=None, handover_to=None)
    assert follow._comparison(packet, reply)["independent"] == "MATCH"
    compared = follow._comparison(packet, reply, diverged=True)
    assert compared["independent"] == "DIVERGED_HISTORY" and compared["conditional"] == "MATCH"
    position["confirmed_previous_low_count"] = 1
    forecasts["owner_confirmed_previous_low_count"] = 2
    compared = follow._comparison(packet, reply)
    assert compared["independent"] == "MATCH"
    assert compared["owner"]["confirmed_previous_low_count"] == 2
    assert position["confirmed_previous_low_count"] == 1
    position["confirmed_previous_low_count"] = None
    forecasts["owner_confirmed_previous_low_count"] = 0
    assert follow._comparison(packet, reply)["owner"]["confirmed_previous_low_count"] is None


def test_registered_long_reports_preparation_without_advancing_market(old, monkeypatch):
    from scripts.research import subing_original_entry_path as entries

    source, (folder, opening) = old
    monkeypatch.setattr(follow, "OUTPUT", folder)
    monkeypatch.setattr(follow, "ANSWERS", {})
    monkeypatch.setattr(entries, "RECEIPTS", ())
    monkeypatch.setattr(entries, "_first", lambda: entries._State("PREPARE_FOUR_LOT_REPLAY", opening=opening))
    monkeypatch.setattr(follow.h, "readonly_source", lambda *a: pytest.fail("market accessed"))
    assert follow.report()["status"] == "PREPARE_FOUR_LOT_REPLAY"
    assert not folder.exists() and source.opens == 0


def test_march_archive_only_proves_conditioned_decisions():
    from scripts.research.subing_original_follow_check import replay

    result = replay()
    assert result["independent_score"] is None and not result["model_fills"]
    assert [c["conditional"] for c in result["comparisons"]] == ["MATCH"] * 9
    assert [c["independent"] for c in result["comparisons"]] == ["NO_MODEL_POSITION"] * 9
    assert [f["action"] for f in result["actual_owner_simulation"]] == ["OPEN", "CLEAR"]


def test_rejected_order_can_resume_only_after_proving_both_books_empty(old, monkeypatch):
    from scripts.research import subing_original_entry_path as entries
    from tests.unit.subing_original.test_pending_open import OpenedMinutes

    source = OpenedMinutes(opened._read_tape(follow.h.OUTPUT), reject="13:32")
    _, (folder, opening) = old
    question = dict(number=1, day="2026-03-02", case_sha256=opening[2]["case_sha256"],
                    assessment={k: dict(status="PENDING") for k in ("actual", "near", "equal")})
    state = entries._State("PREPARE_FOUR_LOT_REPLAY", (question,), opening=opening)
    monkeypatch.setattr(entries, "_first", lambda: state)
    monkeypatch.setattr(entries, "RECEIPTS", ())
    monkeypatch.setattr(follow, "OUTPUT", folder)
    monkeypatch.setattr(follow, "ANSWERS", {})
    monkeypatch.setattr(follow.h, "readonly_source", lambda *a: source.source())
    monkeypatch.setattr(entries, "_capture", lambda s: dict(status="NEXT_ENTRY", first=s.next_leg.days[0].isoformat()))
    result = follow.capture()
    assert result["status"] == "NEXT_ENTRY" and result["first"] == "2026-03-03"
    assert not result["completed"] and not result["complete_chain"]
    assert len(result["unfilled"]) == 1
    assert follow._time(result["unfilled"][0]["unfilled_until"]) == source.at("13:32")
    assert source.price_reads[-1] == ("1m", source.at("13:32"))
    monkeypatch.setattr(follow.h, "readonly_source", lambda *a: pytest.fail("market reopened"))
    assert follow.capture() == result
    file = folder / opening[2]["entry_owner_sha256"] / "resolved.json"
    saved = json.loads(file.read_bytes())
    saved["packet"]["opening"]["projection"]["2026-03-02-holding-owner"]["pending_open"] = True
    file.write_bytes(follow.h.encoded(saved))
    with pytest.raises(ValueError, match="UNPROVEN_ZERO_EXPOSURE"):
        follow.capture()
