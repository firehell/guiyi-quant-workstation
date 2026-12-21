import pytest

from scripts.research import subing_adaptive_audit55 as audit


@pytest.mark.parametrize('first,answer,reason,expected',[
    ('GEOMETRY_FAR','NEAR','P17_RANGE_EXIT_CONFIRMED','OPEN_LONG'),
    ('GEOMETRY_UNPROVEN','NEAR','P18_UNPROVEN','WAIT_OPENING_RANGE'),
    ('UPPER_TIMEFRAME','NEAR','P17_RANGE_EXIT_CONFIRMED','DO_NOT_OPEN'),
    ('LOCAL_SLOPE','NEAR','P17_RANGE_EXIT_CONFIRMED','DO_NOT_OPEN'),
    ('ALL_TECHNICAL_GATES_PASS','FAR','P17_RANGE_EXIT_CONFIRMED','DO_NOT_OPEN'),
])
def test_geometry_cannot_override_independent_veto(first,answer,reason,expected):
    row = dict(first=first,action='DO_NOT_OPEN',range_reason=reason)
    case = dict(technical={'half':row},human_geometry=answer,key=['LONG'])
    assert audit.given_geometry(case)==expected


def test_masked_trigger_and_residual_changes_must_be_absent_in_all_zones():
    original = dict(contract='JM2501',signal_at='2024-10-21T14:45:00+00:00')
    iso = '2024-10-21T22:45:00+08:00'
    for direct,changes in (([dict(contract='JM2501',signal=iso)],[]),([],[original])):
        with pytest.raises(ValueError,match='STILL_ACTIVE'):
            audit.check_removed(dict(direct=direct,changes=changes),original)
    audit.check_removed(dict(direct=[dict(contract='JM2505',signal=iso)],changes=[]),original)


def test_rebuild_diagnostics_and_check_all_masked_trade_paths(tmp_path,monkeypatch):
    source = audit.OUTPUT
    store = audit.w.base.entry.store
    monkeypatch.setattr(audit.w.base.entry,'store',lambda target,value: store(tmp_path,value))
    key = 'b517802fc9109642b09385b073aa8fdd6196a601527ddf6c54ccdb7e12f01ad2'
    assert audit.evaluate(key).stem=='519ed61c502ddee5f778ca6c266f6993bae8fef3f1225ab570ad4fcd59f2b358'
    rows = audit.short.holding53.read(source,key)['rows']
    assert len(rows)==17 and all(not r['unrelated'] for r in rows)
    groups = audit.protocol()
    with pytest.raises(ValueError,match='MISSING_PAIR'):
        audit.concentration(groups,rows[:-1]+[rows[0]])
