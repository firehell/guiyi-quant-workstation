"""One closed-bar question per reviewed answer. No live strategy or account access."""
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from html import escape
import json
from pathlib import Path
import re

from scripts.research import subing_original_continue18 as start
from scripts.research import subing_original_short_review as charts

h = start.h
bridge = start.bridge
ROOT = start.w.ROOT
OUTPUT = start.OUT / "management"
TRANSCRIPTS = ROOT / "output/subing-original-owner-review"


@dataclass(frozen=True)
class Answer:
    # Reviewed against the actual message. No ingestion from form drafts, filenames or model output.
    seal: str
    rendered: str
    transcript: str
    recorded_at: datetime
    action: str
    quantity: int | None = None
    handover_to: str | None = None
    previous_low_confirmed: bool = False
    seen: bool = False


ANSWERS: dict[str, tuple[Answer, ...]] = {
    '73a73203712beac155f0be966a84c187f8e4699bf1ddab894360fb5e25cdf7c0': (
        Answer('f81096aebf36856b88380a9dad861ad58701a3c87ac6c46a249d9fe350d9ec3d',
               'f5c518c7cc9289c834b534c3a1e6960e977a770024d856b173e3c84e377eeb6f',
               '0921ad9728ef77a22dc91099bddead5ade9be165bd4f72613cdf7dd6857fd62f',
               datetime.fromisoformat('2026-12-13T02:21:55.501698+00:00'), 'HOLD'),
        # 09:45 original 82328abe239f, followed by the separate first-break clarification.
        Answer('e8c20b8ec4bf46d3c2225b55bf0e9c270004aa71a1e15fddad65f49c4cac412c',
               '5b9aeca191e3cc16707d1f42ac2f373a8ee44f5abe1ca204aec48cce73f612c3',
               '8db64c170abe297c9910c9e05ece14b28be78a38ff9fce205e627e585447033a',
               datetime.fromisoformat('2026-12-13T02:26:56.466753+00:00'), 'REDUCE', 1, previous_low_confirmed=True),
        Answer('ef824b6badde15681b3d4baec64399f04d9fa967b911be51846d2b84d4aeb7fb',
               'd34bcd097eb61d5100d67e9eca30e8c5a7860504d88c2f61bb57264746b9ff3c',
               '8d396bf810dd10d88e5b5734d662da860b9ddce8a6271c8c66604e7d6c675754',
               datetime.fromisoformat('2026-12-13T02:28:17.967306+00:00'), 'HOLD'),
        # 10:15 original a75b2d3ac49d. Subsequent explanation does not change the first action.
        Answer('ff9a1937f6f14cd8a5edbf4aa913264b46335f814a82fd6f9e2e036341ccc57a',
               '69c4cd6c9abeb9bf2f4a782a01b2daf59f39f69eb5f16276eef4f27cdd992809',
               '71e7fd2da997ceaabba43c1cf9c2ced802b03e1711de5996ad8a3af98f3aea31',
               datetime.fromisoformat('2026-12-13T02:30:21.559620+00:00'), 'REDUCE', 1, previous_low_confirmed=True),
        Answer('37185aa4a5bd8ec852d2d69dd131153d1cbf3dee1ec1ff6a7d9b885f894265e3',
               'c35dd0a08ea33472a4d67356713dfa681b017f5187fb1a748f50dd728184230e',
               '54e08073f8db6a1ff1fc04be5cc11ca32e9e0fe15fa6eb223f75ab4d364f30a6',
               datetime.fromisoformat('2026-12-13T05:47:59.207271+00:00'), 'CLEAR'),
    ),
}


def _time(stamp):
    value = datetime.fromisoformat(stamp) if isinstance(stamp, str) else stamp
    if not isinstance(value, datetime) or value.utcoffset() is None or value > datetime.now(UTC):
        raise ValueError("FOLLOW_INVALID_RECEIPT_TIME")
    return value


def _version():
    from scripts.research import subing_original_holding_path as path
    from scripts.research import subing_original_pending_open as pending
    from guiyi_quant import subing_original_jm_research_v3 as policy

    h.verify_core()
    return dict(original=h.MODEL, first_question=path.FIRST_POLICY, subsequent_questions=path.POLICY,
                sources={module.__name__: h.digest(Path(module.__file__).read_bytes())
                         for module in (h, bridge, path, pending, policy)})


def _sealed(file, expected, earliest, packet=None, *, write):
    if not file.exists():
        if not write or packet is None:
            raise ValueError("FOLLOW_UNSEALED")
        raw = h.encoded(dict(**expected, locked_at=datetime.now(UTC).isoformat(), packet=packet))
        start._once(file, raw)
    raw = file.read_bytes()
    record = json.loads(raw, object_pairs_hook=bridge._unique_keys)
    saved, locked = record.pop("packet"), _time(record.pop("locked_at"))
    if (record != expected or locked <= earliest or packet is not None and saved != packet):
        raise ValueError("FOLLOW_QUESTION_DRIFT")
    return saved, h.digest(raw), locked


def _owner_low_count(forecast):
    # No established counter in the new basis cannot be inferred from the path's numeric default.
    if forecast["owner_position"]["confirmed_previous_low_count"] is None:
        return None
    return forecast["owner_confirmed_previous_low_count"]


def _chart(number, seal, packet, *, first_full=False):
    """Pass only the owner's active chart and observable account state to the public view."""
    state = packet["forecast"]["owner_position"]
    basis = state["basis"]
    if basis not in ("15m", "30m", "60m") or packet["status"] != "AWAITING_ANSWER":
        raise ValueError("FOLLOW_NO_ACTIVE_CHART")
    rows = packet["contexts"][basis]
    if (len(rows) < 2 or _time(rows[-1]["bar_end"]) != _time(packet["cutoff"])
            or any(_time(a["bar_end"]) >= _time(b["bar_end"]) for a, b in zip(rows, rows[1:]))):
        raise ValueError("FOLLOW_CHART_CUTOFF")
    chart = charts.svg_chart([dict(row, histogram=row["macd"]) for row in rows])
    pending = state["pending"]
    note = "无待成交退出"
    if pending:
        action = "全平" if pending["action"] == "CLEAR" else "减仓"
        note = f"{action}待成交 {int(pending['remaining'])} 手"
    low = _owner_low_count(packet["forecast"])
    if first_full:
        low = packet["forecast"]["owner_confirmed_previous_low_count"]
        note += "　交接后首根完整 30m"
    count = "待核" if low is None else str(int(low))
    return f"""<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>焦煤持仓 · 第 {number} 根</title>
<style>body{{font:16px/1.65 system-ui;color:#18314b;background:#f2f6f8;margin:0 auto;max-width:1040px;padding:20px}}
main{{background:white;border:1px solid #d8e1e7;padding:14px 22px;border-radius:12px}}
img{{display:block;width:100%}}h1{{font-size:22px;margin:0}}p{{margin:8px 0}}small{{color:#48677b}}</style>
<main><small>苏冰 Original · 历史研究 · 第 {number} 根 · {escape(seal[:12])}</small>
<h1>焦煤 JM2605　{charts.time_text(rows[-1])} 北京时间</h1>
<p>多仓 {int(state['quantity'])} 手　{basis} 管理　{note}　已确认收破前低次数 {count}</p>
<img src="{chart}" alt="管理周期完成线、EMA21、MACD 和成交量">
<p>这根完成后，你会怎样处理？减仓请注明手数，换周期请注明接给哪个周期。</p>
<small>可以直接在对话里回复。如果依据是收破前低，请一并说明。拿不准可保留待核。</small></main></html>""".encode()


def _publish(directory, number, seal, locked, packet, *, write):
    forecast = packet["forecast"]
    # The frozen position flag saturates at one. Preserve the original chart and receipt.
    corrected = _owner_low_count(forecast) != forecast["owner_position"]["confirmed_previous_low_count"]
    target = directory / "public" / (f"{number:04d}-count-v2.html" if corrected else f"{number:04d}.html")
    first_full = number == 7 and (directory / "step-0007-t5.json").is_file() and (
            h.digest((directory / "step-0007-t5.json").read_bytes()) == seal)
    if first_full:
        target = directory / "public" / "0007-t5.html"
    sha = start._once(target, _chart(number, seal, packet, first_full=first_full), replay_only=not write)
    receipt = target.with_suffix(".receipt.json")
    if write and not receipt.exists():
        h.publish(receipt, h.encoded(dict(page=sha, seal=seal, rendered_at=datetime.now(UTC).isoformat())))
    proof, digest = h.read_json(receipt)
    if (proof["page"] != sha or proof["seal"] != seal or _time(proof["rendered_at"]) <= locked):
        raise ValueError("FOLLOW_PUBLIC_RECEIPT")
    return target, digest, _time(proof["rendered_at"])


def _review(receipt, seal, rendered, shown, packet):
    if (not re.fullmatch("[0-9a-f]{64}", receipt.transcript) or receipt.seal != seal or receipt.rendered != rendered
            or _time(receipt.recorded_at) <= shown or type(receipt.seen) is not bool
            or type(receipt.previous_low_confirmed) is not bool):
        raise ValueError("FOLLOW_ANSWER_IDENTITY")
    source = (TRANSCRIPTS / (receipt.transcript + ".txt")).read_bytes()
    if h.digest(source) != receipt.transcript or not source.decode().strip():
        raise ValueError("FOLLOW_ANSWER_TRANSCRIPT")
    before = packet["forecast"]["owner_position"]
    if receipt.previous_low_confirmed:
        previous, current = packet["contexts"][before["basis"]][-2:]
        if Decimal(current["close"]) >= Decimal(previous["low"]):
            raise ValueError("FOLLOW_PREVIOUS_LOW_UNPROVEN")
    if (receipt.action not in ("HOLD", "REDUCE", "CLEAR", "UNSURE")
            or receipt.action == "REDUCE" and not (type(receipt.quantity) is int and 0 < receipt.quantity < before["quantity"])
            or receipt.action != "REDUCE" and receipt.quantity is not None
            or receipt.handover_to is not None and (receipt.action != "HOLD" or
                (before["basis"], receipt.handover_to) not in (("15m", "30m"), ("30m", "60m")))):
        raise ValueError("FOLLOW_ACTION")
    value = asdict(receipt)
    value.update(recorded_at=receipt.recorded_at.isoformat(), step_sha256=seal)
    return value


def _compare(prediction, response):
    if prediction is None:
        return "NO_MODEL_DECISION"
    status = prediction["status"]
    if status == "EXIT_INTENT":
        obligation = prediction["exit"]
        choice = (obligation["action"], obligation["quantity"] if obligation["action"] == "REDUCE" else None, None)
    elif status == "HANDOVER":
        choice = ("HOLD", None, prediction["handover"]["period"]["active_frequency"])
    elif status == "HOLD":
        choice = ("HOLD", None, None)
    elif status == "EXIT_PENDING":
        return "UNFILLED"
    else:
        return "ABSTAIN"
    actual = (response["action"], response["quantity"], response["handover_to"])
    return "MATCH" if choice == actual else "DIFFERENCE"


def _comparison(packet, response, *, diverged=False):
    forecast = packet["forecast"]
    frozen = forecast["owner_position"]
    own = dict(frozen, confirmed_previous_low_count=_owner_low_count(forecast))
    auto = forecast["autonomous_model_position"]
    # Compare the two frozen flags on the same scale. Only the owner has a separate exact tally.
    same = all(frozen[k] == auto[k] for k in ("basis", "quantity", "confirmed_previous_low_count"))
    model = forecast["autonomous_model_decision"]
    # Always show disagreements and interrupted trajectories, even after their positions diverged.
    status = ("NO_MODEL_POSITION" if not auto["quantity"] else
              "DIVERGED_HISTORY" if diverged else
              "DIFFERENT_POSITION" if not same or own["pending"] or auto["pending"] else _compare(model, response))
    return dict(cutoff=packet["cutoff"], owner=own, action=response["action"], quantity=response["quantity"],
                handover_to=response["handover_to"], autonomous_position=auto, independent=status,
                conditional=_compare(forecast["given_owner_position"], response))


def _check_opening(saved, old_identity, forecast):
    if (saved["identity"] != old_identity or saved["model_commit"] != h.MODEL
            or saved["risk_probe_points"] != str(h.RISK_PROBE) or saved["scenario"] != "GIVEN_OWNER_ACTUAL_VOLUME_LONG"
            or saved["clock_basis"] != "HISTORICAL_COMPLETED_ENDPOINT_PROXY"
            or saved["sealed_entry_forecast"] != forecast or saved["execution_version"] != h.EXECUTION_VERSION
            or saved["automatic_price_stop"] is not False or saved["quantity_requested"] != h.OPEN_LOTS):
        raise ValueError("FOLLOW_FIRST_DRIFT")


def _first(directory, opening, source_factory, policy, *, write):
    from scripts.research import subing_original_pending_open as pending

    case, model, identity, forecast = opening
    earliest = _time(identity["entry_recorded_at"])
    # Preserve first-packet conventions for an existing pre-migration continuation.
    old_identity = {k: v for k, v in identity.items() if k not in ("entry_recorded_at", "question_number")}
    first = directory / "opening.json"
    packet = None
    if write and not first.exists():
        previous = start.OUT / identity["owner_source_sha256"] / "holding"
        if identity["question_number"] == 1 and (previous / "first.json").is_file():
            start._holding(previous, replay_only=True)
            if (previous / "step-0001.png").exists():
                raise ValueError("FOLLOW_PREVIOUSLY_PRESENTED_REVIEW_REQUIRED")
            packet, _ = h.read_json(previous / "first.json")
        else:
            packet = bridge._first_point(case, model, old_identity, forecast, source_factory)
    params = dict(identity=identity, policy=policy)
    saved, digest, locked = _sealed(first, params, earliest, packet, write=write)
    _check_opening(saved, old_identity, forecast)
    # A connection failure before the first market observation contains no
    # decision. Retain that attempt and bind a new capture to its exact hash.
    if (saved["status"] == "DATA_INSUFFICIENT"
            and saved["first_management"].get("reason") == "FULL_BLIND_HOLDING_CATALOG_UNREACHABLE"
            and saved["opening"]["status"] == "OPEN_NOT_PROVEN"
            and saved["opening"]["anchor"] is None and not saved["opening"]["minutes"]
            and not saved["first_management"]["minutes"]):
        retry = directory / "opening-reconnected.json"
        if retry.exists() or (write and packet is None):
            fresh = None
            if write and not retry.exists():
                fresh = bridge._first_point(case, model, old_identity, forecast, source_factory)
                if fresh["first_management"].get("reason") == "FULL_BLIND_HOLDING_CATALOG_UNREACHABLE":
                    raise ValueError("FOLLOW_CATALOG_STILL_UNREACHABLE")
            saved, digest, locked = _sealed(retry, dict(params, prior=digest), locked, fresh, write=write)
            _check_opening(saved, old_identity, forecast)
    if saved["status"] == "OPEN_STILL_PENDING":
        resolved = directory / "resolved.json"
        amended = None
        if write and not resolved.exists():
            with source_factory() as source:
                amended = pending.resolve(case, model, saved, source)
        initial = saved
        saved, digest, locked = _sealed(resolved, dict(params, prior=digest), locked, amended, write=write)
        _check_opening(saved, old_identity, forecast)
        length = len(initial["opening"]["minutes"])
        if (saved["opening"]["anchor"] != initial["opening"]["anchor"]
                or saved["opening"]["minutes"][:length] != initial["opening"]["minutes"]):
            raise ValueError("FOLLOW_PENDING_ORDER_REPLACED")
    return saved, digest, locked


def _unfilled_until(case, model, packet):
    """Only a proven terminal order with no exposure in either ledger can release the window."""
    from scripts.research import subing_original_holding_path as path

    study = h.Study(case, model, packet["identity"])
    opened = packet["opening"]
    anchor = h.recorded_minute(opened["anchor"])
    previous = anchor.execution.bar
    if (anchor.received_at != study.signal or previous.bar_end != study.signal or not anchor.active_rank1
            or anchor.facts_known_at > study.signal or previous.trading_day != study.signal_day
            or (previous.product, previous.physical_contract, previous.frequency) != (h.PRODUCT, h.CONTRACT, "1m")
            or packet["first_management"] != {"minutes": [], "status": "NO_MANAGEMENT_QUESTION"}):
        raise ValueError("FOLLOW_NO_FILL_ANCHOR")
    study.open_requests(anchor)
    for record in opened["minutes"]:
        if h.opening_status(study) != "OPEN_STILL_PENDING":
            raise ValueError("FOLLOW_AFTER_ORDER_TERMINATION")
        row = h.recorded_minute(record)
        bar = row.execution.bar
        path._same_minute(row, bar.bar_end, bar.trading_day, previous)
        study.apply_minute(row)
        previous = bar
    if (h.opening_status(study) != "OPEN_TERMINATED_NO_FILL" or opened["status"] != h.opening_status(study)
            or study.projection() != opened["projection"]
            or any(p["fills"] or p["pending_open"] or p["position"]["quantity"] or p["position"]["pending"]
                   for p in study.projection().values())):
        raise ValueError("FOLLOW_UNPROVEN_ZERO_EXPOSURE")
    return previous.bar_end.isoformat()


def _walk(directory, opening, receipts, source_factory, *, write=False, publish_seal=None, reviewed_prefix=None,
          snapshot_seal=None):
    """Return only the current question identity and answers already locked by the owner."""
    from scripts.research import subing_original_holding_path as path

    case, model, identity, _ = opening
    if reviewed_prefix is not None and (write or publish_seal is not None
                                        or type(reviewed_prefix) is not int or not 1 <= reviewed_prefix <= len(receipts)):
        raise ValueError("FOLLOW_INVALID_REVIEW_PREFIX")
    if receipts and (not (directory / "opening.json").is_file()
                     or not (directory / f"step-{len(receipts):04d}.json").is_file()):
        raise ValueError("FOLLOW_SEAL_REQUIRED_BEFORE_ANSWER")
    if snapshot_seal is not None and (write or publish_seal is not None or reviewed_prefix is not None):
        raise ValueError("FOLLOW_SNAPSHOT_READ_ONLY")
    if snapshot_seal is None and (directory / f"answer-{len(receipts)+1:04d}.json").exists():
        raise ValueError("FOLLOW_MISSING_REGISTERED_ANSWER")
    policy = _version()
    first, parent, earliest = _first(directory, opening, source_factory, policy, write=write)
    history, decisions = [], []
    result = dict(case_sha256=identity["case_sha256"], reviewed=decisions, independent={}, conditional={},
                  resolved_entry=first["opening"]["status"], complete_chain=False, independent_chain=False)
    if first["status"] != "AWAITING_ANSWER":
        if receipts or publish_seal:
            raise ValueError("FOLLOW_NO_MANAGEMENT_QUESTION")
        stop = first["first_management"]
        if first["status"] == "OPEN_TERMINATED_NO_FILL":
            result.update(unfilled_until=_unfilled_until(case, model, first), locked_at=earliest.isoformat())
        return dict(result, status=first["status"], sha256=parent, interruption=stop.get("reason"),
                    final=stop.get("projection", first["opening"]["projection"]))
    from scripts.research import subing_original_full_bar34 as t5

    overlap = None
    for number in range(1, len(receipts) + 2):
        record = directory / f"step-{number:04d}.json"
        if number == 7 and t5.applies(history):
            overlap, digest, earliest = _sealed(record, dict(number=number, parent=parent, policy=policy),
                                               earliest, write=False)
            if digest != t5.OVERLAP:
                raise ValueError("FOLLOW_T5_OVERLAP_IDENTITY")
            path.validate_path(case, model, first, tuple(history), last_packet=overlap)
            policy = dict(policy, t5_source=h.digest(Path(t5.__file__).read_bytes()), predecessor_only=digest)
            record = directory / "step-0007-t5.json"
        packet = first["first_management"] if number == 1 else None
        if number > 1 and write and not record.exists():
            with source_factory() as source:
                packet = (path.advance_path(case, model, first, tuple(history), source) if overlap is None else
                          t5.advance(case, model, first, history, overlap, source))
        data, seal, locked = _sealed(record, dict(number=number, parent=parent, policy=policy),
                                     earliest, packet, write=write)
        projection = (path.validate_path(case, model, first, tuple(history), last_packet=data) if overlap is None
                      else t5.validate(case, model, first, history, overlap, data))
        if snapshot_seal is not None and number == len(receipts) + 1 and (
                data["status"] != "AWAITING_ANSWER" or seal != snapshot_seal):
            raise ValueError("FOLLOW_WRONG_SNAPSHOT")
        result.update(sha256=seal, status=data["status"], number=number, locked_at=locked.isoformat())
        if data["status"] != "AWAITING_ANSWER":
            if publish_seal or number <= len(receipts):
                raise ValueError("FOLLOW_TERMINAL_HAS_NO_QUESTION")
            owner, auto = (projection[f"{case['case']}-holding-{role}"] for role in ("owner", "independent"))
            result["complete_chain"] = bool(data["status"] == "FLAT" and owner["fills"]
                                            and not owner["position"]["quantity"] and not owner["position"]["pending"])
            result["independent_chain"] = bool(result["complete_chain"] and auto["fills"]
                                               and not auto["position"]["quantity"] and not auto["position"]["pending"])
            result["includes_reduction_or_handover"] = result["complete_chain"] and (any(
                row["handover_to"] for row in decisions
            ) or any(fill["action"] == "REDUCE" for fill in owner["fills"]))
            result.update(final=projection, interruption=data.get("reason"))
            return result
        if number > len(receipts):
            if publish_seal is not None:
                if seal != publish_seal:
                    raise ValueError("FOLLOW_RENDER_SEAL")
                page, receipt, _ = _publish(directory, number, seal, locked, data, write=True)
                result.update(page=str(page), rendered=receipt)
            return result
        _, rendered, shown = _publish(directory, number, seal, locked, data, write=False)
        response = _review(receipts[number-1], seal, rendered, shown, data)
        parent = start._once(directory / f"answer-{number:04d}.json", h.encoded(response), replay_only=not write)
        if response["seen"] or response["action"] == "UNSURE":
            if number != len(receipts) or publish_seal:
                raise ValueError("FOLLOW_UNRESOLVED_TRAJECTORY")
            return dict(result, status="SEEN" if response["seen"] else "UNSURE")
        comparison = _comparison(data, response, diverged=any(row["independent"] != "MATCH" for row in decisions))
        comparison["autonomous_decision"] = data["forecast"]["autonomous_model_decision"]
        comparison["conditional_decision"] = data["forecast"]["given_owner_position"]
        decisions.append(comparison)
        for lane in ("independent", "conditional"):
            result[lane] = dict(Counter(row[lane] for row in decisions))
        if number == reviewed_prefix:
            return dict(result, status="REVIEWED_PREFIX")
        history.append(path.PathStep(data, seal, response, parent))
        earliest = _time(response["recorded_at"])
    raise AssertionError("FOLLOW_UNREACHABLE")


def first_reviewed_prefix(count):
    """Read only the requested answers from the first trade, even after subsequent reviews."""
    from scripts.research import subing_original_entry_path as entries

    opening = entries.opening_for(entries._first())
    key = opening[2]["entry_owner_sha256"]
    return _walk(OUTPUT / key, opening, ANSWERS.get(key, ()), None, reviewed_prefix=count)


def _resume_entry(state, terminal, recorded_at):
    """An already visible signal cannot become the next independent entry."""
    if terminal["status"] != "FLAT" or not terminal["complete_chain"]:
        raise ValueError("FOLLOW_EXIT_NOT_FILLED")
    previous = state.questions[-1]
    projection = terminal["final"][previous["day"] + "-holding-owner"]
    fill = projection["fills"][-1]
    if (projection["position"]["quantity"] or projection["position"]["pending"] or projection["pending_open"]
            or fill["action"] not in ("REDUCE", "CLEAR") or fill["contract"] != h.CONTRACT):
        raise ValueError("FOLLOW_EXIT_NOT_FILLED")
    return _after_position(state, terminal, recorded_at, fill["fill_at"])


def _after_position(state, terminal, recorded_at, through):
    from dataclasses import replace
    from datetime import date
    from scripts.research import subing_original_entry_path as entries

    previous = state.questions[-1]
    end = _time(through)
    completed = _time(terminal["locked_at"])
    if completed <= recorded_at:
        raise ValueError("FOLLOW_TERMINAL_CLOCK")
    leg = entries._leg(previous["number"] + 1, date.fromisoformat(previous["day"]), terminal["sha256"],
                       completed, dict(terminal=terminal["sha256"], previous=previous["case_sha256"],
                                         skip_signals_through=through, original=start.owner.LONG))
    if leg:
        leg = replace(leg, skip_through=end)
    return entries._State("NEXT_ENTRY" if leg else "WINDOW_EXHAUSTED", state.questions, leg)


def _run(*, capture=False, render=None, continuation_receipts=(), continuation_answers=(), snapshot=None):
    from scripts.research import subing_original_entry_path as entries

    state = entries._first()
    # A later entry after a settled exit belongs to this path, not the
    # stand-alone entry questionnaire which stops at the first human opening.
    remaining = [*entries.RECEIPTS, *continuation_receipts]
    replies = dict(ANSWERS)
    for key, batch in continuation_answers:
        if key in replies or not batch or not any(key == x.digest for x in continuation_receipts):
            raise ValueError("FOLLOW_CONTINUATION_ANSWER_IDENTITY")
        replies[key] = batch
    if snapshot is not None and (capture or render is not None or not continuation_receipts
                                 or snapshot[0] != continuation_receipts[-1].digest
                                 or not entries._digest(snapshot[1])):
        raise ValueError("FOLLOW_INVALID_SNAPSHOT")
    finished = []
    unfilled = []
    while True:
        if state.route == "NEXT_ENTRY" and remaining:
            state = entries._advance(state, remaining.pop(0))
            continue
        if state.route != "PREPARE_FOUR_LOT_REPLAY":
            if replies or remaining:
                raise ValueError("FOLLOW_NO_REGISTERED_OPENING")
            result = dict(status=state.route, sha256=None, reviewed=[], independent={}, conditional={},
                          complete_chain=False, independent_chain=False)
            if render is not None:
                if not state.next_leg:
                    raise ValueError("FOLLOW_NO_REGISTERED_OPENING")
                result.update(page=str(entries._render(state, render)), sha256=render, status="ENTRY")
            elif capture and state.next_leg:
                result.update(entries._capture(state))
            break
        opening = entries.opening_for(state)
        key = opening[2]["entry_owner_sha256"]
        receipts = replies.pop(key, ())
        directory = OUTPUT / key
        if (not capture and render is None and not receipts and not remaining and not replies
                and not directory.exists()):
            result = dict(status=state.route, sha256=None, reviewed=[], independent={}, conditional={},
                          complete_chain=False, independent_chain=False)
            break
        # Close a previous leg before attempting to render its successor. Rendering itself cannot fetch prices.
        def market():
            return h.readonly_source(h.ARCHIVE)
        snap = snapshot[1] if snapshot is not None and snapshot[0] == key else None
        result = _walk(directory, opening, receipts, market, write=capture, snapshot_seal=snap)
        if result["status"] == "OPEN_TERMINATED_NO_FILL":
            unfilled.append(result)
            state = _after_position(state, result, _time(opening[2]["entry_recorded_at"]), result["unfilled_until"])
            continue
        if result["status"] == "FLAT" and result["complete_chain"] and receipts:
            finished.append(result)
            state = _resume_entry(state, result, _time(receipts[-1].recorded_at))
            continue
        if remaining or replies:
            raise ValueError("FOLLOW_ENTRY_BEFORE_SETTLED_EXIT")
        if render is not None:
            result = _walk(directory, opening, receipts, market, publish_seal=render)
        break
    return dict(result, entries=entries._report(state), completed=finished, unfilled=unfilled)


def capture():
    """Verify the original receipt chain before any market lookup. Never render in the same operation."""
    return _run(capture=True)


def render(expected):
    if not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected):
        raise ValueError("FOLLOW_RENDER_SEAL")
    return _run(render=expected)


def report():
    return _run()


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, indent=2))
