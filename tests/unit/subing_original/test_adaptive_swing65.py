import pytest

from scripts.research import subing_adaptive_swing65 as s


def test_independent_market_binding_checks_technical_rows_and_policy():
    row = dict(action='WAIT_OPENING_RANGE')
    witness = dict(policy=s.TRIAL.policy,protocol=s.TRIAL.model,scale_hash='scale',
                   signal_hash=s.pair.w.payload_hash([row]),rows=[dict(technical=row)])
    s.verify([row],witness,'scale')
    for key in witness:
        with pytest.raises(ValueError,match='MARKET_PARITY'):
            s.verify([row],dict(witness,**{key:[] if key=='rows' else 'wrong'}),'scale')
