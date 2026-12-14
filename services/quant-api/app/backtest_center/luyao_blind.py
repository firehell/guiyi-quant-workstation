"""Two-pass blind annotations in the Backtest Center's existing RunStore."""

from collections import Counter
from contextlib import nullcontext
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .codec import digest, encode
from .errors import BacktestError
from .native_products import require_backtest_product
from .store import RunStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS bt_luyao_blind (
    study_id TEXT PRIMARY KEY, request_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL, windows TEXT NOT NULL, protocol TEXT NOT NULL,
    code_digest TEXT NOT NULL, prefixes TEXT NOT NULL, prefix_digest TEXT NOT NULL,
    result TEXT, result_digest TEXT, revealed_at TEXT
)
"""
LABEL_SCHEMA = """
CREATE TABLE IF NOT EXISTS bt_luyao_blind_reviews (
    study_id TEXT NOT NULL REFERENCES bt_luyao_blind(study_id),
    reviewer TEXT NOT NULL CHECK (reviewer IN ('A','B')), locked_at TEXT NOT NULL,
    labels TEXT NOT NULL, label_digest TEXT NOT NULL, PRIMARY KEY(study_id, reviewer)
)
"""
SHANGHAI = ZoneInfo("Asia/Shanghai")
Reviewer = Literal["A", "B"]
Price = Annotated[Decimal, Field(gt=0, max_digits=22, decimal_places=8)]


class BlindInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class BlindWindow(BlindInput):
    product: str = Field(pattern=r"^[a-zA-Z]{1,8}$")
    sampling_arm: Literal["natural", "opportunity"] | None = None
    since: date
    cutoff: AwareDatetime
    through: date
    cohort: Literal["discovery", "replication"]

    @model_validator(mode="after")
    def bounds(self):
        local = self.cutoff.astimezone(SHANGHAI)
        if not self.since <= local.date() <= self.through or (self.through-self.since).days > 366:
            raise ValueError("BLIND_WINDOW_INVALID")
        object.__setattr__(self, "product", self.product.lower())
        object.__setattr__(self, "cutoff", local)
        return self


class CreateStudy(BlindInput):
    request_key: str = Field(pattern=r"^[a-zA-Z0-9._:-]{1,100}$")
    review_mode: Literal["CLASSIC", "ENTRY_MANAGEMENT"] = "CLASSIC"
    windows: list[BlindWindow] = Field(min_length=6, max_length=32)

    @model_validator(mode="after")
    def unrelated_windows(self):
        groups = Counter(w.cohort for w in self.windows)
        if min(groups["discovery"], groups["replication"]) < 3:
            raise ValueError("BLIND_COHORT_TOO_SMALL")
        for i, window in enumerate(self.windows):
            for prior in self.windows[:i]:
                if prior.product == window.product and (
                    prior.cohort != window.cohort or prior.since <= window.through and window.since <= prior.through
                ):
                    raise ValueError("BLIND_CASE_OVERLAP")
        return self


class CaseLabel(BlindInput):
    case_id: str = Field(pattern=r"^W[0-9]{2}$")
    direction: Literal["LONG", "SHORT", "NEUTRAL"]
    anchor: Price | None
    pressure: Price | None
    route: Literal["ANCHOR", "ABSOLUTE_REVERSAL", "UNRESOLVED"] | None = None
    trigger_i: int | None = Field(default=None, ge=0, strict=True)
    invalidation: Price | None = None
    take: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def decision(self):
        if self.take and (self.direction == "NEUTRAL" or (self.anchor is None and self.route != "ABSOLUTE_REVERSAL") or self.pressure is None):
            raise ValueError("BLIND_ENTRY_REQUIRES_LEVELS_AND_SIDE")
        return self


class ReviewSheet(BlindInput):
    prefix_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    labels: list[CaseLabel] = Field(min_length=1, max_length=32)


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bt_luyao_blind'").fetchone()


def _study(db, study_id):
    row = db.execute("SELECT * FROM bt_luyao_blind WHERE study_id=?", (study_id,)).fetchone() if _exists(db) else None
    if row is None:
        raise BacktestError("BLIND_STUDY_NOT_FOUND")
    return row


def _reviews(db, study_id):
    return db.execute("SELECT * FROM bt_luyao_blind_reviews WHERE study_id=? ORDER BY reviewer", (study_id,)).fetchall()


def _checked_json(payload, expected):
    value = json.loads(payload)
    if digest(value) != expected:
        raise BacktestError("BLIND_ARCHIVE_DIGEST_MISMATCH")
    return value


def _requested(windows):
    return [{k: v for k, v in w.items() if k != "_visible_since"} for w in windows]


def _view(db, row, *, detail=True):
    reviews = _reviews(db, row["study_id"])
    revealed = row["result"] is not None
    locks = {r["reviewer"]: {"locked_at": r["locked_at"], "label_digest": r["label_digest"]} for r in reviews}
    windows = json.loads(row["windows"])
    view = dict(study_id=row["study_id"], strategy_id="luyao_price_action", created_at=row["created_at"],
                revealed_at=row["revealed_at"], case_count=len(windows), locked_reviewers=list(locks),
                status="REVEALED" if revealed else ("READY_TO_REVEAL" if len(reviews) == 2 else "OPEN"))
    if detail:
        view.update(prefix_digest=row["prefix_digest"], prefixes=_checked_json(row["prefixes"], row["prefix_digest"]),
                    protocol=json.loads(row["protocol"]), code_digest=row["code_digest"], review_locks=locks,
                    windows=_requested(windows) if revealed else None,
                    labels={r["reviewer"]: _checked_json(r["labels"], r["label_digest"]) for r in reviews} if revealed else None,
                    result=_checked_json(row["result"], row["result_digest"]) if revealed else None,
                    result_digest=row["result_digest"])
    if detail and revealed:
        from .luyao_sampling import read_sampling_audit
        if audit := read_sampling_audit(db, row["study_id"]):
            if audit["prefix_digest"] != row["prefix_digest"] or audit["windows_digest"] != digest(_requested(windows)):
                raise BacktestError("BLIND_SAMPLING_AUDIT_WINDOW_MISMATCH")
            view["sampling_audit"] = audit
    if detail and not revealed:
        view["protocol"].pop("criteria", None)
    if json.loads(row["protocol"]).get("review_mode") == "ENTRY_MANAGEMENT":
        from .luyao_management import management_view
        state = management_view(db, row["study_id"], history=revealed, detail=detail)
        if state is not None:
            if not revealed:
                view["status"] = "MANAGING"
            if detail:
                view["management"] = state
    return view


def read_study(store, study_id):
    with store.connection() as db:
        return _view(db, _study(db, study_id))


def list_studies(store, offset=0, limit=50):
    with store.connection() as db:
        if not _exists(db):
            return {"items": [], "total": 0}
        total = db.execute("SELECT COUNT(*) FROM bt_luyao_blind").fetchone()[0]
        rows = db.execute("SELECT * FROM bt_luyao_blind ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset))
        return {"items": [_view(db, row, detail=False) for row in rows], "total": total}


def _prior_course_windows():
    samples = json.loads(files("app.services.strategy_center").joinpath("luyao_samples.json").read_text(encoding="utf-8"))
    result = [(s["source"]["product"], s["first_bar_end"][:10], r["through"]) for r in samples for s in r["segments"]]
    # The separate physical/lecture comparison also used AP and FU from Nov 4;
    # the last Friday night session in the lecture belongs to Monday Dec 8.
    result.extend([("ap", "2025-11-04", "2025-12-05"), ("fu", "2025-11-04", "2025-12-08")])
    result.extend((product, "2025-11-04", "2025-12-08") for product in ("p", "ta", "sf", "v"))
    return result


def _preview_reader(store):
    from .worker import default_store_path
    formal = default_store_path()
    preview = Path(__file__).resolve().parents[4] / ".run/backtest-preview/runs.sqlite3"
    if store.path == formal.resolve() and preview.exists():
        return RunStore.open_reader(preview).connection()
    return nullcontext(None)


def _check_unseen(db, windows, preview):
    for window in windows:
        require_backtest_product(window["product"])
    history = _prior_course_windows()
    if _exists(db):
        for row in db.execute("SELECT windows FROM bt_luyao_blind"):
            history.extend((w["product"], w.get("_visible_since", w["since"]), w["through"]) for w in json.loads(row["windows"]))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bt_luyao_pairs'").fetchone():
        for row in db.execute("SELECT windows FROM bt_luyao_pairs"):
            history.extend((w["product"], w.get("_visible_since", w["since"]), w["through"])
                           for w in json.loads(row["windows"]))
    for w in windows:
        first_visible = w.get("_visible_since", w["since"])
        if any(p == w["product"] and first <= w["through"] and first_visible <= last for p, first, last in history):
            raise BacktestError("BLIND_PREVIOUSLY_USED_WINDOW")
        overlap = """SELECT 1 FROM bt_runs WHERE status='SUCCEEDED' AND lower(json_extract(config,'$.product'))=?
                     AND json_extract(config,'$.warmup_start')<=? AND json_extract(config,'$.end')>=? LIMIT 1"""
        if any(reader.execute(overlap, (w["product"], w["through"], first_visible)).fetchone()
               for reader in (db, preview) if reader is not None):
            raise BacktestError("BLIND_PRIOR_BACKTEST_OVERLAP")
        history.append((w["product"], first_visible, w["through"]))


def _retry(db, key, windows, mode):
    row = db.execute("SELECT * FROM bt_luyao_blind WHERE request_key=?", (key,)).fetchone() if _exists(db) else None
    if row and (_requested(json.loads(row["windows"])) != _requested(windows) or json.loads(row["protocol"]).get("review_mode", "CLASSIC") != mode):
        raise BacktestError("BLIND_REQUEST_KEY_CONFLICT")
    return _view(db, row) if row else None


def _market():
    from . import luyao_blind_market
    return luyao_blind_market


def _code_id(market, mode=None):
    from app.backtest_center import luyao_strategy
    modules = [market, luyao_strategy]
    if mode == "ENTRY_MANAGEMENT":
        from . import luyao_management, luyao_sampling, luyao_risk_path
        from app.backtest_center import luyao_intraday
        modules.extend([luyao_management, luyao_sampling, luyao_intraday, luyao_risk_path])
    return digest([sha256(Path(module.__file__).read_bytes()).hexdigest() for module in modules])


def _protocol(market, mode):
    if mode == "ENTRY_MANAGEMENT":
        return {**market.PROTOCOL, "review_mode": mode, "management_version": "locked_close_decision_v1"}
    return market.PROTOCOL


def create_study(store, request, *, sampling_audit=None):
    from .luyao_enrollment import DESIGN as ENROLLMENT_DESIGN, PREVIOUS_DESIGN
    from .luyao_sampling import DESIGN as ARCHIVED_DESIGN

    for window in request.windows:
        require_backtest_product(window.product)
    if request.request_key in {ARCHIVED_DESIGN, PREVIOUS_DESIGN, ENROLLMENT_DESIGN} and sampling_audit is None:
        raise BacktestError("BLIND_SAMPLING_AUDIT_REQUIRED")
    windows = [w.model_dump(mode="json", exclude_none=True) for w in request.windows]
    with store.connection() as db:
        if existing := _retry(db, request.request_key, windows, request.review_mode):
            return existing
        with _preview_reader(store) as preview:
            _check_unseen(db, windows, preview)
    market = _market()
    protocol = encode(_protocol(market, request.review_mode))
    code = _code_id(market, request.review_mode)
    raw = market.prepare(windows)
    if len(raw) != len(windows):
        raise BacktestError("BLIND_PREFIX_COUNT_MISMATCH")
    prefixes = []
    stored_windows = []
    for i, (w, prepared) in enumerate(zip(windows, raw, strict=True), 1):
        prefix = dict(prepared)
        first_visible = date.fromisoformat(prefix.pop("_visible_since"))
        if first_visible > date.fromisoformat(w["cutoff"][:10]):
            raise BacktestError("BLIND_PREFIX_BOUNDS_INVALID")
        stored_windows.append({**w, "_visible_since": min(w["since"], first_visible.isoformat())})
        prefixes.append({**prefix, "case_id": f"W{i:02d}"})
    study_id = uuid4().hex
    with store.connection(write=True) as db:
        db.execute(SCHEMA)
        db.execute(LABEL_SCHEMA)
        if existing := _retry(db, request.request_key, windows, request.review_mode):
            return existing
        with _preview_reader(store) as preview:
            _check_unseen(db, stored_windows, preview)
        db.execute("""INSERT INTO bt_luyao_blind
            (study_id,request_key,created_at,windows,protocol,code_digest,prefixes,prefix_digest)
            VALUES (?,?,?,?,?,?,?,?)""", (study_id, request.request_key, datetime.now(UTC).isoformat(),
                                         encode(stored_windows), protocol, code, encode(prefixes), digest(prefixes)))
        sealed = _study(db, study_id)
        if sampling_audit is not None:
            if request.request_key == ENROLLMENT_DESIGN:
                from .luyao_enrollment import store_enrollment_audit as store_audit
            else:
                from .luyao_sampling import store_sampling_audit as store_audit
            store_audit(db, sealed, sampling_audit, expected_prefix=digest(prefixes))
        return _view(db, sealed)


def lock_review(store, study_id, reviewer, sheet):
    labels = sorted((label.model_dump(mode="json", exclude_unset=True) for label in sheet.labels), key=lambda x: x["case_id"])
    with store.connection(write=True) as db:
        row = _study(db, study_id)
        prefixes = _checked_json(row["prefixes"], row["prefix_digest"])
        if sheet.prefix_digest != row["prefix_digest"]:
            raise BacktestError("BLIND_PREFIX_MISMATCH")
        if [r["case_id"] for r in labels] != [p["case_id"] for p in prefixes]:
            raise BacktestError("BLIND_ALL_CASES_REQUIRED")
        extended = json.loads(row["protocol"]).get("review_mode") == "ENTRY_MANAGEMENT"
        for label, prefix in zip(labels, prefixes, strict=True):
            if not extended:
                if any(k in label for k in ("route", "trigger_i", "invalidation")):
                    raise BacktestError("BLIND_CLASSIC_LABEL_REQUIRED")
                continue
            if not label.get("route"):
                raise BacktestError("BLIND_ROUTE_REQUIRED")
            series = prefix.get("minute_bars" if label["route"] == "ABSOLUTE_REVERSAL" else "bars", [])
            trigger = label.get("trigger_i")
            if trigger is not None and (label["route"] == "UNRESOLVED" or trigger not in {bar["i"] for bar in series}):
                raise BacktestError("BLIND_TRIGGER_OUTSIDE_PREFIX")
            if label["take"]:
                if trigger is None or not label.get("invalidation") or label["route"] == "UNRESOLVED":
                    raise BacktestError("BLIND_ENTRY_TRIGGER_REQUIRED")
                sign = 1 if label["direction"] == "LONG" else -1
                reference = Decimal(prefix["current"])
                if (sign * (reference - Decimal(label["invalidation"])) <= 0
                        or sign * (Decimal(label["pressure"]) - reference) <= 0):
                    raise BacktestError("BLIND_ENTRY_LEVEL_DIRECTION")
        prior = db.execute("SELECT label_digest FROM bt_luyao_blind_reviews WHERE study_id=? AND reviewer=?",
                           (study_id, reviewer)).fetchone()
        if prior and prior["label_digest"] != digest(labels):
            raise BacktestError("BLIND_REVIEW_LOCKED")
        if not prior:
            db.execute("INSERT INTO bt_luyao_blind_reviews VALUES (?,?,?,?,?)",
                       (study_id, reviewer, datetime.now(UTC).isoformat(), encode(labels), digest(labels)))
        return _view(db, row)


def reveal_study(store, study_id):
    with store.connection() as db:
        row = _study(db, study_id)
        prior = _view(db, row)
        if prior["status"] == "REVEALED":
            return prior
        if prior["status"] == "MANAGING":
            return prior
        if prior["status"] != "READY_TO_REVEAL":
            raise BacktestError("BLIND_REVIEWS_INCOMPLETE")
        labels = {r["reviewer"]: _checked_json(r["labels"], r["label_digest"]) for r in _reviews(db, study_id)}
        windows = json.loads(row["windows"])
    market = _market()
    if _code_id(market, prior["protocol"].get("review_mode")) != row["code_digest"] or _protocol(market, prior["protocol"].get("review_mode")) != json.loads(row["protocol"]):
        raise BacktestError("BLIND_PROTOCOL_CHANGED")
    result = market.reveal(_requested(windows), prior["prefixes"], labels)
    with store.connection(write=True) as db:
        row = _study(db, study_id)
        if prior["protocol"].get("review_mode") == "ENTRY_MANAGEMENT" and row["result"] is None:
            from .luyao_management import start_management
            if start_management(db, study_id, result, labels):
                return _view(db, row)
        if row["result"] is None:
            db.execute("UPDATE bt_luyao_blind SET result=?,result_digest=?,revealed_at=? WHERE study_id=?",
                       (encode(result), digest(result), datetime.now(UTC).isoformat(), study_id))
        elif row["result_digest"] != digest(result):
            raise BacktestError("BLIND_REVEAL_CONFLICT")
        return _view(db, _study(db, study_id))
