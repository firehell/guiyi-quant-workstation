"""Single-change, laboratory-only comparison. Decisions never receive outcomes or human labels."""
from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk32 as opening
from guiyi_quant.subing_original_entry33 import BackgroundFinding, LOOKBACK_CROSSES, evaluate_background_prefix
from scripts.research import subing_original_center33 as center
from scripts.research import subing_original_combined32 as original
from scripts.research import subing_original_entry33 as entry
from scripts.research import subing_original_replay33 as longs
from scripts.research import subing_original_replay34 as shorts

POLICY = 'subing_candidate01_jm15_prior20_median_v1'
OUTPUT = center.ROOT / 'output/subing-original-evidence-34/candidate'
BASELINE = 'be1c8a33ac33e1026a17cd3cd2828c7609161bf5b13df67af96095c599933445'


def expanded(evidence):
    return (evidence.geometry == 'UNPROVEN' and evidence.reason == 'BACKGROUND_INSIDE_MEDIAN_BAND'
            and evidence.count == LOOKBACK_CROSSES and evidence.ratio is not None
            and Fraction(1, 2) < Fraction(evidence.ratio) <= 1)


def score_prior_charts():
    """Offline geometry diagnostic only, separate from trading and from blind scoring."""
    cases = center.read('c4e48038773f921b6c0dd783391b8ec9de792628a7dbe9ce44980c05597b493d')
    data = (OUTPUT.parent / 'entry/report.json').read_bytes()
    if sha256(data).hexdigest() != 'd465810fc0b1c3cb6f23874faf4ba8db0d8d9ffbe2e7b150cc01b621fa7e83ae':
        raise ValueError('CANDIDATE34_CHART_IDENTITY')
    answers = json.loads(data)
    if cases['prior_report_sha256'] != answers['input_sha256'] or cases['cases'].keys() != answers['cases'].keys():
        raise ValueError('CANDIDATE34_CHART_COHORT')
    counts, changes = Counter(), []
    for key, row in cases['cases'].items():
        answer = answers['cases'][key]
        if row['human_geometry'] != answer['human_geometry'] or row['prefix_sha256'] != answer['prefix_sha256']:
            raise ValueError('CANDIDATE34_CHART_MISMATCH')
        geometry = BackgroundFinding(**row['evaluations']['actual']['background_geometry'])
        candidate = 'NEAR' if expanded(geometry) else geometry.geometry
        if not row['human_geometry']:
            continue
        if candidate != geometry.geometry:
            changes.append(key)
        for version, outcome in [('reference', geometry.geometry), ('candidate', candidate)]:
            grade = ('ABSTAIN' if outcome == 'UNPROVEN' else
                     'MATCH' if outcome == row['human_geometry'] else 'DIFFERENCE')
            counts[f"{version}:{answer['side']}:{grade}"] += 1
    return dict(counts=counts, changed=changes, independent_score=None)


def admission(side, evidence, finding, discipline):
    if (side not in ('LONG', 'SHORT') or finding.counterfactual or finding.intent is not None
            or finding.geometry != evidence.geometry):
        raise ValueError('CANDIDATE34_REAL_VOLUME_REQUIRED')
    proposal = finding.action
    # Only the indeterminate middle band may be relaxed. Preserve every veto and abstention on missing facts.
    if (proposal == 'WAIT_EVIDENCE' and finding.reason == evidence.reason and expanded(evidence)):
        proposal = 'OPEN_' + side
    return opening.qualify_entry(proposal, discipline)


def signals():
    market = original.risk.OpeningDisciplineReplay()
    inputs = tuple(original.prior._inputs(market.work))
    rows = []
    for facts, adjacent, prefix, _ in entry._training_inputs(market.work, inputs):
        m = facts.market
        evidence, finding = evaluate_background_prefix(facts, prefix, as_of=m.confirmed_at, adjacent=adjacent)
        if (m.contract != center.CONTRACT or not center.START <= m.trading_day <= center.END
                or any(point.market.confirmed_at >= m.bar_end for point in prefix.crosses)
                or any(point.bar.confirmed_at >= m.bar_end for point in facts.prior)):
            raise ValueError('CANDIDATE34_CLOCK')
        gate = market.review(m.bar_end, side=facts.side, frequency=m.frequency)
        rows.append(dict(at=m.bar_end, side=facts.side, range_reason=gate.reason,
                         base=opening.qualify_entry(finding.action, gate), base_reason=finding.reason,
                         candidate=admission(facts.side, evidence, finding, gate),
                         ratio=evidence.ratio, last_reference=evidence.last_reference,
                         source=m.source, crossing=m.height))
    if len(rows) != 71 or len(set(r['at'] for r in rows)) != 71:
        raise ValueError('CANDIDATE34_COVERAGE')
    return rows


def compare():
    rows = signals()
    # Only after all decisions have been calculated, check alignment with the sealed batch 33 archive.
    previous = center.read(BASELINE)
    for now, old in zip(_wire(rows), previous['rows'], strict=True):
        if ((now['at'], now['side'], now['range_reason'], now['base'], now['ratio']) !=
                (old['at'], old['side'], old['range_reason'], old['entry33'], old['background']['ratio'])):
            raise ValueError('CANDIDATE34_UNPAIRED')
    accounts = replay_pair(rows)
    if accounts['base']['LONG']['summary'] != previous['accounts']['entry33']['summary']:
        raise ValueError('CANDIDATE34_BASELINE_DRIFT')
    return _wire(dict(policy=POLICY, baseline=BASELINE, scope='TRAINING_ONLY_SEPARATE_DIRECTION_ACCOUNTS',
                      signal_hash=payload_hash(rows), decisions=rows, accounts=accounts, historical=score_prior_charts()))


def replay_pair(rows, *, label_prefix=''):
    market = center.checked_market()
    accounts = {}
    for key in ('base', 'candidate'):
        label = label_prefix + ('entry33' if key == 'base' else POLICY)
        long = longs.run({r['at']: r[key] for r in rows}, run_label=label, confirmed_recovery=True)
        long['reconciliation'] = center.reconcile(long, market)
        short = shorts.run([dict(at=r['at'], action=r[key], range_reason=r['range_reason'])
                            for r in rows if r['side'] == 'SHORT'], label=label)
        accounts[key] = {'LONG': long, 'SHORT': short}
    return accounts


def store(report):
    raw = json.dumps(report, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / (sha256(raw).hexdigest() + '.json')
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('CANDIDATE34_PUBLICATION')
    return path


if __name__ == '__main__':
    result = compare()
    print(store(result))
    for group, pair in result['accounts'].items():
        for direction, account in pair.items():
            print(group, direction, account['summary'])
