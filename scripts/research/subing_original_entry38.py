"""Audit Original course scope and independently reproduce the prior D3 geometry."""

from collections import Counter
from fractions import Fraction as F
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_entry36 as listing
from scripts.research import subing_original_evidence as course


OUTPUT = Path('output/subing-original-evidence-38/entry')
BASE = course.ARCHIVE.parent
SOURCE = '73e6e627984270ee7d3a67b3b97f4a002f94210e4a102edd97d89650a60592b2'
ENTRY37 = '3a7063f57277b0617c2a837fc8ab2969a70c9b6ed227b7d88a36e91cfc337a11'
GEOMETRY = re.compile(r'零轴|零周|灵轴|灵州|陵州|林州|领轴|0\s*轴|近零')
VOLUME = re.compile(r'缩量|放量|成交量|成量|量不足|量不够|无量|没量|量能')
SCALE = re.compile(r'除以|÷|比例|千分之|百分之|[零一二三四五六七八九十百\d]+个?点以内|超过[五\d]|不同品种')
DT = listing.DT
VIDEO_DIR = Path('/Volumes/扩展盘/期货学习资料/苏冰一二三期合集/3.第三期训练营课程（23集）')
VIDEOS = (
    ('015.第十五节 反人性的交易策略1.28.mp4', '95c7f72119a900098a4c5b96f194be2784651835e6f4364c1802c3d2e4e660f9',
     967, 'lesson15-967.png'),
    ('016.专项训练1 震荡行情把握交易机会.mp4', '5632735531a8a54ee4e32dbf442be6c0fe503b691d9c68c5e1c99ac82679e525',
     1719, 'lesson16-1719.png'),
)
MANUAL = {
    'phase1-17': ('output/subing-phase1-20261021/jm-chart-01/owner-response-17.json',
                  '23751e55adc60758dd1b3059ab4204922978e32487baf929bfeb888156b42c79', ()),
    'phase1-20': ('output/subing-phase1-20261021/jm-chart-01/owner-response-20.json',
                  '8944d312258199e5a6851cadab5998803db73571e2504480318026672cd018a2', ()),
    'phase1-21': ('output/subing-phase1-20261021/jm-chart-01/owner-response-21.json',
                  'e7b78379cd263b7e1083ce9447e709cedbb06635c900edb28fc82df1afaefc1b', ()),
    'review-07': ('output/subing-original-owner-review/f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071.txt',
                  'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071', ('A18',)),
    'review-12': ('output/subing-original-owner-review/207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40.txt',
                  '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40', ('A23', 'A24')),
    'review-14': ('output/subing-original-owner-review/31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6.txt',
                  '31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6', ('A28', 'A29', 'A30', 'A31')),
    'review-15': ('output/subing-original-owner-review/3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612.txt',
                  '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612', ('A33', 'A34')),
}


def sources():
    index = course.course_index()
    raw = (BASE / 'archive.json').read_bytes()
    if sha256(raw).hexdigest() != SOURCE:
        raise ValueError('ENTRY38_COURSE_ARCHIVE_DRIFT')
    catalog = json.loads(raw)
    section = re.compile(r'^## ((?:paragraph|video):[^\n·]+) · ([0-9a-f]+)\n', re.MULTILINE)
    speech, lesson_hashes = [], {}
    for lesson in range(1, 24):
        raw_lesson = (BASE / 'courses' / f'{lesson:03d}.md').read_bytes()
        lesson_hashes[lesson] = sha256(raw_lesson).hexdigest()
        pieces = section.split(raw_lesson.decode())
        paragraphs = tuple(zip(pieces[1::3], pieces[2::3], pieces[3::3], strict=True))
        if not paragraphs:
            raise ValueError(f'ENTRY38_COURSE_COVERAGE:{lesson}')
        speech.extend(dict(course=lesson, id=identifier, text=text) for _, identifier, text in paragraphs)
    scans = {}
    for kind, token in (('geometry', GEOMETRY), ('volume', VOLUME), ('scaled_geometry', SCALE)):
        scans[kind] = [row['id'] for row in speech if token.search(row['text'])
                       and (kind != 'scaled_geometry' or GEOMETRY.search(row['text']))]
    cards = course._load(course.ARCHIVE, 'rules.json', course.RULES)
    candidates = {}
    for card in cards:
        field = ' '.join((card['claim'], card['title'], *(row['quote'] for row in card['evidence'])))
        roles = [name for name, pattern in (('geometry', GEOMETRY), ('volume', VOLUME)) if pattern.search(field)]
        if roles:
            candidates[card['id']] = dict(roles=roles, course=card['course'], references=index[card['id']]['evidence'])
    manual = {}
    for key, (path, sha, keep) in MANUAL.items():
        text = listing.cmp.checked(path, sha).decode()
        notes = ([line for line in text.splitlines() if line.split(']')[0].removeprefix('[') in keep]
                 if keep else [json.loads(text)['owner_quote_verbatim']])
        if len(notes) != (len(keep) or 1):
            raise ValueError('ENTRY38_MANUAL_SCOPE:' + key)
        manual[key] = dict(path=path, sha256=sha, quotes=notes)
    return dict(archive_sha256=SOURCE, cards=len(index), lessons=len({r['course'] for r in index.values()}),
                paragraphs=len(speech), lesson_hashes=lesson_hashes, catalog_lessons=len({r['course'] for r in catalog['segments']}),
                hits=scans, relevant_cards=candidates, manual=manual,
                original_executable_near_boundary=None, audio_listened=False)


def _published_stills():
    result = []
    for video, expected, second, name in VIDEOS:
        path = VIDEO_DIR / video
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('ENTRY38_VIDEO_DRIFT')
        picture = OUTPUT / name
        if not picture.exists():
            subprocess.run(('ffmpeg', '-v', 'error', '-ss', str(second), '-i', str(path), '-frames:v', '1',
                            '-vf', 'scale=1440:-1', str(picture)), check=True, capture_output=True)
        result.append(dict(video=video, video_sha256=expected, second=second, frame=name,
                           frame_sha256=sha256(picture.read_bytes()).hexdigest()))
    return result


def segment_intersection(previous, current):
    """Solve equality of both two-point lines with exact rational arithmetic."""
    if any(row[key] is None for row in (previous, current) for key in ('dif', 'dea')):
        return None
    a, b, c, d = (F(str(row[key])) for row in (previous, current) for key in ('dif', 'dea'))
    before, after = a - b, c - d
    if before <= 0 < after:
        side = 'LONG'
    elif before >= 0 > after:
        side = 'SHORT'
    else:
        return None
    fraction = before / (before - after)
    height = (1 - fraction) * a + fraction * c
    if height != (1 - fraction) * b + fraction * d:
        raise ValueError('ENTRY38_LINES_DO_NOT_INTERSECT')
    audited = cross_point((float(a), float(b)), float(c), float(d))
    if ((audited.cross, audited.height, audited.fraction)
            != ('GOLDEN' if side == 'LONG' else 'DEATH', float(height), float(fraction))):
        raise ValueError('ENTRY38_KERNEL_INTERSECTION_DRIFT')
    return side, height, fraction


def enumerate_breaks(values):
    """Independent, direct within-class residual calculation, no prefix-sum code."""
    ordered = sorted(values)

    def residuals(cluster):
        mean = sum(cluster) / len(cluster)
        return sum((point - mean) ** 2 for point in cluster)

    options = [(residuals(ordered[:i]) + residuals(ordered[i:]), (ordered[i-1] + ordered[i]) / 2)
               for i in range(2, len(ordered) - 1) if ordered[i-1] < ordered[i]]
    if not options:
        return (), None
    least = min(error for error, _ in options)
    return tuple(threshold for error, threshold in options if error == least), least


def _classify(value, thresholds):
    outcomes = {'NEAR' if value <= threshold else 'FAR' for threshold in thresholds}
    return next(iter(outcomes)) if len(outcomes) == 1 else 'UNPROVEN'


def _audit_case(market, side, rows, expected):
    end = market.bar_end
    prefix = []
    chosen = None
    for previous, current in zip(rows, rows[1:]):
        stamp = DT(current['bar_end'])
        if stamp > end:
            break
        crossing = segment_intersection(previous, current)
        if crossing is None:
            continue
        direction, raw, fraction = crossing
        height = F(str(float(raw)))
        ratio = abs(height) / F(current['close'])
        if stamp == end:
            chosen = direction, raw, fraction, ratio, previous, current
        elif direction == side and height * F(market.height) > 0:
            prefix.append((stamp, ratio))
    if chosen is None:
        raise ValueError('ENTRY38_NO_TARGET_CROSS')
    direction, raw, fraction, ratio, previous, current = chosen
    if (direction != side or float(raw) != float(market.height) or DT(previous['bar_end']) != market.previous_end
            or F(current['close']) != F(market.close) or F(current['volume']) != F(market.volume)
            or F(previous['volume']) != F(market.previous_volume) or market.confirmed_at < end):
        raise ValueError('ENTRY38_TARGET_INPUT_DRIFT')
    before = tuple(prefix[-20:])
    ends, values = tuple(zip(*before, strict=True))
    if (len(ends) != 20 or tuple(map(DT, expected['references'])) != ends or F(expected['distance']) != ratio):
        raise ValueError('ENTRY38_PREVIOUS_MARKET_IDENTITY')
    full, error = enumerate_breaks(values)
    frozen, _ = enumerate_breaks(values[:15])
    f20, f15 = _classify(ratio, full), _classify(ratio, frozen)
    stable = f20 == f15 and f20 != 'UNPROVEN'
    for j, expected_holdout in enumerate(expected['holdouts'], 15):
        rolling, _ = enumerate_breaks(values[:j])
        a, b = _classify(values[j], frozen), _classify(values[j], rolling)
        if (DT(expected_holdout['end']) != ends[j] or DT(expected_holdout['fit_through']) != ends[j-1]
                or ends[j-1] >= ends[j] or (expected_holdout['frozen'], expected_holdout['rolling']) != (a, b)
                or tuple(map(F, expected_holdout['rolling_thresholds'])) != rolling):
            raise ValueError('ENTRY38_HOLDOUT_DRIFT')
        stable = stable and a == b and a != 'UNPROVEN'
    result = f20 if stable else 'UNPROVEN'
    if (len(expected['holdouts']) != 5 or tuple(map(F, expected['full_thresholds'])) != full
            or tuple(map(F, expected['first_fifteen_thresholds'])) != frozen or F(expected['full_error']) != error
            or (expected['full'], expected['first_fifteen'], expected['geometry']) != (f20, f15, result)):
        raise ValueError('ENTRY38_NATURAL_BREAK_DRIFT')
    return dict(bar_end=end, confirmed_at=market.confirmed_at, intersection=str(raw), fraction=str(fraction),
                normalized=str(ratio), previous_dif=previous['dif'], previous_dea=previous['dea'],
                current_dif=current['dif'], current_dea=current['dea'], price=current['close'], stable=result,
                first_fifteen_thresholds=tuple(map(str, frozen)), full_thresholds=tuple(map(str, full)))


def audit():
    saved = json.loads(listing.cmp.checked('output/subing-original-evidence-37/entry/report.json', ENTRY37))['cases']
    facts = {key: listing.previous.entry29._restore({'facts': {'market': row['market'],
             'side': row['group'].split(':')[0], 'basis': 'EMA21', 'prior': ()}}) for key, row in saved.items()}
    tapes, overlap = listing._store_tapes(facts)
    rows, counts = {}, Counter()
    for key, local in facts.items():
        old = saved[key]
        if local.market.bar_end > DT(listing.LAST):
            raise ValueError('ENTRY38_OUTSIDE_ANSWERED_HISTORICAL_WINDOW')
        rows[key] = _audit_case(local.market, local.side, tapes[local.market.contract][0], old['geometry'])
        human, actual = old['original_geometry'], old['actions']['actual']['original_action']
        counts['geometry' if human else 'geometry_unanswered'] += 1
        counts['action' if actual else 'action_unanswered'] += 1
        rows[key].update(human_geometry=human, human_action=actual, research_action=old['actions']['actual']['stable'],
                         evidence_roles={'geometry': human is not None, 'action': actual is not None},
                         source_sha256=tapes[local.market.contract][1])
    close, far = rows['A34'], rows['A29']
    lower, upper = F(close['normalized']), F(far['normalized'])
    if not lower < upper or close['full_thresholds'] != far['full_thresholds']:
        raise ValueError('ENTRY38_COUNTEREXAMPLE_IDENTITY')
    bounds = dict(observed_separation_only=(str(lower), str(upper)),
                  shared_machine_break=close['full_thresholds'], target_gap=str(upper-lower),
                  course_or_owner_predeclared_threshold=None)
    return dict(rows=rows, counts=counts, matched_training_rows=overlap, a34_a29=bounds,
                independently_matched_geometry=len(rows), d3_passed=False, intent=None)


if __name__ == '__main__':
    OUTPUT.mkdir(parents=True, exist_ok=True)
    result = dict(sources=sources(), audit=audit(), frames=_published_stills())
    raw = listing.cmp.encoded(result) + b'\n'
    if sha256(raw).hexdigest() != '6409525923273009595243d205af9d85170c2cb2212a97b45634ad3eec18a62d':
        raise ValueError('ENTRY38_SOURCE_OR_RESULT_DRIFT')
    report = OUTPUT / 'report.json'
    if not report.exists():
        with report.open('xb') as handle:
            handle.write(raw)
    if report.read_bytes() != raw:
        raise ValueError('ENTRY38_REPORT_DRIFT')
    print(json.dumps(dict(cards=result['sources']['cards'], lessons=result['sources']['lessons'],
                          paragraphs=result['sources']['paragraphs'], counted=result['audit']['counts'],
                          matched=result['audit']['independently_matched_geometry']), ensure_ascii=False))
