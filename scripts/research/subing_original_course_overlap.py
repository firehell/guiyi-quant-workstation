"""Compare encoded streams before treating differently wrapped course recordings as independent evidence."""
from collections import defaultdict
from hashlib import file_digest, sha256
from pathlib import Path
import re
from subprocess import run

from scripts.research.subing_original_batch6 import encoded, publish

ROOT = Path(__file__).resolve().parents[2]
CAMPS = ROOT.parent / '期货学习资料/苏冰一二三期合集'
OUTPUT = ROOT / 'output/subing-original-evidence-16/course-overlap.json'


def replay():
    groups = defaultdict(list)
    originals = []
    for camp, count in enumerate((27, 15, 23), 1):
        directory, = CAMPS.glob(f'{camp}.*')
        files = sorted(directory.glob('*.mp4'))
        if sorted(int(path.name.split('.')[0]) for path in files) != list(range(1, count + 1)):
            raise ValueError('COURSE_MEDIA_INVENTORY')
        for path in files:
            with path.open('rb') as stream:
                container = file_digest(stream, 'sha256').hexdigest()
            data = run(('/opt/homebrew/bin/ffmpeg', '-v', 'error', '-nostdin', '-i', str(path),
                        '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', '-f', 'streamhash', '-hash', 'sha256', '-'),
                       check=True, capture_output=True)
            hashes = re.findall(rb'^[01],[va],SHA256=([a-f0-9]{64})$', data.stdout, re.MULTILINE)
            if data.stderr or len(hashes) != 2:
                raise ValueError('COURSE_MEDIA_STREAMS')
            video, audio = [h.decode() for h in hashes]
            key = f"{camp}/{int(path.name.split('.')[0]):03d}"
            groups[(video, audio)].append(key)
            originals.append(dict(key=key, filename=path.name, container=container, video=video, audio=audio))
    return dict(method='FFMPEG_STREAM_COPY_PRIMARY_VIDEO_AUDIO_SHA256', originals=originals, groups=len(groups),
                identical_primary_streams=[v for v in groups.values() if len(v) > 1])


if __name__ == '__main__':
    report = replay()
    data = encoded(report)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    if not OUTPUT.exists():
        publish(OUTPUT, data)
    if OUTPUT.read_bytes() != data:
        raise ValueError('COURSE_MEDIA_DRIFT')
    print(sha256(data).hexdigest(), report['groups'], report['identical_primary_streams'])
