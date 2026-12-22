import runpy

import pytest

from scripts.research import subing_jm_atr as study


def signal():
    return dict(contract="JM2205", at="2022-01-06T06:15:00+00:00", known60="2022-01-06T05:30:02+00:00",
                side="LONG", color="SHORT", wait=0, v2=True)


@pytest.mark.parametrize("decision,accepted", [(True, True), (False, False), (None, True)])
def test_archived_atr_entry_flags(decision, accepted):
    row = signal()
    facts = {"JM2205@1641449700": ["未知", decision, False, False]}
    assert study.atr_entries([row], facts) == ([row] if accepted else [])
    assert study.atr_entries([dict(row, side="SHORT", color="LONG")], {}) == []


def test_unknown_is_not_the_same_as_missing_or_another_product():
    row = signal()
    for changed in (row, dict(row, contract="I2205"), dict(row, known60=row["at"]), dict(row, wait=1)):
        with pytest.raises(ValueError, match="SUBING_ATR_"):
            study.atr_entries([changed], {})
    with pytest.raises(ValueError, match="SUBING_ATR_EVIDENCE"):
        study.atr_entries([row], {"JM2205@1641449700": ["未知", "false", False, False]})


@pytest.mark.parametrize("name", ["subing_jm_v257", "subing_v5_batch", "subing_v5_transfer"])
def test_archived_dispatchers_stop_before_native_startup(name):
    with pytest.raises(SystemExit, match="SUBING_STUDY_ARCHIVED"):
        runpy.run_path(str(study.OUTPUT.parent / "scripts/research" / (name + ".py")), run_name="__main__")


def test_missing_research_evidence_does_not_use_a_different_window(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "OUTPUT", tmp_path)
    with pytest.raises(ValueError, match="SUBING_ATR_MISSING"):
        study.read_account("holdout", 1)
