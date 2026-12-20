from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from app.backtest_center.rank1_replay import (
    PriorMarket, Rank1Candidate, REPLAY_INDEX, REPLAY_POLICY, read_approved_reconstructions, read_reconstructions,
    reconstruct,
)


UTC = timezone.utc


def market(day, values):
    return PriorMarket(
        product="fu", trading_day=day, closes_at=datetime.combine(day, datetime.min.time(), UTC),
        candidates=tuple(Rank1Candidate(code, volume, interest, "a" * 64) for code, volume, interest in values),
    )


def test_split_leaders_keep_the_causally_proved_incumbent_or_select_volume():
    source_day = date(2025, 1, 6)
    a, b, c = "FU2502", "FU2503", "FU2504"
    rows = ((a, 17, 30), (b, 20, 15), (c, 5, 5))
    opening = datetime.combine(source_day + timedelta(days=1), datetime.min.time(), UTC)
    candidate = market(source_day, rows)
    assert reconstruct(candidate, opening, incumbent=a) == a
    assert reconstruct(candidate, opening, incumbent=c) == b
    assert reconstruct(candidate, opening, incumbent=None) is None


def test_double_winner_can_reseed_and_ties_or_non_prior_facts_do_not_select():
    source_day = date(2025, 1, 6)
    a, b = "FU2502", "FU2503"
    opening = datetime.combine(source_day + timedelta(days=1), datetime.min.time(), UTC)
    assert reconstruct(market(source_day, ((a, 20, 20), (b, 15, 15))), opening, incumbent=None) == a
    assert reconstruct(market(source_day, ((a, 20, 20), (b, 20, 15))), opening, incumbent=b) is None
    facts = market(source_day, ((a, 20, 20), (b, 15, 15)))
    assert reconstruct(facts, facts.closes_at, incumbent=b) is None


def test_replay_requires_the_full_dated_universe_and_a_contiguous_predecessor(tmp_path):
    a, b = "FU2502", "FU2503"
    file = tmp_path / "fu.json"

    def day(target, prior, scores):
        return {"trading_day": target, "source_day": prior, "source_closed_at": f"{prior}T07:00:00+00:00",
                "source_sessions_sha256": "b" * 64,
                "first_session_open": f"{prior}T13:00:00+00:00",
                "candidates": [[code, volume, interest, "a" * 64] for code, volume, interest in scores]}

    initial = day("2025-01-07", "2025-01-06", ((a, 20, 20), (b, 15, 15)))
    split = day("2025-01-08", "2025-01-07", ((a, 15, 20), (b, 20, 15)))
    skipped = day("2025-01-10", "2025-01-09", ((a, 15, 20), (b, 20, 15)))
    source = {"policy": REPLAY_POLICY, "product": "fu", "universe": [[code, "2024-01-01", "2025-02-01"]
              for code in (a, b)], "days": [initial, split, skipped]}
    file.write_text(json.dumps(source))
    results = read_reconstructions(file, "fu")
    assert [(str(key), proof.contract) for key, proof in results.items()] == [("2025-01-07", a), ("2025-01-08", a)]
    index = tmp_path / REPLAY_INDEX
    index.write_text(json.dumps({"policy": REPLAY_POLICY, "products": {"fu": sha256(file.read_bytes()).hexdigest()}}))
    pin = sha256(index.read_bytes()).hexdigest()
    assert read_approved_reconstructions(tmp_path, pin, "fu") == results
    file.write_text(json.dumps({**source, "days": [initial]}))
    assert read_reconstructions(file, "fu") == {date(2025, 1, 7): results[date(2025, 1, 7)]}
    with pytest.raises(ValueError, match="BACKTEST_RANK1_REPLAY_INVALID"):
        read_approved_reconstructions(tmp_path, pin, "fu")
    initial["candidates"].pop()
    file.write_text(json.dumps(source))
    with pytest.raises(ValueError, match="BACKTEST_RANK1_REPLAY_INVALID"):
        read_reconstructions(file, "fu")


def test_cffex_expiry_filter_keeps_complete_prior_facts_in_identity(tmp_path):
    from app.backtest_center.rank1_replay import CFFEX_REPLAY_POLICY

    old, successor = 'IC2602', 'IC2603'
    row = {'trading_day': '2026-02-24', 'source_day': '2026-02-13',
           'source_closed_at': '2026-02-13T07:00:00+00:00', 'first_session_open': '2026-02-24T01:30:00+00:00',
           'source_sessions_sha256': 'b' * 64,
           'candidates': [[old, 30, 20, 'a' * 64], [successor, 20, 30, 'c' * 64]]}
    data = {'policy': CFFEX_REPLAY_POLICY, 'product': 'ic', 'days': [row],
            'universe': [[old, '2025-08-01', '2026-02-24'], [successor, '2025-09-01', '2026-03-20']]}
    source = tmp_path / 'ic.json'
    source.write_text(json.dumps(data))
    outcome = read_reconstructions(source, 'ic', policy=CFFEX_REPLAY_POLICY)[date(2026, 2, 24)]
    assert outcome.contract == successor and outcome.policy == CFFEX_REPLAY_POLICY
    row['candidates'][0][1] = 31
    source.write_text(json.dumps(data))
    assert read_reconstructions(source, 'ic', policy=CFFEX_REPLAY_POLICY)[outcome.trading_day].evidence_sha256 != outcome.evidence_sha256
    row['candidates'].pop(0)
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='BACKTEST_RANK1_REPLAY_INVALID'):
        read_reconstructions(source, 'ic', policy=CFFEX_REPLAY_POLICY)


def test_cffex_directory_requires_reviewed_content_and_rechecks_before_read(tmp_path, monkeypatch):
    from app.backtest_center import rank1_replay

    index = tmp_path / REPLAY_INDEX
    index.write_text(json.dumps({"policy": rank1_replay.CFFEX_REPLAY_POLICY, "products": {}}))
    with pytest.raises(ValueError, match="BACKTEST_RANK1_REPLAY_INVALID"):
        rank1_replay.approved_index_digest(tmp_path)
    checksum = sha256(index.read_bytes()).hexdigest()
    monkeypatch.setattr(rank1_replay, "_CFFEX_INDEX_PINS", frozenset({checksum}))
    assert rank1_replay.approved_index_digest(tmp_path) == checksum
    index.write_bytes(index.read_bytes() + b" ")
    with pytest.raises(ValueError, match="BACKTEST_RANK1_REPLAY_INVALID"):
        read_approved_reconstructions(tmp_path, checksum, "ic")
