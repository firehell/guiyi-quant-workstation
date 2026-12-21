from types import SimpleNamespace

from scripts.research import subing_adaptive_short54 as study


def test_management_uses_49b_only_for_the_registered_15m_scope(monkeypatch):
    replay = object.__new__(study.ManagementReplay)
    marker = object()
    calls = []

    def candidate(self, frame, adverse):
        calls.append(('candidate', frame.bar.frequency, adverse))
        return 'candidate'

    def original(self, frame, adverse):
        calls.append(('original', frame.bar.frequency, adverse))
        return 'original'

    monkeypatch.setattr(study.exit49.ManagementReplay, '_short', candidate)
    monkeypatch.setattr(study.base.management.ManagementReplay, '_short', original)
    for period in ('15m', '30m', '60m'):
        frame = SimpleNamespace(bar=SimpleNamespace(frequency=period))
        assert replay._short(frame, marker) == ('candidate' if period == '15m' else 'original')
    assert calls == [('candidate', '15m', marker), ('original', '30m', marker), ('original', '60m', marker)]


def test_trade_diffs_ignore_run_ids_and_fill_sequence_but_keep_exit_reasons():
    a = dict(contract='JM2501', side='SHORT', action='CLEAR', quantity=2, price='1350', fee='12', fee_kind='close',
             gross='480', fill_at='2024-10-22T13:01:00+00:00', trading_day='2024-10-23',
             decision_id='original:decision:1', fill_id='original:fill:4')
    b = dict(a, decision_id='candidate:decision:20', fill_id='candidate:fill:25')
    reason = ['B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21']
    first = SimpleNamespace(exits={a['decision_id']: {'reasons': reason}})
    second = SimpleNamespace(exits={b['decision_id']: {'reasons': reason}})
    assert study.fill_semantics([a], first) == study.fill_semantics([b], second)
    second.exits[b['decision_id']]['reasons'] = [study.exit49.THIRD]
    assert study.fill_semantics([a], first) != study.fill_semantics([b], second)
