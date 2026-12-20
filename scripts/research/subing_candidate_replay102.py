"""Historical batch 102 signal checks only. New runs belong to Backtest Center."""

from hashlib import sha256

from scripts.research import subing_original_replay89 as prior

base, chain = prior.base, prior.chain
wire, digest = prior.wire, prior.digest
ARCHIVE = '3ab9edcab1693afb3bcc713adb22e4fa127d9f11d1687994f3bde45780b71ccf'
PLAN = '2657d8fffeaab4fd30cb9d74c4dcc92934fb8611ddfda2f766ae38f198b39068'
VERSION = 'subing_candidate102_jm15_trend_accounts_v1'
VETO = 'CANDIDATE102_TREND_VETO'
VERSIONS = ('V0', 'V1', 'V2', 'V3', 'V4')


def check(ok, code):
    if not ok:
        raise ValueError('CANDIDATE102_' + code)


def protocol():
    raw = (chain.ROOT / 'docs/research/subing-candidate-replay102.md').read_bytes()
    head, sep, _ = raw.partition('\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest() == PLAN, 'PLAN')
    prior.protocol()


def openings(rows):
    return [row for row in rows if row['action'].startswith('OPEN_')]


def key(row):
    return row['contract'], row['side'], row['at']


def validate_trend(rows, witnesses):
    check(rows.keys() == witnesses.keys(), 'TREND_SCOPE')
    for stamp, baseline in rows.items():
        witness = witnesses[stamp]
        allow = witness['allow']
        check(stamp == baseline['at'] and stamp.tzinfo is not None
              and key(witness) == key(baseline) and witness['source'] == baseline['source']
              and stamp < witness['confirmed_at'] == baseline['confirmed_at'], 'TREND_IDENTITY')
        check(allow.keys() == set(VERSIONS) and all(type(x) is bool for x in allow.values())
              and allow['V0'] and (not allow['V3'] or allow['V2'])
              and (not allow['V4'] or allow['V2']), 'TREND_PERMISSION')


def filtered_rows(rows, witnesses, version):
    """Produce a sealed technical stream before any account examines an entry."""
    effective = {}
    for stamp, row in rows.items():
        if row['action'].startswith('OPEN_') and not witnesses[stamp]['allow'][version]:
            evidence = digest((row['evidence'], PLAN, version, witnesses[stamp]))
            row = dict(row, action='DO_NOT_OPEN', reason=VETO, evidence=evidence)
        effective[stamp] = row
    return effective


def check_applications(report, expected):
    check(report['signal_decisions'] == wire(list(expected.values()))
          and report['signals'] == digest(report['signal_decisions']), 'SIGNAL_STREAM')
    admitted = openings(report['signal_decisions'])
    check(len(admitted) == len(report['preflight']) == len(report['attempts']), 'APPLICATION_COUNT')
    for row, attempt, review in zip(admitted, report['attempts'], report['preflight'], strict=True):
        check(key(row) == key(attempt) == key(review) and row['frequency'] == '15m'
              and row['geometry'] == 'NEAR' and row['range_reason'] == base.discipline.P17
              and row['action'] == 'OPEN_' + row['side']
              and row['confirmed_at'] == attempt['known_at'] == review['known_at']
              and row['evidence'] == attempt['evidence'], 'APPLICATION_IDENTITY')


if __name__ == '__main__':
    raise SystemExit('第 102 批仅保留历史核验。新回测仅使用回测中心已准入的策略和撮合能力。')
