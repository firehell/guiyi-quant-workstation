"""Reproduce the evidence and the explicit reviewed tally, never infer human approval."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

from scripts.research import subing_original_account_crosscheck as account
from scripts.research import subing_original_chain_check as chain
from scripts.research import subing_original_entry_study as study
from scripts.research import subing_original_evidence as evidence
from scripts.research import subing_original_factor_audit as factors
from scripts.research import subing_original_review04 as review
from scripts.research import subing_original_short_study as short

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs/research'
EXPECTED = 'bd39b91e2a9296370a57b5e3af35c5f4ccd325ebcf23da1e98b95c106da0ab64'


def tally(criteria, assessment):
    """Reconcile the explicit reviewed decisions with the fixed denominator."""
    expected = re.findall(r'^\| ([RFDHE][1-8]) \|', criteria, flags=re.M)
    scored = {}
    for label, yes, no in re.findall(r'^\| (规则|因子|决策|持仓|执行) \| ([^|]+) \| ([^|]+) \|$', assessment, flags=re.M):
        for items, status in ((yes, True), (no, False)):
            for item in items.split():
                if item == '—':
                    continue
                if item in scored or not item.startswith(dict(规则='R', 因子='F', 决策='D', 持仓='H', 执行='E')[label]):
                    raise ValueError('REVIEW_DUPLICATE_OR_MISCLASSIFIED')
                scored[item] = status
    if len(scored) != 40 or Counter(expected) != Counter(scored.keys()):
        raise ValueError('INCOMPLETE_OR_ALTERED_DENOMINATOR')
    return dict(reviewed_pass=sum(scored.values()), total=len(scored), minimum=36,
                percent=100 * sum(scored.values()) / len(scored), pending=[i for i in expected if not scored[i]])


def report():
    criteria = chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode()
    assessment = (DOCS / 'subing-original-verification-07.md').read_text()
    sources = evidence.build()
    factor = factors.replay()
    if (factor != json.loads((ROOT / 'output/subing-original-factor-audit-final.json').read_bytes())
            or factor['audit_hash'] != '596269a032a72f0ae4bb2f8aa38cd793e7370276dce9258079b68dccfe405f25'):
        raise ValueError('FACTOR_AUDIT_CHANGED')
    result = short.replay()
    original = chain.read(ROOT / 'output/subing-original-owner-review/short-discipline-study-v2.json',
                          '1b826a7e8bd651a1423403607ca2d6052eda618549135e63a0862a2bc913d06f')
    if result != json.loads(original):
        raise ValueError('SHORT_CONTROL_CHANGED')
    model, actual = study.study(study.training_cases())
    previous = json.loads((study.DEFAULT_OUTPUT / 'report.json').read_bytes())
    previous.pop('code_sha256')
    if (study.learned._json_ready(actual) != previous or model.model_sha256 != chain.chain.MODEL_SHA
            or any(d['inference']['intent'] is not None for item in actual['cases'].values()
                   for group in item['runs'].values() for d in group['decisions'])):
        raise ValueError('ENTRY_CLASSIFICATION_DRIFT')
    for lane in ('development', 'blind'):
        subprocess.run([sys.executable, '-B', '-m', 'scripts.research.subing_original_window_check', lane],
                       cwd=ROOT, stdout=subprocess.PIPE, check=True)
    if sha256(review.build().encode()).hexdigest() != sha256((review.PUBLIC / 'review-04.html').read_bytes()).hexdigest():
        raise ValueError('PUBLIC_SHEET_DRIFT')
    replay = chain.check()
    accounts = account.audit()
    return dict(rubric_sha256=EXPECTED, sources=sources['summary'], factor_hash=factor['audit_hash'],
                leave_one_out=actual['summary']['leave_one_chart_out'], jm_training=replay,
                journal_runs=len(accounts['runs']), marks=len(accounts['valuations']),
                historical_assessment=tally(criteria, assessment), new_blind_agreement=None)


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, indent=2))
