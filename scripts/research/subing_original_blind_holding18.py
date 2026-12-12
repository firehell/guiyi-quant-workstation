"""Prepare the first offline holding question after the owner's sealed actual-volume decision."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import re

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import ResearchInputError
from scripts.research import subing_original_full_blind_holding as holding
from scripts.research import subing_original_review04 as page04
from scripts.research import subing_original_window_check as check


CASE = "2026-04-14"
FIRST_SEAL = check.BLIND_FIRST
IMAGE_SHA256 = page04.IMAGE
RECEIPT_SHA256 = "131535ea6c5d945cff49a44a6fe4dc1ebdc7cea643a9b3db786e6d0df3ab3971"
PROTOCOL_SHA256 = check.w.PROTOCOL_SHA
ONE_MINUTE = timedelta(minutes=1)
ANSWER_FIELDS = frozenset(("case_sha256", "public_image_sha256", "n2", "recorded_at", "response", "source_sha256"))


def _timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("BLIND_HOLDING18_NAIVE_TIME")
    return stamp


def _unique_keys(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("BLIND_HOLDING18_DUPLICATE_JSON")
    return value


def _sealed_opening(sealed_case, owner_answer, answer_sha256, public_receipt):
    if (holding.digest(owner_answer) != answer_sha256 or holding.digest(sealed_case) != FIRST_SEAL
            or holding.digest(public_receipt) != RECEIPT_SHA256):
        raise ValueError("BLIND_HOLDING18_DIGEST")
    envelope, answer, receipt = (json.loads(raw, object_pairs_hook=_unique_keys)
                                 for raw in (sealed_case, owner_answer, public_receipt))
    body = envelope["input"]
    signal = _timestamp(body["cutoff"])
    sealed_at, shown_at = _timestamp(envelope["sealed_at"]), _timestamp(receipt["rendered_at"])
    if (set(answer) != ANSWER_FIELDS or answer["case_sha256"] != FIRST_SEAL
            or answer["public_image_sha256"] != IMAGE_SHA256 or answer["n2"] != "OPEN_LONG" or answer["response"] != "开多"
            or not isinstance(answer["source_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", answer["source_sha256"])
            or not sealed_at < shown_at < _timestamp(answer["recorded_at"]) <= datetime.now(UTC)):
        raise ValueError("BLIND_HOLDING18_OWNER_ACTUAL_OPEN_UNPROVEN")
    if (receipt["seal_sha256"] != FIRST_SEAL or receipt["image_sha256"] != IMAGE_SHA256
            or receipt["cutoff"] != body["cutoff"] or _timestamp(receipt["sealed_at"]) != sealed_at
            or envelope["lane"] != "blind" or envelope["freeze_sha256"] != check.LOCK
            or envelope["input_sha256"] != holding.digest(holding.encoded(body))
            or (body["case"], body["trading_day"], body["contract"], body["frequency"], body["exchange"],
                body["status"], body["protocol_sha256"], body["provenance"]["rank1"]) !=
            (CASE, CASE, holding.CONTRACT, "15m", "DCE", check.w.seal.HAS_CASE, PROTOCOL_SHA256, holding.CONTRACT)
            or body["context"][-1]["bar_end"] != body["cutoff"]
            or signal.astimezone(check.w.blind.TZ).date().isoformat() != CASE):
        raise ValueError("BLIND_HOLDING18_QUESTION_SCOPE")
    forecasts = envelope["forecasts"]
    actual = forecasts["actual"]
    if (actual["counterfactual"] is not False or forecasts["equal"]["counterfactual"] is not True
            or forecasts["equal"]["intent"] is not None
            or actual["status"] not in ("OPEN", "OBSERVE", "DO_NOT_OPEN", "WAIT_EVIDENCE")):
        raise ValueError("BLIND_HOLDING18_MODEL_SCOPE")
    identity = {
        "case_sha256": FIRST_SEAL, "entry_owner_sha256": answer_sha256,
        "entry_model_sha256": holding.digest(holding.encoded(actual)), "protocol_sha256": PROTOCOL_SHA256,
        "entry_model_freeze_sha256": envelope["freeze_sha256"],
        "public_image_sha256": IMAGE_SHA256, "public_receipt_sha256": RECEIPT_SHA256,
        "owner_source_sha256": answer["source_sha256"],
    }
    # The old archive may have an extra intent field. Derive a distinct simulation ID
    # from the frozen *actual-volume* result without forwarding either archived intent.
    decision = {"status": actual["status"], "intent": None}
    if actual["status"] == "OPEN":
        decision["intent"] = dict(
            decision_id=f"holding18:{FIRST_SEAL}:independent-simulation", product=holding.PRODUCT,
            contract=holding.CONTRACT, frequency="15m", side="LONG", trading_day=body["trading_day"],
            confirmed_at=body["cutoff"], bar_end=body["cutoff"],
        )
    return body, decision, identity, {"status": actual["status"], "reasons": actual["reasons"]}


def _endpoint(source, freq, day, after):
    end, next_day = source.next_endpoint(freq, day, after)
    if end.utcoffset() is None or end <= after or next_day < day:
        raise ResearchInputError("BLIND_HOLDING18_ENDPOINT_SEQUENCE")
    return end, next_day


def _minute(source, end, day, *, previous=None):
    row = source.minute(end, day)
    bar = row.execution.bar
    if ((bar.product, bar.physical_contract, bar.frequency, bar.bar_end, bar.trading_day) !=
            (holding.PRODUCT, holding.CONTRACT, "1m", end, day)
            or not row.active_rank1 or row.received_at != end or not bar.source_identity
            or not bar.session_open_at < end <= bar.session_close_at):
        raise ResearchInputError("BLIND_HOLDING18_MINUTE_IDENTITY")
    if previous is not None:
        prior = previous.execution.bar
        start = prior.bar_end if bar.session_open_at == prior.session_open_at else bar.session_open_at
        if end != start + ONE_MINUTE:
            raise ResearchInputError("BLIND_HOLDING18_PHYSICAL_MINUTE_GAP")
    return row


def _context(source, case, cutoff, day, rows):
    context, provenance = source.context(BarFrequency.M15, day, cutoff)
    ends = [_timestamp(bar["bar_end"]) for bar in context]
    previous = {bar["bar_end"]: bar for bar in case["context"]}
    if (len(ends) < 2 or ends[-1] != cutoff or any(a >= b for a, b in zip(ends, ends[1:]))
            or any(bar != previous[bar["bar_end"]] for bar in context if bar["bar_end"] in previous)
            or context[-2] != case["context"][-1] or provenance.get("rank1") != holding.CONTRACT
            or not isinstance(provenance.get("prefix_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", provenance["prefix_sha256"])):
        raise ResearchInputError("BLIND_HOLDING18_MANAGEMENT_PREFIX")
    last = rows[-1].execution.bar
    start = max(ends[-2], last.session_open_at)
    span = [row.execution.bar for row in rows if start < row.execution.bar.bar_end <= cutoff]
    if (not span or len(span) > 15 or any(
            bar.bar_end != start + i * ONE_MINUTE or bar.trading_day != day or bar.session_open_at != last.session_open_at
            for i, bar in enumerate(span, 1)) or span[-1].bar_end != cutoff):
        raise ResearchInputError("BLIND_HOLDING18_MANAGEMENT_MINUTE_COVERAGE")
    values = (span[0].open, max(bar.high for bar in span), min(bar.low for bar in span),
              span[-1].close, sum(bar.volume for bar in span))
    if (values != tuple(Decimal(context[-1][key]) for key in ("open", "high", "low", "close", "volume"))
            or context[-1]["trading_day"] != day.isoformat()):
        raise ResearchInputError("BLIND_HOLDING18_MANAGEMENT_AGGREGATION")
    return context, provenance


def _first_point(case, model, identity, entry_forecast, source_factory):
    study = holding.Study(case, model, identity)
    opening = {"anchor": None, "minutes": []}
    first = {"minutes": []}
    result = {"identity": identity, "model_commit": holding.MODEL, "sealed_entry_forecast": entry_forecast,
              "scenario": "GIVEN_OWNER_ACTUAL_VOLUME_LONG", "opening": opening, "first_management": first,
              "execution_version": holding.EXECUTION_VERSION, "quantity_requested": holding.OPEN_LOTS,
              "clock_basis": "HISTORICAL_COMPLETED_ENDPOINT_PROXY",
              "risk_probe_points": str(holding.RISK_PROBE), "automatic_price_stop": False}
    try:
        with source_factory() as source:
            anchor = _minute(source, study.signal, study.signal_day)
            if anchor.facts_known_at > study.signal:
                raise ResearchInputError("BLIND_HOLDING18_OPENING_TERMS_LATE")
            study.open_requests(anchor)
            opening["anchor"] = holding.minute_record(anchor)
            if study.owner_state.pending_entry:
                end, day = _endpoint(source, BarFrequency.M1, study.signal_day, study.signal)
                row = _minute(source, end, day, previous=anchor)
                study.apply_minute(row)
                opening["minutes"].append(holding.minute_record(row))
            opening["status"] = holding.opening_status(study)
            opening["projection"] = study.projection()
            if opening["status"] != "OPEN_FILLED":
                first["status"] = "NO_MANAGEMENT_QUESTION"
                return {**result, "status": opening["status"]}

            fill_at = study.owner.last_at
            cutoff, cutoff_day = _endpoint(source, BarFrequency.M15, study.owner.day, fill_at)
            rows = [row]
            at, day = fill_at, study.owner.day
            while at < cutoff:
                end, day = _endpoint(source, BarFrequency.M1, day, at)
                if end > cutoff:
                    raise ResearchInputError("BLIND_HOLDING18_MANAGEMENT_MINUTE_COVERAGE")
                row = _minute(source, end, day, previous=row)
                study.apply_minute(row)
                first["minutes"].append(holding.minute_record(row))
                if not study.owner_state.quantity:
                    first.update(status="FLAT", projection=study.projection())
                    return {**result, "status": "FLAT"}
                rows.append(row)
                at = end
            context, evidence = _context(source, case, cutoff, cutoff_day, rows)
            first.update(status="AWAITING_ANSWER", cutoff=cutoff.isoformat(), contexts={"15m": context},
                         provenance={"15m": evidence}, forecast=study.question({"15m": context}, cutoff),
                         projection=study.projection())
            return {**result, "status": "AWAITING_ANSWER"}
    except ResearchInputError as error:
        if "status" not in opening:
            opening.update(status=holding.opening_status(study), projection=study.projection())
        first.update(status="DATA_INSUFFICIENT", reason=str(error), projection=study.projection())
        return {**result, "status": "DATA_INSUFFICIENT"}


def prepare_first_holding(sealed_case: bytes, owner_answer: bytes, source_factory, *,
                          answer_sha256: str, public_receipt: bytes | None = None) -> dict:
    """Check the opening authorization before entering the research market source."""
    from scripts.research import subing_original_owner18 as owner

    if (sealed_case, owner_answer) != owner.verified_opening():
        raise ValueError("BLIND_HOLDING18_UNREGISTERED_OWNER_OPENING")
    receipt = (page04.PUBLIC / "01.json").read_bytes() if public_receipt is None else public_receipt
    case, decision, identity, forecast = _sealed_opening(sealed_case, owner_answer, answer_sha256, receipt)
    holding.verify_core()
    return _first_point(case, decision, identity, forecast, source_factory)
