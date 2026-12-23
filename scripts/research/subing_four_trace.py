"""Rebuild submitted calibration cards. Only this reader sees the owner's decisions."""
from decimal import Decimal as D
from statistics import median

from scripts.research import subing_entrylab_diagnose as source
from scripts.research import subing_four_signals as signals
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_report import old, prior_study, read, study, unique_proof


def cards():
    prior = prior_study()
    score, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    check(score == prior['original'], 'CALIBRATION_IDENTITY')
    for item in groups['blind']:
        c = item['card']
        p = ''.join(ch for ch in c['contract'] if ch.isalpha()).lower()
        record, _ = source.read_rules(prior, 'forward', p, 1)
        report = record['result']['report']
        row, = [e for e in report['filters'] if e['contract'] == c['contract'] and e['at'] == c['at']
                and e['frequency'] == c['frequency'] and e['side'] == c['side']]
        check(row['source'] == item['model']['source'] and row['kind'] == 'CROSS', 'CARD_JOIN')
        yield c, row, item['owner']


def diagnostics(c, e):
    rows = c['candles']
    a, b = rows[-2:]
    cross = study.rules.cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea']))
    height = D(str(cross.height))
    envelope = max(abs(D(str(r[k]))) for r in rows for k in ('dif', 'dea'))
    tick, tr = D(e['band']['tick']), D(e['band']['mean_tr'])
    p = e['structure']
    volume = D(b['volume'])

    def f(x):
        return str(round(x, 3))

    return dict(price=b['close'], ema=f(D(b['ema'])), tick=str(tick), gap=f((D(b['close'])-D(b['ema']))/tick),
                cross=f(height), tr=f(tr), normalized=f(height/tr), visible=f(height/envelope),
                per_mille=f(height*1000/D(b['close'])), since=f(volume/D(a['volume'])),
                typical=f(volume/median(D(r['volume']) for r in rows[-21:-1])),
                box=[p[k] for k in ('box_low', 'box_high', 'in_box', 'break_status')],
                level=[p[k] for k in ('recent_high', 'recent_low', 'space_' + e['side'].lower())],
                stage=[p[k] for k in ('trend', 'stage', 'divergence', 'confirmed_divergence')])


def cross_only(c, e):
    """Check the answered instant using its earlier bounded VWAP. No account simulation."""
    spec = signals.joint
    p = ''.join(ch for ch in c['contract'] if ch.isalpha()).lower()
    folder = spec.ROOT / 'forward' / p
    _, proof = unique_proof(folder, window='forward', product=p, pins=spec.pins(),
                            study_protocol=spec.protocol(), audit=study.old.audit_pins())
    record, _ = read(folder, proof['runs'][2 * spec.ARMS.index('discretion')])
    row, = [x for x in record['result']['report']['filters'] if x['source'] == e['source']
            and x['frequency'] == e['frequency'] and x['at'] == e['at']]
    rows = c['candles']
    a, b = rows[-2:]
    h = study.rules.cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea'])).height
    position = signals.classify(D(str(h)), D(b['close']), row['band']['mean_tr'], row['rank_near'])
    activity = dict(median=str(median(D(r['volume']) for r in rows[-21:-1])))
    view = signals.inspect(row, dict(verdict=position), activity, row['bound'])
    path, rejects = signals.route(row, view)
    return position, path, rejects


def main():
    for c, e, owner in cards():
        d = diagnostics(c, e)
        print(c['case'], c['contract'], c['frequency'], c['side'], c['at'], owner['geometry'], owner['action'],
              e['rank_near'], e['price_near'], e['initial_reason'], e['reason'], e['opening'], e['turns'])
        print(' '.join(f'{k}={v}' for k, v in d.items() if k not in ('box', 'level', 'stage')))
        print(d['box'], d['level'], d['stage'], e['facts']['supports'], e['impulse'])
        print('CALIBRATION', c['case'], *cross_only(c, e))


if __name__ == '__main__':
    main()
