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


def first_fold_scope_check():
    """Check necessary conditions for entry, without consuming old A-H decisions or simulating an account."""
    from scripts.research import subing_original_feature_profiles as profiles

    directory = ROOT / 'output/subing-phase2-s03-fold01-training'
    training, _ = profiles.read_training(directory)
    if training['training_hash'] != '41d19c6b395b5a4bab084e9d1b5516d81c3f9c09291104e2896f2d5ba84f1178':
        raise ValueError('FIRST_FOLD_TRAINING_DRIFT')
    frozen = study.learned.load_entry_model(json.loads(chain.chain.MODEL.read_bytes()),
                                            expected_sha256=chain.chain.MODEL_SHA)
    models = {p.scope: p for p in frozen.profiles}
    cells, unmatched, unsupported = set(), 0, Counter()
    for product in profiles.TRADING_PRODUCTS:
        for event in profiles.read_events(directory, product, training['event_hashes'][product],
                                          training['training_source'][product]):
            scope = study.ChartScope(product, event['frequency'], event['side'])
            cells.add(scope)
            if scope not in models:
                unmatched += 1
                continue
            model = models[scope]
            geometry = model.geometry
            height = profiles.decimal(event['factor_frame']['crossing_height'])
            if (not height or not height.is_finite() or not geometry or model.volume_rules
                    or any(g.near_through is not None or g.far_from is not None for g in geometry)):
                raise ValueError('FIRST_FOLD_NEEDS_EVENT_LEVEL_REVIEW')
            unsupported[f'{product}/{scope.frequency}/{scope.side}'] += 1
    return dict(observed_scopes=len(cells), events=unmatched + sum(unsupported.values()),
                events_outside_model=unmatched, events_without_bounds=unsupported)


def batch08():
    """Reproduce batch 7 before checking the two new rows. No new market requests."""
    from scripts.research import subing_original_casebook as cases
    from scripts.research import subing_original_clock_inputs as inputs
    from scripts.research import subing_original_period_review as periods
    from scripts.research import subing_original_roll_check as rolls

    base = report()
    book_path = cases.OUTPUT / 'casebook.json'
    chain.read(book_path, '6e4d58dadde8a77bcb5fcd46df44167c9b58c26ccb9f9231a209d50311a6902e')
    book = cases.read_published(book_path, cases.build())
    if book['independently_scoreable'] or any(row['independent_score'] is not None for row in book['cases'].values()):
        raise ValueError('BATCH08_RETROSPECTIVE_IS_NOT_BLIND')
    subprocess.run([sys.executable, '-B', '-m', 'scripts.research.subing_original_clock_check', '--verify'],
                   cwd=ROOT, stdout=subprocess.PIPE, check=True)
    checks = {}
    for key, digest in {
        'training-base': '38088912b2dd711a61d2913e887655aff06f50e4cce4d56cccc772de4f43000f',
        'development-base': '838004c3e6b8f3b13a26d9f6748aca685aafb383483f3179f2d870189e687960',
        'development-trade_cap': '76a3063a9a671f870f3ab03d53e5b21248d6287e1f73933c7525d083f805d0eb',
        'development-daily_cap': '9290ac52b673edd682f395a5c5c5985a10bfe6d6e8cda8b9860df0e33e786f71',
    }.items():
        actual = json.loads(chain.read(inputs.OUT / 'verified-v2' / (key + '.json'), digest))
        checks[key] = dict(restarts=actual['verified_restarts'], unresolved=len(actual['technical_unknown']),
                           minutes=actual['report']['minute_count'], fills=len(actual['report']['fills']))
    roll = rolls.checked_json(rolls.OUT / 'subing-original-roll-check/verified-2023.json',
                              '69a39ba46c8f78de0754c6a5fa8cb365621a054b057b1bad7078cec8fc8d3c23')
    offline = rolls._wire(rolls.report(offline=True))
    for row, snapshot in zip(offline['rows'], roll['rows'], strict=True):
        live_fields = {'new_1m', 'old_1m', 'rank1_mapping', 'sessions', 'archive_current_first_minute_match'}
        if (any(row[field] != snapshot[field] for field in row.keys() - live_fields)
                or snapshot['archive_current_first_minute_match'] != (
                    snapshot['new_1m']['first'] == snapshot['archived_first_minute'])):
            raise ValueError('BATCH08_ARCHIVED_ROLL_CHANGED')
    reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                     (DOCS / 'subing-original-verification-08.md').read_text())
    if reviewed['pending'] != [k for k in base['historical_assessment']['pending'] if k not in {'E7', 'R7'}]:
        raise ValueError('BATCH08_REVIEW_SCOPE')
    return dict(reviewed=reviewed, rubric_sha256=EXPECTED, casebook=book['summary'], clock=checks,
                period_review={k: v['judgment']['status'] for k, v in periods.replay().items() if isinstance(v, dict)},
                historical_roll_snapshot=roll['summary'], first_fold=first_fold_scope_check(),
                new_blind_agreement=None)


def short_checks():
    from scripts.research import subing_original_short_comparison as short_run
    from scripts.research import subing_original_short_review as review05
    from scripts.research import subing_original_short_structure as structure

    lock, stamp, selected = short_run.verify()
    if lock != '112b1bbe1ba246b8120354adcfecef7d4f6139f0bec0788e951243286ca584ec':
        raise ValueError('SHORT09_COMMITMENT_CHANGED')
    page = chain.read(review05.PAGE, 'bc43824d7f32c4a4578ea9c5c87304c18a9717455776aa82d22eb99661e55b1b')
    receipt = json.loads(review05.RECEIPT.read_bytes())
    if (receipt['lock'] != lock or short_run.DT(receipt['sealed_at']) != stamp
            or short_run.DT(receipt['rendered_at']) <= stamp or receipt['count'] != len(selected)
            or receipt['page'] != sha256(page).hexdigest() or review05.build(lock, selected) != page):
        raise ValueError('SHORT09_PRESENTATION_CHANGED')
    original = chain.read(structure.OUTPUT, '9ed0c77963686b09cc758f6ad586682403f414a1c881d15cd9c42f0297da4e21')
    report = structure.replay()
    if structure.holding.blind.encoded(report) != original or report['simulated_fills'] or report['model_or_account_scoring']:
        raise ValueError('SHORT09_STRUCTURE_CHANGED')
    periods = report['periods']
    return dict(sealed_event_count=sum(short_run.COHORTS.values()), public_charts=len(selected), lock=lock,
                structure_observations={k: v['counts'] for k, v in periods.items()},
                prefix_checks=sum(len(v['prefix_and_resume']) for v in periods.values()),
                additional_accepted_items=[], independent_action_agreement=None)


def discipline_checks():
    """Replay opened evidence only. Never let a hypothetical position enter the tally."""
    from scripts.research import subing_original_discipline as discipline
    from scripts.research import subing_original_episode_check as episodes
    from scripts.research import subing_original_period_sequence as periods
    from scripts.research import subing_original_sizing as sizing

    def verify(path, digest, build, *, encode=None, **kwargs):
        reference = chain.read(path, digest)
        data = build()
        raw = encode(data) if encode else (json.dumps(
            data, ensure_ascii=False, indent=2, allow_nan=False, **kwargs) + '\n').encode()
        if raw != reference:
            raise ValueError(f'DISCIPLINE10_REPORT_CHANGED {path.name}')
        return json.loads(reference)

    a = verify(periods.OUTPUT / 'report-v2.json',
               'b64409bcbcfa1b3fd35ffacd9095c3a2a4da78eddc48756ea263683eb4f59325', periods.replay,
               sort_keys=True, default=str)
    b = verify(discipline.OUT,
               '5e4ae6f5c42a7bc3706c4ba5d0ee68a8a9ca836c136c3d93a18d5591cda14a14', discipline.replay)
    c = verify(sizing.OUTPUT / 'audit.json',
               'fe4cf6d6fba63ecfe8d91db8360046775225d970ebf39795110befeeb37b3f8d', sizing.audit)
    contrasts = verify(episodes.OUTPUT,
                       'ca5e8335f72c859ee0d4c92e8d759e17e679763ca5182f564adb339445586b6e', episodes.report,
                       encode=episodes.c.blind.encoded)
    # The original clock archive predated canonical sorting of the fill-id set.
    # Preserve its provenance and require the exact verified-v2 terminal state.
    pressure = b['pressure']
    original = json.loads(chain.read(discipline.CLOCK_REPORTS / 'development-daily_cap.json',
                                     pressure['pressure_sha256']))
    stable = json.loads(chain.read(discipline.CLOCK_REPORTS / 'verified-v2/development-daily_cap.json',
                                   '9290ac52b673edd682f395a5c5c5985a10bfe6d6e8cda8b9860df0e33e786f71'))
    if (stable['final_hash'] != pressure['current_internal_state_sha256']
            or original['final_hash'] != pressure['archived_internal_state_sha256']
            or original['report'] != stable['report']
            or not original['minute_path'] == stable['minute_path'] == pressure['minute_projection_sha256']):
        raise ValueError('DISCIPLINE10_CLOCK_TERMINAL_STATE_CHANGED')
    if (b['real_fills'] or b['new_simulated_orders'] or c['executable_general_original_default']
            or contrasts['verified_original_reentry'] or contrasts['independent_score'] is not None
            or contrasts['B10']['owner_entry_proven'] or contrasts['B10']['independent_score'] is not None):
        raise ValueError('DISCIPLINE10_CONDITIONAL_SCOPE_CHANGED')
    return dict(
        periods=a['covered_bars'], crosses=sum(a['raw_cross_counts'].values()),
        management=a['management_counts'], conflicts=a['conflict_group_counts'],
        pressure=[row['status'] for row in b['checkpoints']['actual_pressure_checkpoints']],
        sizing=c['summary'], compatible=[label for label, path in contrasts['paths'].items()
                                        if path['comparison']['consistent_with_1345_first']],
        prefixes=sum(len(path['verified_through']) for path in (
            *contrasts['paths'].values(), contrasts['B10']['path'])),
        independent_action_agreement=None,
    )


def joint_checks():
    """Rebuild both period interpretations and the three separate lane checks."""
    import gzip
    from scripts.research import subing_original_boundary as boundary
    from scripts.research import subing_original_break_sequence as breaks
    from scripts.research import subing_original_integrated as joint
    from scripts.research import subing_original_portfolio_signals as portfolio

    def check(path, digest, build):
        archived = chain.read(path, digest)
        if archived != build():
            raise ValueError(f'INTEGRATED11_ARCHIVE_DRIFT {path.name}')

    a = boundary.replay()
    check(boundary.OUTPUT / 'report-v2.json',
          '59672934efcae8dbb58f64ea16a7234e734ecec432dcd5775fc2160bbce304e3',
          lambda: (json.dumps(a, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n').encode())
    c = portfolio.replay()
    check(portfolio.OUTPUT / portfolio.REPORT_FILE,
          '8fd0fd9c0980c232d9985e6b8551a3f5bf342ee4d1e0b90f265508dc9c0b63db',
          lambda: gzip.compress(portfolio._encoded(c), mtime=0))
    b = breaks.replay()
    check(breaks.OUT, 'd71f044506f79a0b543992ebd7a8931da67e6b3f345d3854722e18fdd7383638',
          lambda: (json.dumps(b, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode())
    if (a['executable'] or a['eligible_for_independent_scoring'] or a['independent_score'] is not None
            or b['blind_score'] is not None or c['blind_score'] is not None or c['summary']['account_orders']):
        raise ValueError('INTEGRATED11_SCORE_OR_ORDER_BOUNDARY')
    digests = {
        'contrast-development-base': 'f3ef1352206c1b41e13a81c56da2d6ad179a1de70cd0375929282376a7a08928',
        'contrast-development-daily_cap': '30d74833bf9db0ab102b19edd0e798f139909cefabb0ba44d978d92abffa5dfa',
        'contrast-development-trade_cap': '19641dd1bee086fecf978358c17c23b32e3b488bafe41716a0c417f2639ad993',
        'contrast-training-base': '559a8e2fba467c6d843509df4a3b4d40281554cfe856beb08b737db3982c6c62',
        'development-base': 'ec45dd63389f4ab3ea6ad4bc931c1c7b5023da32fed41087c5370286e48e4ccb',
        'development-daily_cap': '61c58e3e5c3854fc5966e8b906a52337a95b29a6396e461acfa3c9c89c8d43fe',
        'development-trade_cap': '95e271bf57f0675f2517e910f6383f97d8fa06a6ca33e158e2448f7914a8c843',
        'training-base': 'd52788afe0130a16fc7af3cd1dc0d327f3382a7bd4c30b579fce216015dc8aaf',
    }
    runs = joint.replay()
    if set(runs) != set(digests):
        raise ValueError('INTEGRATED11_JOINT_SCOPE')
    for key, record in runs.items():
        check(joint.OUTPUT / (key + '.json'), digests[key], lambda: joint.c.blind.encoded(record))
        if (record['independent_score'] is not None or not record['verified_prefixes']
                or record['original_authorized_orders'] or not record['owner_risk_missing']):
            raise ValueError('INTEGRATED11_OWNER_SCOPE')
    return dict(
        boundary=a['diagnostics'], portfolio=c['summary'], unproved=b['unproved'],
        joint={k: dict(prefixes=r['verified_prefixes'], actions=r['actions'], fills=len(r['fills']),
                       remaining=r['remaining'], first_fill_divergence=r['comparison']['first_fill_divergence'])
               for k, r in runs.items()},
        independent_action_agreement=None, additional_accepted_items=[],
    )


def shared_checks():
    """Recompute the full same-clock run and independently restore its archived journal."""
    from scripts.research import subing_original_shared_replay as shared

    folder = shared.OUTPUT
    original = chain.read(folder / 'report.json', 'ac53a14f90b3f02e91084113e6270bfe2196045faf610e1d8ca4bce9aa910e4d')
    signals = json.loads(chain.read(folder.parent / 'signals/report.json',
                                    'f8ee2d303d92629fc276522a2862000236143ffd59b3ae1248340698d40f7967'))
    audit = json.loads(chain.read(folder.parent / 'reconcile/report-v4.json',
                                  'c0591982ade16d77e575359fdf329bbc99a5c8cc021d3de5565cbf14a7c59e4d'))
    for name, checksum in audit.pop('code_sha256').items():
        chain.read(ROOT / name, checksum)
    record = shared.replay()
    if (original != shared.c.blind.encoded(record)
            or shared.payload_hash(signals) != record['classifications_sha256']
            or audit.pop('sealed_market_sha256') != record['market_sha256']
            or audit != record['independent_reconciliation']):
        raise ValueError('SHARED12_ARCHIVE_DRIFT')
    ledger = folder / 'ledger'
    if (ledger / 'journal.json').read_bytes() != shared.c.blind.encoded(record['ledger']):
        raise ValueError('SHARED12_JOURNAL_CHANGED')
    restored = shared.c.journal.restore(record['ledger'], ledger)
    if (record['blind_score'] is not None or record['executable_owner_orders'] or not record['owner_risk_unproved']
            or record['gaps'] or record['product_count'] != 15 or audit['minute_rows'] != 9810
            or restored['positions'] or restored['fills'] != 3 or restored['cash'] != audit['cash']
            or record['signal_summary']['statuses'] != {'WAIT_EVIDENCE': 82, 'OPEN': 1}):
        raise ValueError('SHARED12_EVIDENCE_SCOPE')
    return dict(products=record['product_count'], minute_batches=record['clock_count'], minutes=audit['minute_rows'],
                statuses=record['signal_summary']['statuses'], fills=record['fills_by_contract'],
                cash=audit['cash'], prefixes=len(record['verified_prefixes']), restarts=list(audit['restart_checkpoints']),
                independent_action_agreement=None, additional_accepted_items=[])


def allocation_checks():
    """Review continuous ranked execution and the scoped, receipt-backed low counts."""
    from scripts.research import subing_original_allocation as route
    from scripts.research import subing_original_break_ledger as counts

    original = chain.read(route.OUTPUT / 'report.json',
                          'c2e568509617cb46a40a12515baf74c3424444df85ed63e95974c6beb93d71a0')
    ledger = chain.read(route.OUTPUT / 'holding.json',
                        'c4ba4a1101a4536fe69785cb470f4771695e60f5bd5734a4d604a9cbb315c780')
    record = route.replay()
    if route.c.blind.encoded(record) != original:
        raise ValueError('ALLOCATION_REPORT_DRIFT')
    restored = route.restore(record['journal'], route.OUTPUT / 'ledger')
    if (record['independent_score'] is not None or not record['owner_risk_missing']
            or route.journal.projection(restored) != record['account'] or len(record['products']) != 15
            or record['series'] != 60 or record['clocks'] != 1110 or not record['reverse_matched']
            or record['counts'] != {'WAIT_EVIDENCE': 82, 'OPEN_ORDER_PENDING_AFTER_SIGNAL': 1}
            or record['comparison']['management'] != 8 or len(restored.fills) != 3):
        raise ValueError('ALLOCATION_REPLAY_SCOPE')
    h = counts.replay()
    if (json.dumps(h, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode() != ledger:
        raise ValueError('ALLOCATION_RECEIPTS_DRIFT')
    for case in ('training', 'development', 'shared'):
        if not all(h[case][key] for key in ('decisions_unchanged', 'tape_unchanged', 'projection_unchanged')):
            raise ValueError('ALLOCATION_HOLDING_REGRESSION')
    given = h['b10_given_position']
    intervals = [(x['observed']['frequency'], x['observed']['intervening_before_second'])
                 for x in h['training']['breaks'] if x['observed']['observed_breaks'] == 2]
    if (given['owner_entry_proven'] or given['breaks'][1]['reasons'] != ['JM_HANDED_30M_SECOND_PREVIOUS_LOW']
            or [f['quantity_after'] for f in given['fills']] != [4, 3, 0]
            or not {('15m', 0), ('15m', 3), ('30m', 2)} <= set(intervals)):
        raise ValueError('ALLOCATION_LOW_COUNT_WITNESSES')
    return dict(products=record['products'], clocks=record['clocks'], dispositions=record['counts'],
                comparison=record['comparison'], intervals=intervals, unknown=h['unknown'],
                independent_score=None, additional_accepted_items=['H1', 'E8'])


def classroom_checks():
    """Cross-check scope, report bytes, manual chart readings and source clocks."""
    import gzip
    from scripts.research import subing_original_course14 as lesson
    from scripts.research import subing_original_priority14 as order
    from scripts.research import subing_original_risk14 as risk
    from scripts.research import subing_original_seed14 as seed
    from scripts.research import subing_original_short14 as protection

    def regenerate(module, digest):
        raw = chain.read(module.OUTPUT, digest)
        result = json.loads(json.dumps(module.replay(), default=str, allow_nan=False))
        if json.loads(raw) != result:
            raise ValueError(f'CLASSROOM14_REPLAY_CHANGED {module.OUTPUT.name}')
        return result

    audio = lesson.OUT / 'course-index'
    chunks = {f'{course}-{t}.json': sha256((audio / f'{course}-{t}.json').read_bytes()).hexdigest()
              for course, seconds in [('001', 4217), ('005', 2821), ('009', 3437)] for t in range(0, seconds, 300)}
    if lesson.source.payload_hash(chunks) != 'c15141e8f536debb6a59cc98c95b6fed53dd0f35f2ef7625b89bd9abf48528e5':
        raise ValueError('CLASSROOM14_TRANSCRIPT_INDEX')
    chain.read(ROOT.parent / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/001.2023年7月29日课程2核心交易逻辑 .mp4',
               'dad86276365643e59446a643bd6e207eac693ecbe50023d85c754b742f8c3541')
    a = regenerate(order, '7789a3b4cf1ddc3b162dd08ce5cea5c5e713a9127f296288561a724cc048ae24')
    b = regenerate(protection, 'b24a543ed80589733b21ed6ffe60b618dd00033ed3e245f8855e6e8b2cc4b4b2')
    c = regenerate(risk, '9d53525bda560a08a7c9c4cc3f95b1a23f8ca5b743dc5f8d1db36817c6528dd5')
    seen = regenerate(lesson, 'c71208ea0eacd871eae78781eaa477029e1b47978febf0f9b5d0bfa4766f88bd')
    macd = regenerate(seed, '8386807c2b131a2b8105813aa70674094073fd97f07435937f829f55a2a3e1c3')
    if (a['statuses'] != {'EXIT_FIRST': 13, 'RECHECK_ENTRY': 4, 'WAIT_EVIDENCE': 150}
            or a['rejected_incomplete_deliveries'] != len(a['trace']) or a['duplicate_observations'] != 528
            or a['restart_checkpoints'] != 3 or a['verified_endpoint_batches'] != 981
            or b['simulated_fills'] or b['h6'] != 'PARTIAL' or not b['unknown']
            or sum(len(r['rounds']) for r in c['tapes'].values()) != 12 or not c['missing']
            or any(r['day_limit_observed'] for r in c['tapes'].values())
            or seen['intent'] is not None or macd['orders'] or macd['independent_score'] is not None):
        raise ValueError('CLASSROOM14_REVIEW_SCOPE')
    iron = seen['snapshots']['I2309/5m']['facts']
    early, later = iron['0728 09:45'], iron['0728 09:50']
    if (not early['fresh_below'] or early['cross'] != 'NONE' or later['fresh_below']
            or not later['below_sma'] or later['cross'] != 'DEATH' or later['facts'] != 'ALIGNED_AND_VOLUME_GREW'):
        raise ValueError('CLASSROOM14_FRESH_VS_STATE')

    # Apply the same arithmetic probe to two other timeframes and contract months.
    records = json.loads(gzip.decompress(lesson.INPUT.read_bytes()))
    readings = {}
    for series in records:
        contract, freq = series['contract'], series['frequency']
        key = f'{contract}/{freq}'
        if contract == 'LC2407':
            screen = [(v['dif'], v['dea']) for v in b['lc2407'][freq]['transcribed_rows']]
        elif key == 'I2309/5m':
            screen = [('-0.48', '-0.25')]
        elif key == 'SA2309/15m':
            screen = [('2.37', '2.32')]
        else:
            continue
        computed = list(seed._screen_lines(float(r[5]) for r in series['rows']))[-len(screen):]
        values = [(f'{x:.2f}', f'{y:.2f}') for x, y, _ in computed]
        readings[key] = dict(display=screen, computed=values, match=values == screen)
        if (values == screen) != (contract != 'SA2309'):
            raise ValueError('CLASSROOM14_SCREEN_CHANGE')
    shifts = {group: sum(len(r['changed']) for r in macd[group].values())
              for group in ('jm_full', 'jm_from_rank1', 'shared')}
    if shifts != {'jm_full': 11, 'jm_from_rank1': 0, 'shared': 0}:
        raise ValueError('CLASSROOM14_CLOCK_DRIFT')
    return dict(readings=readings, cross_clock_changes=shifts, statuses=a['statuses'],
                independent_score=None, additional_accepted_items=['R3'])


def risk_lesson_checks():
    """Verify classroom anchors, per-day discipline, execution receipts and seed sensitivity."""
    import gzip
    from decimal import Decimal
    from guiyi_quant.subing_original_position_v2 import size_from_stop_risk
    from scripts.research import subing_original_entry15 as entry
    from scripts.research import subing_original_short15 as short
    from scripts.research import subing_original_seed15 as seed
    from scripts.research import subing_original_stop15 as stop

    index = stop.OUTPUT.parent / 'course-index'
    sources = ROOT.parent / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）'
    for key, duration, expected in (
        ('011', 2816, 'ce74f9cacdf688ee6ca8119fd87a5e808657835fe715847604a7bf692fe22f4b'),
        ('012', 2014, 'f0d0f0593d0bb9cb2eea4fefa715a98adb9b39237cae5554b02560a41ccab9da'),
        ('015', 2638, '9490b69b22f8e61ed29788a5ff8a5bb856e2bd11944eaffc295f6b641b0c8153'),
        ('021', 2761, 'c92dee45229b2b2176f8026810a94294f3d8aa2361474f4a50b0c2188bacff4d'),
    ):
        names = sorted(index / f'{key}-{t}.json' for t in range(0, duration, 300))
        raw = [path.read_bytes() for path in names]
        if sha256(b''.join(raw)).hexdigest() != expected:
            raise ValueError('LESSON15_INDEX_CHANGED')
        identity, = {(r['video'], r['source']) for r in map(json.loads, raw)}
        chain.read(sources / identity[0], identity[1])
    chain.read(stop.source.ARCHIVE / 'research/user-confirmations-20261108/CONFIRMATIONS.md',
               'a7b17dfcc6ec14cefcb4bae9c1924d07fa3d7ea1f6040933d200a5b6f7da9cbd')
    # Magnitudes only. No direction is inferred from the contradictory 1700-to-1450 example.
    ceilings = [size_from_stop_risk(risk_budget=Decimal(b), stop_distance=Decimal(d),
                                    multiplier=Decimal(m)).quantity
                for b, d, m in ((5000, 250, 20), (5000, 25, 20), (10000, 100, 100),
                                (10000, 10, 100), (5000, 8883 - 8833, 10))]
    if ceilings != [1, 10, 1, 10, 10]:
        raise ValueError('LESSON15_SIZING')
    base = json.loads(chain.read(stop.OUTPUT, '200f0ccefed36f9148a34b85bb3483e5d1a0595e7c292cbc8e4bfa7102bd78f3'))
    runs = (base['legacy'], base['base']['rounds'], base['hypothetical']['rounds'])
    cutoffs = [[row['day'] for row in run if row['loss_run'] == 3] for run in runs]
    if (base != stop.replay() or list(map(len, runs)) != [12, 9, 9]
            or cutoffs != [['2025-01-23', '2025-05-14'], ['2026-01-09'], ['2026-01-09']]
            or any(max(r[mode] for r in run) != 1 for run in runs for mode in ('day_net', 'day_gross'))
            or max(r['explicit_stop_run'] for r in runs[2]) != 2 or sum(r['price_stop'] for r in runs[2]) != 4):
        raise ValueError('LESSON15_LEDGER_DRIFT')
    raw = chain.read(entry.OUTPUT / 'market.json.gz', '8ecce8df4cd07cc0ca829c219438b40e6b1180ad03bb76874ce48425d7725e12')
    a = chain.read(entry.OUTPUT / 'report.json', '720424bb11aaeedd2131e0822ad3085dc11b1a2ebcffd5b9795186c107962454')
    if entry._encode(entry.replay(gzip.decompress(raw))) != a or json.loads(a)['intent'] is not None:
        raise ValueError('LESSON15_MARKET_DRIFT')
    b, tape = short.replay()
    if (short.encoded(b) != chain.read(short.OUT / 'report-v3.json', '8feaf0abf4ab77d50c98874faf1a8ce1e4259d90ff7bb77a4d0bd186da67f46e')
            or tape != chain.read(short.OUT / 'account-tape-v2.jsonl.gz', b['account_tape_sha256'])
            or b['minute_count'] != 183 or b['autonomous_openings']):
        raise ValueError('LESSON15_SHORT_DRIFT')
    c = json.loads(chain.read(seed.REPORT, 'a11c275a777d3b0b416e2658ff5f42b79d95821fc856fea4aeb2b327428dee1e'))
    if (c != json.loads(json.dumps(seed.replay(), allow_nan=False)) or c['block_count'] != 183
            or c['orders'] or c['evidence_gaps'] or c['original_labels_reassigned'] or c['trade_rules_refit']):
        raise ValueError('LESSON15_SEED_DRIFT')
    return dict(cross_day_thirds=cutoffs, same_day_thirds=[], nominal_classroom_sizes=ceilings,
                independent_score=None, additional_accepted_items=[])


def period_lesson_checks():
    """Recompute four offline studies. Their conditional branches grant no acceptance credit."""
    from scripts.research import subing_original_avoid16 as opening
    from scripts.research import subing_original_period16 as period
    from scripts.research import subing_original_protection16 as short
    from scripts.research import subing_original_capital16 as capital
    from scripts.research import subing_original_sizing as source

    index = opening.inputs.OUT.parent / 'course-index'
    for key, duration, expected in (
        ('019', 2945, 'b070c3484acbc1f9fa0e0c6e60f16ae7bdaa138b5023db0706c5fe12d061bf66'),
        ('020', 3723, 'a8f5825e6e699b7ec05ea0ab76e76b96705acac81fff3caa6bc626fb247a5672'),
        ('010', 3825, '6814dbbf077c97c24ecdc1809776b9caaaee595a71f5a27a3fe30ba38666ac6e'),
        ('026', 2139, '94a58e22ee97f3b06607a70fb2fa18d4906883a9d9a213ef692aa9872e8b762e'),
    ):
        names = sorted(index / f'{key}-{t}.json' for t in range(0, duration, 300))
        raw = [path.read_bytes() for path in names]
        if sha256(b''.join(raw)).hexdigest() != expected:
            raise ValueError('LESSON16_INDEX_DRIFT')
        (video, identity), = {(r['video'], r['source']) for r in map(json.loads, raw)}
        chain.read(period.COURSE_ROOT / video, identity)
    chain.read(source.ARCHIVE / 'rules/c008_r05.md', '45fe0a1a106b31b514cd8b2d5bf79a49e226f63b600b681ec85702580e512aae')
    payload = chain.read(opening.REPORT, '99782e3995976794ed99db88a180aa44130638b84334fec1d5cabdfbe94bf32a')
    data = opening.replay()
    if (opening.encoded(data) != payload or len(data['differences']) != 4
            or any(data[scope]['orders'] or len(data[scope]['invalid']) != 2
                   or len(data[scope]['first_15m_hits']) != number
                   for scope, number in [('by_day', 180), ('by_session', 12)])):
        raise ValueError('LESSON16_OPENING_DRIFT')
    payload = chain.read(period.OUTPUT / 'report.json', '5f774653ac2448ba47d8af5071c66096c90dd086747ff0bfbfb32caff86d7840')
    a = period.replay()
    if (period.encoded(a) != payload or a['independent_action_conflicts_verified'] or a['executable']
            or a['first_fold']['counts']['OPPOSITE_SIDES'] != 8):
        raise ValueError('LESSON16_PERIOD_DRIFT')
    payload = chain.read(short.OUT / 'report-v4.json', 'c97d026701b297dc486e8e9638e185ef8b2134ac607b1d186b7a8d11e128ea03')
    b, tape = short.replay()
    if (short.encoded(b) != payload or b['autonomous_openings'] or b['controlled_quantity'] != 4
            or tape != chain.read(short.OUT / 'account-tape-v2.jsonl.gz', b['account_tape_sha256'])):
        raise ValueError('LESSON16_PROTECTION_DRIFT')
    payload = chain.read(capital.REPORT, 'f761b2a401417f02dbf0dada1c5c620778903125c8f3c02371ebe39f6a8c7063')
    c = capital.replay()
    if capital.source.encode(c) != payload or c['orders'] or c['original_risk_rule_verified_for_all_scopes']:
        raise ValueError('LESSON16_CAPITAL_DRIFT')
    return dict(opening_differences=data['differences'], opposite_crossings=8, verified_opposite_entries=0,
                independent_score=None, additional_accepted_items=[])


def transfer_checks():
    from scripts.research import subing_original_owner17 as owner
    from scripts.research import subing_original_transfer17 as study
    from scripts.research import subing_original_transfer17_review as review
    from scripts.research import subing_original_short17 as short
    from scripts.research import subing_original_holding17 as holding
    from scripts.research import subing_original_risk17 as risk

    data = study.replay()
    if (study.encoded(data) != chain.read(study.LOCK, review.SHA)
            or review.build() != chain.read(review.PAGE, owner.CALIBRATION)
            or owner.build() != chain.read(owner.PAGE, '613e51b16c053c28d70ed6d44cd0185d85155a28bf4a5fbc80967779e81e4d75')
            or data['blind_score'] is not None or data['executable'] or len(data['visible']) != 3):
        raise ValueError('TRANSFER17_SEAL_DRIFT')
    # Also remove earlier intraday donors. No owner label is asserted to have been available in real time.
    cases = {k: v for k, v in study.old.prior.training_cases().items() if v.factors.cross.scope == study.t.b.SCOPE}
    for name, example in cases.items():
        f = example.factors
        earlier = tuple(row for row in cases.values() if row.factors.trading_day < f.trading_day)
        result = study.project(f, earlier, True)
        prior = data['earlier']['detail'][name]
        if (result['geometry'], result['scenarios']) != (prior['geometry'], prior['scenarios']):
            raise ValueError('TRANSFER17_SAME_DAY_SENSITIVITY')
        for label in example.actions:
            ratio = study.Fraction(label.evaluated_volume) / study.Fraction(f.previous_volume)
            if study.t.conditional(result, ratio) != study.t.conditional(prior, ratio):
                raise ValueError('TRANSFER17_SAME_DAY_ACTION')
    chain.read(short.LOCK, 'e15a06f8ddee90fcf5591bad2b21209026fbae6fb63a47c26a4a25212755f4a5')
    payload = chain.read(short.REPORT, 'c9aeda56e9800d8e567a528eeeeb9956e26c9851ddf4575f0758c90da5caad36')
    a = short.replay()
    if (short.lesson.encode(a) != payload or a['orders'] or a['score'] is not None
            or sum(v['eligible_death_rows'] for v in a['cohorts'].values()) != 107):
        raise ValueError('TRANSFER17_SHORT_DRIFT')
    payload = chain.read(holding.REPORT, 'cd00540e9a54b7959a1d5cdb46ba2d2cea2623bd0526bdfc56167dc13129d3d0')
    b = holding.replay()
    if (holding.encoded(b) != payload or b['autonomous_entries'] or len(b['episodes']) != 129
            or b['independent_blind_score'] is not None or len(b['holdings']) != 1158):
        raise ValueError('TRANSFER17_HOLDING_DRIFT')
    payload = chain.read(risk.OUTPUT / 'report.json', 'a7a55cbefa6c469107f11a571ec6dad9fb7d13be3d47477d6073d887a8d947d1')
    c = risk.replay(verify_process=True)
    if (risk.encoded(c) != payload or c['original']['authorized_openings']
            or c['checkpoints']['count'] != 14728 or len(c['settled_rounds']) != 9):
        raise ValueError('TRANSFER17_RISK_DRIFT')
    return dict(held_out=data['held_out']['counts'], earlier=data['earlier']['counts'],
                short_crosses=107, given_short_episodes=129, reviewed_rounds=9,
                independent_score=None, additional_accepted_items=[])


def independent_intake_checks():
    from scripts.research import subing_original_calibration18 as calibration
    from scripts.research import subing_original_owner18 as intake

    audit = calibration.audit()
    if (audit['verified_market_coverage'] != {'training': 35, 'development': 19}
            or audit['verified_frozen_probe_pairs'] != 108 or audit['intent'] is not None
            or audit['rule_updated'] or audit['blind_score'] is not None
            or audit['without_quantity_threshold']['can_replace_shrinkage_rule']):
        raise ValueError('INTAKE18_CALIBRATION_DRIFT')
    # Replay the originally empty response set even when real answers later arrive.
    pending = intake._evaluate({})
    if (pending['next_step'] != 'WAIT_FOR_INDEPENDENT_N2' or pending['new_orders']
            or pending['rule_updates'] or pending['further_market_read']
            or pending['calibration_only']['answered'] or pending['calibration_only']['comparisons']
            or pending['calibration_only']['unanswered'] != 18):
        raise ValueError('INTAKE18_PREANSWER_EFFECT')
    for key, count in (('first', 3), ('short', 8)):
        paper = pending[key]
        if (paper['state'] != 'PENDING' or len(paper['pending']) != count
                or any(v != {'status': 'PENDING'} for row in paper['items'].values() for v in row.values())
                or any(any(counts.values()) for column in paper['metrics'].values() for counts in column.values())):
            raise ValueError('INTAKE18_PREANSWER_DISCLOSURE')
    return dict(original_window_answer_count=0, original_independent_score=None,
                archived_probes=audit['verified_frozen_probe_pairs'],
                a9_a15_integer_gap=audit['A9_A15_original']['integer_gap_in_original_chart'],
                additional_accepted_items=[])


def close_lesson_checks():
    from scripts.research import subing_original_card19 as card
    from scripts.research import subing_original_class19 as examples
    from scripts.research import subing_original_close19 as close
    from scripts.research import subing_original_stop19 as stops

    reports = (
        (card.OUTPUT / 'report.json', card.replay(), 'dd2118592d21a0410d2ba5f2fb185a0b8bc558ddc0c64fa691c74e9b9a0e119e'),
        (examples.REPORT, examples.replay(), '0c172f41fe508048d50764b0e1bdec71247c070ecb800c5357653549081c5709'),
        (stops.REPORT, stops.replay(), 'c3d3a071a8ecd2ec533ce60285f56d5a9614911574fc7d4b75a4aa8801dc7a8b'),
        (close.REPORT, close.audit(), 'c0bca72a83e600ebc50c9ddf058124458e548e6fc83e40e591f432ee0411c141'),
    )
    for path, replayed, pin in reports:
        if json.loads(chain.read(path, pin)) != replayed:
            raise ValueError('LESSON19_REPLAY_DRIFT')
    study = reports[-1][1]
    experiments = [r for r in study['rows'] if r['branch']]
    if (study['scored'] or study['active'] or len(study['rows']) != 516 or len(experiments) != 1
            or (experiments[0]['day'], experiments[0]['clock'], experiments[0]['scope']) != ('2026-01-22', '14:58', '60m')
            or experiments[0]['branch']['quantity_left'] or reports[1][1]['order_intent'] is not None
            or reports[2][1]['admissible_quantity'] is not None):
        raise ValueError('LESSON19_SCOPE')
    return dict(days=study['day_count'], observations=len(study['rows']), diagnostic_branches=len(experiments),
                independent_score=None, additional_accepted_items=[])


def holding_path_checks():
    from scripts.research import subing_original_follow_check as march
    from scripts.research import subing_original_iron19 as iron
    from scripts.research import subing_original_probe19 as probe

    for module, pin in ((iron, '642806674cf0d919b93a1873328de6bb23d64e513091db66cd05c850112d5159'),
                        (probe, '2242bff50fe767f37abdfbf660f63f8c3754ccf0d896fefa8400fc7ae80add10')):
        if json.loads(chain.read(module.REPORT, pin)) != module.replay():
            raise ValueError('HOLDING_PATH_PRIOR_EVIDENCE')
    result = march.replay()
    if (march.h.digest(march.h.encoded(result)) != 'e79ccf9d7ae11132ec4047275a246cbadf650d075685528f954a9dc0b2e4d6e5'
            or result['independent_score'] is not None or result['model_fills']):
        raise ValueError('HOLDING_PATH_MARCH_REPLAY')
    return dict(opened_march_regression=len(result['comparisons']), model_fills=0,
                independent_score=None, additional_accepted_items=[])


def short_history_checks():
    from scripts.research import subing_original_five21 as five
    from scripts.research import subing_original_thirty21 as thirty
    from scripts.research import subing_original_lesson21 as lesson
    from scripts.research import subing_original_protection21 as protection

    for module, pin in (
        (five, '3e7da2afc8fdc2529a81a83c465c8669533380c7ed876055a1aa83dd7d679529'),
        (thirty, 'd123a0b136e02be54e4ab76fafcbc1f1e09911aec7380992cf91d3674e075d44'),
        (lesson, 'ba44a62c65469f09bc44f48a9b573bcb39e9a1fd5b29d823541be20d304277b9'),
        (protection, '5b441b77c101f9a0851dbca6d7e7a1d84314420fb185a0047d19b5b573955d94'),
    ):
        report = module.replay()
        if json.loads(chain.read(module.REPORT, pin)) != json.loads(thirty.capture.encode(report)):
            raise ValueError('SHORT21_HISTORY_DRIFT_' + module.__name__)
    return dict(trading_days=report['days'], eligible_deaths=report['counts'],
                research_hits=len(report['paths']), independent_score=None, additional_accepted_items=[])


def owner22_checks():
    """Replay the signed-off inputs. No market capture, answer writes or prediction disclosure."""
    from scripts.research import subing_original_combined22 as combined
    from scripts.research import subing_original_duration22 as duration
    from scripts.research import subing_original_entry22 as entry
    from scripts.research import subing_original_follow as follow
    from scripts.research import subing_original_holding22 as holding
    from scripts.research import subing_original_risk22 as risk
    from scripts.research import subing_original_short22 as probe
    from scripts.research import subing_original_transfer22 as transfer

    inbox = probe.inbox.report()
    sources = inbox['answer_sources']
    actual = inbox['first']['items']['N2']['actual']
    short_actual = inbox['short']['metrics']['confirmed']['actual']
    if (len(sources) != 39 or set(sources.values()) != {probe.OWNER} or inbox['notes_for_review']
            or inbox['new_orders'] or inbox['calibration_only']['blind_score'] is not None
            or actual != dict(status='SCORED', human='OPEN_LONG',
                              columns={'primary': dict(prediction='OBSERVE', outcome='DISAGREE')})
            or short_actual != dict(eligible=8, agree=0, disagree=0, abstain=8)):
        raise ValueError('OWNER22_INTAKE')
    for digest, text in (
        ('82328abe239f5e2e2c07ab22c9bc73a7dd1d13ed3f41e7b6fffea7e57ece0f4d', '减仓1手'),
        ('a75b2d3ac49deeff5cebbcdd85305db2bda8ad117c63a6216e3065edc21d2d72', '继续减1手'),
    ):
        if chain.read(follow.TRANSCRIPTS / (digest + '.txt'), digest).decode() != text:
            raise ValueError('OWNER22_FIRST_ACTION')
    first = follow.first_reviewed_prefix(4)
    rows = first['reviewed']
    if ([r['conditional'] for r in rows[:4]] != ['MATCH'] * 3 + ['DIFFERENCE']
            or any(r['independent'] != 'NO_MODEL_POSITION' for r in rows)
            or rows[3]['conditional_decision']['exit']['quantity'] != 3
            or (rows[3]['action'], rows[3]['quantity']) != ('REDUCE', 1)):
        raise ValueError('OWNER22_CONDITIONAL_PATH')
    for path, pin, replay in (
        (probe.OUT / 'entry/report.json', transfer.ENTRY_SHA, entry.replay),
        (risk.OUT, combined.P6_REPORT_SHA, risk.replay),
    ):
        if json.loads(chain.read(path, pin)) != replay():
            raise ValueError('OWNER22_REPLAY_' + path.name)
    if (probe.mds.encode(probe.replay()) != chain.read(probe.REPORT, duration.SHA)
            or probe.mds.encode(duration.replay()) != chain.read(
                probe.OUT / 'duration-negative.json', '34d81b65bd71e5fae028fb0498ab013dabc129132bf4e0a20338ef346a71dd71')):
        raise ValueError('OWNER22_SHORT_DURATION')
    b = (json.dumps(holding.replay(), ensure_ascii=False, sort_keys=True) + '\n').encode()
    if sha256(b).hexdigest() != '7b73e8761363561bc68771d77e79cb72c8764c3742abd1ddc6d95d373c9c860f':
        raise ValueError('OWNER22_HOLDING')
    cross_check = transfer.replay()['without_vetoed_volume']
    if (cross_check['geometry'] != dict(AGREE=18, ABSTAIN=3)
            or cross_check['volume'] != dict(AGREE=18, ABSTAIN=11, DISAGREE=2)):
        raise ValueError('OWNER22_TRANSFER')
    joint = combined.replay()
    if (len(joint['rows']) != 35 or joint['new_intents'] or joint['new_fills']
            or joint['old_requests'] != dict(BLOCKED_BY_NEW_ENTRY_SCREEN=2, BLOCKED_BY_P7_ON_OLD_ACCOUNT_PREFIX=6,
                                             COMPATIBLE_NECESSARY_CONDITIONS_ONLY=3)):
        raise ValueError('OWNER22_COMBINED')
    return dict(answers=len(sources), first_actual=actual, historical_short=short_actual,
                conditional=first['conditional'], independent=first['independent'], reviewed_prefix=len(rows),
                prior_requests=joint['old_requests'], additional_accepted_items=['R6'])


def independent_short23_checks():
    from scripts.research import subing_original_entry23 as entry
    from scripts.research import subing_original_holding23 as holding
    from scripts.research import subing_original_protection23 as protection
    from scripts.research import subing_original_review10 as review10
    from scripts.research import subing_original_risk23 as risk

    identity, paper = review10.run()
    empty = review10._evaluate(paper)
    if (identity['seal'] != '5926b413df313632b2c8e2cba939dcbb63f14fe942b9f30486b2d395151fbde7'
            or identity['receipt'] != '419117047243480372649a66bbb171220cc08f06e319c4deb080ea734d5d959a'
            or empty['cell_status_counts'] != {'PENDING': 18} or 'prediction' in json.dumps(empty)):
        raise ValueError('SHORT23_PUBLICATION')
    replay = entry.replay()
    if (len(replay['cases']) != 14 or replay['independent_score'] is not None or replay['intent'] is not None
            or replay['model_sha256'] != '667c1fa7da54c18b21be058e8b8e3ca573492fe0807e5e172fe43c769785a33b'
            or replay['counts']['strict_actual_abstain'] != 8 or replay['counts']['research_actual_abstain'] != 8):
        raise ValueError('SHORT23_LEAVE_DAY_OUT')
    paths = holding.replay()
    if (paths['box_status_counts'] != {'POSITION_CLEARED_BEFORE_TARGET': 4}
            or paths['bottom_status_counts'] != {'POSITION_CLEARED_BEFORE_TARGET': 2}
            or paths['autonomous_entries'] or paths['independent_score'] is not None
            or set(paths['handover']) != {'15m', '30m'}
            or any(item['owner_approved'] for item in paths['handover'].values())):
        raise ValueError('SHORT23_PRIOR_PROTECTION')
    ledger = risk.replay()
    days = ledger['daily'].values()
    if (len(ledger['products']) != 15 or sum(day['clocks'] for day in days) != 1110
            or sum(day['minute_rows'] for day in days) != 9810 or ledger['original_fills'] != 3
            or ledger['p7_fills'] != 3 or ledger['natural_p7_daily_or_product_halt']
            or ledger['restart_commands'] != [16, 47, 348] or ledger['independent_score'] is not None):
        raise ValueError('SHORT23_SHARED_JOURNAL')
    cases = paths['box_cases'] + paths['bottom_cases']
    origins = {(item['path']['plan']['frequency'], item['path']['plan']['entry_at']) for item in cases}
    probe = protection.replay()
    if (len(origins) != 4 or len(probe['groups']) != 7 or probe['autonomous_entries']
            or probe['independent_score'] is not None or any(
                row['fills'] or row['events'][-1]['reason'] != 'RESEARCH_PLANNED_RISK_LIMIT'
                or len(row['p6_only']['fills']) != 1 or row['p6_only']['fills'][0]['quantity'] != 4
                for row in probe['groups'])):
        raise ValueError('SHORT23_P6_GIVEN_SCENARIOS')
    return dict(held_out_charts=len(replay['cases']), new_questions=identity['count'],
                already_flat_scenarios=len(cases), distinct_origins=len(origins), given_p6_probes=len(probe['groups']),
                verified_restarts=ledger['restart_commands'], independent_score=None, additional_accepted_items=[])


if __name__ == '__main__':
    options = {f'--batch{n:02d}': n for n in range(8, 26)}
    if sys.argv[1:] and (len(sys.argv) != 2 or sys.argv[1] not in options):
        raise SystemExit('expected --batch08 through --batch25 or no arguments')
    batch = options[sys.argv[1]] if sys.argv[1:] else 7
    current = allocation_checks() if batch >= 13 else None
    result = batch08() if batch >= 8 else report()
    if batch >= 9:
        result['short_research'] = short_checks()
    if batch >= 10:
        result['discipline'] = discipline_checks()
    if batch >= 11:
        result['combined'] = joint_checks()
    if batch >= 12:
        result['shared'] = shared_checks()
    if current:
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-13.md').read_text())
        if reviewed['pending'] != [i for i in result['reviewed']['pending'] if i not in current['additional_accepted_items']]:
            raise ValueError('ALLOCATION_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, allocation=current)
    if batch >= 14:
        supplement = classroom_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-14.md').read_text())
        if reviewed['pending'] != [i for i in result['reviewed']['pending']
                                   if i not in supplement['additional_accepted_items']]:
            raise ValueError('CLASSROOM14_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, classroom=supplement)
    if batch >= 15:
        lessons = risk_lesson_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-15.md').read_text())
        if reviewed != result['reviewed'] or lessons['additional_accepted_items']:
            raise ValueError('LESSON15_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, risk_lessons=lessons)
    if batch >= 16:
        lessons = period_lesson_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-16.md').read_text())
        if reviewed != result['reviewed'] or lessons['additional_accepted_items']:
            raise ValueError('LESSON16_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, period_lessons=lessons)
    if batch >= 17:
        probes = transfer_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-17.md').read_text())
        if reviewed != result['reviewed'] or probes['additional_accepted_items']:
            raise ValueError('TRANSFER17_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, transfer=probes)
    if batch >= 18:
        intake = independent_intake_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-18.md').read_text())
        if reviewed != result['reviewed'] or intake['additional_accepted_items']:
            raise ValueError('INTAKE18_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, intake=intake)
    if batch >= 19:
        lessons = close_lesson_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-19.md').read_text())
        if reviewed != result['reviewed'] or lessons['additional_accepted_items']:
            raise ValueError('LESSON19_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, close=lessons)
    if batch >= 20:
        path = holding_path_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-20.md').read_text())
        if reviewed != result['reviewed'] or path['additional_accepted_items']:
            raise ValueError('HOLDING_PATH_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, holding_path=path)
    if batch >= 21:
        history = short_history_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-21.md').read_text())
        if reviewed != result['reviewed'] or history['additional_accepted_items']:
            raise ValueError('SHORT21_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, short_history=history)
    if batch >= 22:
        owner = owner22_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-22.md').read_text())
        previous = result['reviewed']['pending']
        if reviewed['pending'] != [item for item in previous if item not in owner['additional_accepted_items']]:
            raise ValueError('OWNER22_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, owner22=owner)
    if batch >= 23:
        historical = independent_short23_checks()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-23.md').read_text())
        if reviewed != result['reviewed'] or historical['additional_accepted_items']:
            raise ValueError('SHORT23_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, historical23=historical)
    if batch >= 24:
        from scripts.research.subing_original_combined24 import verify

        combined = verify()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-24.md').read_text())
        if reviewed != result['reviewed'] or combined['additional_accepted_items']:
            raise ValueError('COMBINED24_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, combined24=combined)
    if batch >= 25:
        from scripts.research.subing_original_combined25 import verify as verify_shared

        shared25 = verify_shared()
        reviewed = tally(chain.read(DOCS / 'subing-original-acceptance.md', EXPECTED).decode(),
                         (DOCS / 'subing-original-verification-25.md').read_text())
        if reviewed != result['reviewed'] or shared25['additional_accepted_items']:
            raise ValueError('SHARED25_UNSUPPORTED_RECLASSIFICATION')
        result.update(reviewed=reviewed, shared25=shared25)
    print(json.dumps(result, ensure_ascii=False, indent=2))
