"""Score only the registered transcript prefixes of historical review 10. No CLI or browser import."""
from dataclasses import dataclass
from datetime import datetime
import json
import re

from scripts.research import subing_original_review10 as board


SEAL = '5926b413df313632b2c8e2cba939dcbb63f14fe942b9f30486b2d395151fbde7'
RENDER = '419117047243480372649a66bbb171220cc08f06e319c4deb080ea734d5d959a'


@dataclass(frozen=True)
class Receipt:
    sha256: str
    received_at: datetime


RECEIPTS: tuple[Receipt, ...] = (
    Receipt('ef25ede081dac896f43ae0b27be71865c049da3b52725b83f8d99fb8c47376ea',
            datetime.fromisoformat('2026-12-13T05:47:05.797066+00:00')),
)


def _reconcile(paper, directory, receipts):
    result = board._evaluate(paper)
    prior = ()
    when = paper.rendered_at
    sources = {}
    for receipt in receipts:
        if (not re.fullmatch('[0-9a-f]{64}', receipt.sha256)
                or not board.score._aware(receipt.received_at) or receipt.received_at <= when):
            raise ValueError('OWNER23_RECEIPT')
        raw = board.score._pinned(directory / (receipt.sha256 + '.txt'), receipt.sha256)
        lines = tuple(raw.decode().strip().splitlines())
        if len(lines) <= len(prior) or lines[:len(prior)] != prior:
            raise ValueError('OWNER23_CHANGED_OR_REPEATED_ANSWER')
        result = board._evaluate(paper, raw, receipt.received_at)
        for number in range(max(1, len(prior)), len(lines)):
            sources[f'U{number:02d}'] = dict(digest=receipt.sha256, received_at=receipt.received_at.isoformat())
        prior, when = lines, receipt.received_at
    return dict(result, sources=sources, intent=None, oos=False)


def report():
    identity, paper = board.run()
    if identity['seal'] != SEAL or identity['receipt'] != RENDER:
        raise ValueError('OWNER23_ORIGINAL_PAPER_DRIFT')
    return _reconcile(paper, board.ROOT / 'output/subing-original-owner-review', RECEIPTS)


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, sort_keys=True, indent=2))
