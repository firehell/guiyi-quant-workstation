"""Verify local course indexes. Missing text is offline ASR, not manual audio certification."""
from hashlib import file_digest, sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-relearn-20261222/sources'
SOURCE = ROOT.parent / '期货学习资料/苏冰一二三期合集'
DATA = ROOT.parent / 'subing-knowledge-foundation-data'
ARCHIVE = DATA / 'third-camp-v2'
MODEL = DATA / 'models/whisper-turbo'
BATCH = {14: (1, 5, 9), 15: (11, 12, 15, 21), 16: (10, 19, 20, 26),
         19: (4, 14, 23, 24, 25), 21: (2, 3, 8, 18, 22)}


def check(ok):
    if not ok:
        raise ValueError('COURSE_SOURCE_DRIFT')


def fingerprint(path):
    check(path.resolve() == path)
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def save(target, data):
    check(target.resolve() == target and target.parent == OUT)
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
    if not target.exists():
        with TemporaryDirectory(dir=OUT) as temp:
            staged = Path(temp) / 'new'
            staged.write_bytes(raw)
            os.link(staged, target)
    check(target.read_bytes() == raw)


def transcribe(path, pin, start):
    import mlx_whisper
    import numpy as np

    check((MODEL / 'weights.npz').is_file())
    raw = subprocess.check_output(['/opt/homebrew/bin/ffmpeg', '-nostdin', '-loglevel', 'error', '-ss', str(start),
                                   '-i', str(path), '-t', '300', '-ac', '1', '-ar', '16000', '-f', 's16le', '-'])
    signal = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768
    data = mlx_whisper.transcribe(signal, path_or_hf_repo=str(MODEL), language='zh', verbose=None,
                                  temperature=0.0, condition_on_previous_text=False)
    rows = [{k: row[k] for k in ('start', 'end', 'text', 'avg_logprob')} for row in data['segments']]
    return dict(source=pin, start=start, video=path.name, segments=rows, model='local-whisper-turbo')


def review(camp, lesson, path, pin, generate):
    if camp == 3:
        return [fingerprint(ARCHIVE / 'courses' / f'{lesson:03}.md')]
    directory = OUT
    for batch, ids in BATCH.items():
        if camp == 1 and lesson in ids:
            directory = ROOT / f'output/subing-original-evidence-{batch}/course-index'
    seconds = subprocess.check_output(['/opt/homebrew/bin/ffprobe', '-v', 'error', '-show_entries',
                                       'format=duration', '-of', 'csv=p=0', str(path)])
    files = []
    for start in range(0, math.ceil(float(seconds)), 300):
        name = f'{lesson:03}-{start}.json'
        target = directory / (f'{camp}-' + name if directory == OUT else name)
        if not target.exists() and generate and directory == OUT:
            save(target, transcribe(path, pin, start))
            print('TRANSCRIBED', camp, lesson, start, flush=True)
        item = json.loads(target.read_bytes())
        check(item['source'] == pin and item['video'] == path.name and item['start'] == start and
              isinstance(item['segments'], list))
        files.append(fingerprint(target))
    return files


def packets(path):
    """Include both encoded tracks, packet timing and extradata. Ignore container metadata."""
    data = subprocess.check_output(['/opt/homebrew/bin/ffmpeg', '-nostdin', '-loglevel', 'error',
                                    '-i', str(path), '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy',
                                    '-f', 'framehash', '-hash', 'sha256', '-'])
    check(b'\n0,' in data and b'\n1,' in data)
    return sha256(data).hexdigest()


def inventory(generate):
    check(OUT.resolve() == OUT)
    if generate:
        OUT.mkdir(parents=True, exist_ok=True)
    assets = json.loads((ARCHIVE / 'archive.json').read_bytes())['assets']
    known = {a['name']: (a['course'], a['sha256']) for a in assets}
    check(len(known) == len(assets) == 61)
    rows, seen, tracks = [], {}, {}
    for camp, count in ((1, 27), (2, 15), (3, 23)):
        folder, = SOURCE.glob(f'{camp}.*')
        videos = sorted(folder.glob('*.mp4'))
        check(len(videos) == count)
        for i, video in enumerate(videos, 1):
            check(video.name.partition('.')[0] == (str(i) if camp == 3 and i >= 21 else f'{i:03}'))
            pin = fingerprint(video)
            if camp == 3:
                check(known[video.name] == (i, pin))
            origin = seen.get(pin)
            timeline = packets(video) if camp == 2 or (camp == 1 and 8 <= i <= 22) else None
            if timeline:
                origin = tracks.get(timeline, origin)
                tracks.setdefault(timeline, [camp, i])
            files = [] if origin else review(camp, i, video, pin, generate)
            rows.append(dict(camp=camp, lesson=i, source=pin, timeline=timeline, duplicate=origin, index=files))
            seen.setdefault(pin, [camp, i])
            print('INDEX', camp, i, len(files), origin, flush=True)
    for a in assets:
        if not a['name'].endswith('.mp4'):
            path = folder / a['name']
            check(path.parent == folder and fingerprint(path) == a['sha256'])
    raw = dict(lessons=rows, archive=fingerprint(ARCHIVE / 'archive.json'),
               rules=fingerprint(ARCHIVE / 'refined/rules.json'))
    dest = OUT / 'lessons.json'
    check(generate or dest.is_file())
    save(dest, raw)
    print('SOURCES', len(rows), len(seen), sum(not r['duplicate'] for r in rows), fingerprint(dest))


if __name__ == '__main__':
    if sys.argv[1:] == ['--complete']:
        python = str(DATA / 'third-camp-tools/bin/python')
        os.execve(python, [python, '-B', __file__, '--local'],
                  dict(os.environ, HF_HUB_OFFLINE='1', NUMBA_CACHE_DIR=str(OUT / 'cache')))
    check(sys.argv[1:] in (['--check'], ['--local']))
    inventory(sys.argv[1:] == ['--local'])
