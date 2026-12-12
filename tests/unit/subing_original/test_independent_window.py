import json

import pytest

from scripts.research import subing_original_window as window


def test_capture_keeps_all_missing_days_and_stops_before_later_blind_dates(tmp_path, monkeypatch):
    monkeypatch.setattr(window, 'verified_model', lambda *args: 'model')
    monkeypatch.setattr(window, 'predict', lambda model, case: {'status': 'WAIT_EVIDENCE'})
    calls = []

    def fetch(key, *, cases, protocol_hash, **kwargs):
        assert cases[key].isoformat() == key and protocol_hash == window.PROTOCOL_SHA
        calls.append(key)
        return dict(case=key, trading_day=key, protocol_sha256=protocol_hash, cutoff=key+'T11:30:00+08:00',
                    status='DATA_INSUFFICIENT' if len(calls) == 1 else window.seal.HAS_CASE)

    for _ in range(2):
        window.capture('blind', 'locked', output=tmp_path, fetch=fetch)
        assert calls == ['2026-04-13', '2026-04-14']
    path = tmp_path / 'blind' / '2026-04-14.json'
    with pytest.raises(ValueError, match='PUBLIC_PREVIEW'):
        window.render('other', output=tmp_path)
    row = json.loads(path.read_bytes())
    row['forecasts']['status'] = 'OPEN'
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match='SEAL_DRIFT'):
        window.capture('blind', 'locked', output=tmp_path, fetch=fetch)


def test_refuse_unpinned_freeze_and_duplicate_write(tmp_path):
    path = tmp_path / 'freeze.json'
    window.seal.publish(path, b'first')
    with pytest.raises(FileExistsError):
        window.seal.publish(path, b'second')
    assert path.read_bytes() == b'first'
    with pytest.raises(ValueError, match='FROZEN_INPUT'):
        window.verified_model(tmp_path, 'other')


def test_reject_signal_outside_the_selected_calendar_day(tmp_path):
    day = '2026-04-13'
    bad = dict(case=day, trading_day=day, status=window.seal.HAS_CASE, cutoff='2026-04-14T11:30:00+08:00',
               protocol_sha256=window.PROTOCOL_SHA)
    with pytest.raises(ValueError, match='WINDOW_DAY'):
        window._record(tmp_path, day, 'freeze', None, 'prev', lambda *a, **kw: bad)
    assert not (tmp_path / f'{day}.json').exists()
