"""Account comparison for the separately sealed excursion model."""
from functools import partial
from hashlib import sha256

from scripts.research import subing_adaptive_excursion65 as peak
from scripts.research import subing_adaptive_width63 as pair

PLAN = 'e62945cf71b2fe54571cef15c15472916a3c93a1b44b5e0c9278ee71129b75f6'
MARKET = 'fab8c42404623b0854f160e7e581457cc83dc3eeed36a8951ddd6b3a847894e4'
OUTPUT = peak.OUTPUT.parent/'swing'
TRIAL = pair.Trial(OUTPUT,PLAN,'swing65',peak.POLICY,peak.PLAN,'peak')


def verify(rows, witness, scale):
    if not (witness['policy']==TRIAL.policy and witness['protocol']==TRIAL.model and
            witness['scale_hash']==scale and witness['signal_hash']==pair.w.payload_hash(rows) and
            [x['technical'] for x in witness['rows']]==rows):
        raise ValueError('SWING65_MARKET_PARITY')


def setup():
    raw = (peak.ROOT/'docs/research/subing-adaptive-swing65.md').read_bytes()
    if sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()!=PLAN:
        raise ValueError('SWING65_PROTOCOL')
    peak._check_plan()
    context = pair.setup(partial(pair.freeze,model=peak.ExcursionTape,trial=TRIAL))
    witness = pair.read(peak.OUTPUT,MARKET)
    sealed = pair.read(OUTPUT,context[-1])
    if witness['snapshot']!=context[0][0].sources or witness['archives']!=peak.coverage.PHYSICAL:
        raise ValueError('SWING65_ARCHIVES')
    verify(sealed['rows']['plain'],witness,context[-2])
    return context


def study(ids=None):
    context = setup()
    if ids is None:
        ids = pair.run_accounts(context,trial=TRIAL)
    results = pair.audit_pairs(context,ids,TRIAL)
    return pair.store(OUTPUT,dict(protocol=PLAN,proof=context[-1],market=MARKET,
                                  source=pair.PARENT,results=results,original_score=None))


if __name__=='__main__':
    print(study())
