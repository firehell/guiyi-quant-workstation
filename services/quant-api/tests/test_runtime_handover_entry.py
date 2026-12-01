from io import StringIO
from contextlib import contextmanager

from app import runtime_entry


def test_feed_entry_uses_factory_without_rqdata(monkeypatch):
    seen = []
    @contextmanager
    def session():
        yield object()
    class Feed:
        def run_forever(self, **kwargs):
            seen.append('run')
    monkeypatch.setattr(runtime_entry, 'build_market_feed_service', lambda s: Feed(), raising=False)
    result = runtime_entry.main(['market-feed'], session_factory=session,
                                stdout=StringIO(), stderr=StringIO())
    assert result == 0
    assert seen == ['run']
