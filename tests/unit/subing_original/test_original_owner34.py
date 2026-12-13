from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_full_bar34 as clock
from scripts.research import subing_original_owner34 as owner


def test_only_first_full_upper_bar_is_presented_after_handover():
    result = owner.reviewed_path()
    assert result == dict(conditional={'MATCH': 6}, independent={'NO_MODEL_POSITION': 6},
                          seal=owner.NEXT_SEAL, reviewed=6, pending=7)
    root = owner.follow.OUTPUT / owner.opening.digest
    answer = (root / 'answer-0006.json').read_bytes()
    assert json.loads(answer)['handover_to'] == '30m'
    old = json.loads(owner.intake.read(root / 'step-0007.json', clock.OVERLAP))
    current = json.loads(owner.intake.read(root / 'step-0007-t5.json', owner.NEXT_SEAL))
    assert old['parent'] == current['parent'] == sha256(answer).hexdigest()
    assert current['policy']['predecessor_only'] == clock.OVERLAP
    assert old['locked_at'] < current['locked_at']
    assert len(old['packet']['minutes']) == 15 and len(current['packet']['minutes']) == 30
    with pytest.raises(ValueError, match='T5_FIRST_FULL_CLOCK'):
        clock.first_full(old['packet'], old['packet'])
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(render=clock.OVERLAP)
    chart = (root / 'public/0007-t5.html').read_text()
    assert all(k not in chart for k in ('forecast', 'given_owner_position', 'autonomous_model_decision'))
