"""One authorized break in the SH2703 observation stream, never a minute or a fill."""
from datetime import UTC, date, datetime
from app.subing_model.store import digest

VERSION = "subing_observation_gap_carry_v1"
DAY = date(2026, 12, 23)
LAST = datetime(2026, 12, 22, 14, 30, tzinfo=UTC)
END = datetime(2026, 12, 23, 7, tzinfo=UTC)
SEQUENCE = 868
TAIL = "6f293c937df661e64b20102316ae6d3b474ffa3665280fce74c2d93d6cad56f3"
PROJECTION = "1b1098d594369932aa9b6a78080e50313672ec743e97efc4de4c3ae6e732171c"
PREVIOUS_CODE = "c185e8356ab80199e65db190ad5f26bc7b74d0d1040ec1f1c013fd89bcfda39b"
RUN = "subing-portfolio-15-20261221T010218505313"


def approved_upgrade(run_id, original, current):
    from app.subing_paper_preflight import GAP_WRITER

    if run_id != RUN or digest(original) != PREVIOUS_CODE or digest(current) != GAP_WRITER:
        return False
    changed = {k for k in original.keys() | current.keys() if original.get(k) != current.get(k)}
    return changed == {f"services/quant-api/app/subing_portfolio_{name}.py"
                       for name in ("journal", "worker", "gap")}


def verify_prefix(run_id, events):
    """ModelStore already verifies the full chain. Also pin the exact old prefix."""
    previous = "0" * 64
    for seq, event in enumerate(events[:SEQUENCE], 1):
        previous = digest(dict(run_id=run_id, sequence=seq, event_id=event["event_id"],
                               input_hash=digest(event), previous_hash=previous))
    if previous != TAIL:
        raise ValueError("PORTFOLIO_GAP_PREFIX_DRIFT")


def gap_event(journal, now):
    from app.subing_portfolio_journal import stamp

    portfolio = journal.portfolio
    if (not journal.upgrade or journal.run_id != RUN or journal.sequence != SEQUENCE
            or journal.day != DAY or portfolio.last_at != LAST or journal.calendar_ends[-1] != END
            or journal.gap or digest(journal.projection()) != PROJECTION
            or journal.contexts["sh"]["contract"] != "SH2703"
            or portfolio.exit_owed or portfolio.unproven_marks
            or any(a.model.pending for a in portfolio.accounts.values())
            or {k: len(a.layers) for k, a in portfolio.accounts.items() if a.layers} != {"V2705": 1}):
        raise ValueError("PORTFOLIO_GAP_STATE_DRIFT")
    remaining = [t for t in journal.calendar_ends if t > LAST]
    opening = min(stamp(c["next_open"]) for c in journal.contexts.values())
    if len(remaining) != 465 or now.utcoffset() is None or not END < now < opening:
        raise ValueError("PORTFOLIO_GAP_WINDOW_INVALID")
    return dict(event_id=f"gap:{DAY}:{TAIL}", kind=VERSION, day=str(DAY),
                observed_at=now.isoformat(), last_observed_at=portfolio.last_observed_at.isoformat(),
                start=remaining[0].isoformat(), through=END.isoformat(), count=len(remaining),
                reason="PORTFOLIO_BATCH_INCOMPLETE", contract="SH2703", carried=["V2705"],
                previous_hash=TAIL, code_sha256=digest(journal.writer_hashes),
                completed_sha256="db4274636be00bf319cd19617a15b647d1337f103bd86d6687133deb36ba94c2")


def break_continuity(portfolio):
    """Forget discontinuous observations, never expire a position or exit obligation."""
    from guiyi_quant.indicators.subing_conditions import EntryWindow

    for account in portfolio.accounts.values():
        model = account.model
        observer = model.observer
        observer.day = observer.last_eod_day = observer.waiting = None
        observer.streak = 0
        model.pullback = None
        model.windows = {side: EntryWindow(model.contract, w.last_end) for side, w in model.windows.items()}
        model.latest_frame = model.latest_frame_at = None
        model.regime, model.regime_since = "UNKNOWN", None
