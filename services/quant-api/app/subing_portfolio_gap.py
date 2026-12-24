"""Two pinned interruptions of one Paper run, never minutes or fills."""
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
    from app.subing_paper_preflight import NIGHT_WRITER

    if run_id != RUN or digest(original) != PREVIOUS_CODE or digest(current) != NIGHT_WRITER:
        return False
    changed = {k for k in original.keys() | current.keys() if original.get(k) != current.get(k)}
    return changed == {f"services/quant-api/app/subing_portfolio_{name}.py"
                       for name in ("journal", "worker", "gap")}


def verify_prefix(run_id, events):
    """ModelStore already verifies the full chain. Also pin the exact old prefix."""
    previous = "0" * 64
    if len(events) < NIGHT_SEQUENCE:
        raise ValueError("PORTFOLIO_GAP_PREFIX_DRIFT")
    for seq, event in enumerate(events[:NIGHT_SEQUENCE], 1):
        previous = digest(dict(run_id=run_id, sequence=seq, event_id=event["event_id"],
                               input_hash=digest(event), previous_hash=previous))
        if seq == SEQUENCE and previous != TAIL:
            raise ValueError("PORTFOLIO_GAP_PREFIX_DRIFT")
    if previous != NIGHT_TAIL:
        raise ValueError("PORTFOLIO_GAP_PREFIX_DRIFT")


def gap_event(journal, now):
    from app.subing_portfolio_journal import stamp
    from app.subing_paper_preflight import GAP_WRITER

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
                previous_hash=TAIL, code_sha256=GAP_WRITER,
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


# A second interruption inside one trading day. No general late-event admission.
NIGHT_VERSION = "subing_flat_night_interruption_v1"
NIGHT_DAY = date(2026, 12, 24)
NIGHT_SEQUENCE = 982
NIGHT_TAIL = "7ff9b2faa88c2c5ebfe53f6eff897fcf01738b42272a21598dcb4d5fe14a3cee"
NIGHT_STATE = "578f46ab00a4fa253e7bbb05a2af1a297bdc6e7c114ccf252d6d054cf247cb11"
NIGHT_ORIGINALS = "14b6c4857c19a991cb03f6759f89f1dac16f18eb8e08390fc39f53ee2823e84a"
LATE_SHA = "c61ebcc0d347351d59c6a731611295f18236ef0dbab2dc6f32fab96c442382ff"
LATE_ID = "1798037678624-0"
NIGHT_LAST = datetime(2026, 12, 23, 14, 53, tzinfo=UTC)
NIGHT_END = datetime(2026, 12, 23, 18, 30, tzinfo=UTC)
REOPEN = datetime(2026, 12, 24, 1, tzinfo=UTC)


def night_event(journal, now):
    from datetime import timedelta
    from app.subing_paper_preflight import NIGHT_WRITER

    if now.utcoffset() is None or not NIGHT_END < now < REOPEN:
        raise ValueError("PORTFOLIO_NIGHT_WINDOW_INVALID")
    portfolio = journal.portfolio
    if (journal.run_id != RUN or not journal.upgrade or journal.sequence != NIGHT_SEQUENCE
            or not journal.gap or journal.night_gap or journal.day != NIGHT_DAY
            or digest(journal.writer_hashes) != NIGHT_WRITER or digest(journal.projection()) != NIGHT_STATE
            or portfolio.last_at != NIGHT_LAST or portfolio.exit_owed or portfolio.unproven_marks
            or any(a.layers or a.model.pending for a in portfolio.accounts.values())
            or journal.contexts["v"]["contract"] != "V2705"):
        raise ValueError("PORTFOLIO_NIGHT_STATE_DRIFT")
    skipped = tuple(t for t in journal.calendar_ends if NIGHT_LAST < t <= REOPEN)
    if (skipped != tuple(NIGHT_LAST + timedelta(minutes=i) for i in range(1, 218))
            or min(t for t in journal.calendar_ends if t > REOPEN) != REOPEN + timedelta(minutes=1)):
        raise ValueError("PORTFOLIO_NIGHT_SCHEDULE_DRIFT")
    return dict(kind=NIGHT_VERSION, event_id=f"gap:{NIGHT_DAY}:{NIGHT_TAIL}",
                day=str(NIGHT_DAY), start=skipped[0].isoformat(), through=skipped[-1].isoformat(),
                count=len(skipped), observed_at=now.isoformat(), reason="LATE_COMPLETED_MINUTE",
                last_observed_at=portfolio.last_observed_at.isoformat(), contract="V2705", carried=[],
                previous_hash=NIGHT_TAIL, code_sha256=NIGHT_WRITER, completed_sha256=NIGHT_ORIGINALS,
                late_stream_id=LATE_ID, late_sha256=LATE_SHA)
