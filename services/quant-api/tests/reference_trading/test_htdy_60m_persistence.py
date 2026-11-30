"""Real Reference repository and retired stream boundaries; synthetic bars, isolated databases only."""
from datetime import timedelta
from decimal import Decimal
import math

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.market_data.domain import CanonicalBar
from app.market_data.market_read_service import MarketReadWindow
from app.reference_trading.composition import build_forward_reference_worker
from app.reference_trading.htdy_activation import apply_htdy_activation, htdy_identity, plan_htdy_activation
from app.reference_trading.inbox import ReferenceInboxRepository
from app.reference_trading.live_wake import InboxForwardLiveWake
from app.reference_trading.models import ReferenceActionRow, ReferenceBatch, ReferenceInboxDelivery, ReferenceTradeRow
from app.reference_trading.repository import ReferenceRepository
from tests.reference_trading.test_htdy_60m_forward import Read, original
from tests.alembic.conftest import isolated_postgres_engine  # noqa: F401
from tests.reference_trading.test_repository_postgresql import reference_postgresql  # noqa: F401


@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=pytest.mark.isolated_postgresql)])
def factory(request):
    engine = (request.getfixturevalue("reference_postgresql") if request.param == "postgresql"
              else create_engine("sqlite+pysqlite:///:memory:"))
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


class RollingRead(Read):
    def __init__(self):
        super().__init__()
        start = self.bars[0].bar_end
        values = [Decimal(3500 + int(300*math.sin(i*2*math.pi/12))) for i in range(50)]
        self.all_bars = tuple(CanonicalBar(start+timedelta(hours=i), start.date(),
            close-10, close+5, close-15, close, Decimal(100), None, None)
            for i, close in enumerate(values))
        self.select(31)

    def select(self, index):
        self.bars = self.all_bars[index-31:index+1]

    def bars_until(self, query, *, trading_day, end, limit=32):
        assert query.frequency.value == "60m" and limit in {32, 64}
        assert end == self.bars[-1].bar_end
        return MarketReadWindow("rb", "actual_dominant", "60m", trading_day, "RB2610",
            end, self.bars, ("RB2610",)*32)


def setup(factory, read):
    first = read.bars[-1].bar_end
    now = first-timedelta(minutes=2)
    plan = plan_htdy_activation(operational=("rb",), recording_start=first-timedelta(seconds=1),
        expires_at=now+timedelta(minutes=1), now=now, host="isolated", environment="isolated")
    apply_htdy_activation(factory, plan, expected_plan_hash=plan["plan_hash"], operational=("rb",), now=now)
    repo = ReferenceRepository(factory)
    repo.inbox_enabled = True
    inbox = ReferenceInboxRepository(factory)
    worker = build_forward_reference_worker(repository=repo, market_read=read, newow_reader=None,
        owner_segments=lambda *_: ("owner", "calc"),
        expected_endpoints=lambda *args: (args[-1],), newow_capability_ready=lambda *_: False,
        enabled=True)
    wake = object.__new__(InboxForwardLiveWake)
    wake._inbox, wake._worker = inbox, worker
    wake._after_stream_id = None
    wake._retry_after_by_stream = {}
    wake.stop_requested = lambda: False
    wake.request_history = lambda *_: None
    return repo, inbox, worker, wake


def test_legacy_pending_capture_is_preserved_without_evaluation(factory):
    read = RollingRead()
    repo, inbox, worker, wake = setup(factory, read)
    event = original(read)
    stream = htdy_identity("rb").stream_id
    from app.reference_trading.forward_inputs import capture_htdy_live
    # A retained pre-retirement capture is independent of current intake scope.
    capture = capture_htdy_live(read, htdy_identity("rb"),
        revision_id=repo.read_state(stream).revision_id,
        generation=1, after=None, now=event.confirmed_at, wake_kind="live_event",
        observation=event, event_bar_end=read.bars[-1].bar_end,
        expected_endpoints=lambda *a: (a[-1],), owner_segments=lambda *_: ("owner", "calc"))
    identifier = repo.capture_forward(capture)
    before = repo.read_pending_capture(stream)
    def forbidden(*_a, **_kw):
        pytest.fail("retired capture must not read market input")
    read.bars_until = forbidden
    wake._calculate_heads()
    worker.scan()
    assert worker.run_round() == 0
    assert repo.read_pending_capture(stream) == before
    assert not repo.has_pending_forward_capture()
    with factory() as db:
        assert db.get(ReferenceBatch, identifier).outcome == "pending"
        assert db.scalar(select(func.count()).select_from(ReferenceActionRow)) == 0


def test_retired_scope_never_calls_reference_commit(factory, monkeypatch):
    read = RollingRead()
    read.select(33)
    repo, inbox, worker, wake = setup(factory, read)
    def forbidden(*args, **kwargs):
        pytest.fail("retired stream must never commit a reference calculation")
    monkeypatch.setattr(repo, "commit_batch", forbidden)
    receipt = inbox.ingest(original(read))
    assert receipt.delivery_ids == ()
    wake._calculate_heads()
    assert inbox.next_heads() == ()
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ReferenceInboxDelivery)) == 0
        assert db.scalar(select(func.count()).select_from(ReferenceTradeRow)) == 0


def test_explicit_retired_worker_paths_reject_before_market_reads(factory):
    read = RollingRead()
    repo, inbox, worker, _ = setup(factory, read)
    stream = htdy_identity("rb").stream_id
    before = repo.load_checkpoint(stream)
    for call in (lambda: worker._read_input(stream, 'live_event', read.bars[-1].bar_end),
                 lambda: worker._service_for(stream)):
        with pytest.raises(ValueError, match="REFERENCE_STRATEGY_RETIRED"):
            call()
    assert repo.load_checkpoint(stream) == before
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ReferenceActionRow)) == 0
