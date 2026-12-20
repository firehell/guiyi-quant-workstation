"""Independently exercise the post-entry path against opened March material, never against a pending chart."""
from contextlib import nullcontext
from datetime import datetime, timedelta
import json

from scripts.research import subing_original_follow as follow
from scripts.research import subing_original_holding_path as engine
from scripts.research import subing_original_review01_replay as archive
from scripts.research.subing_original_chain_check import read

h = follow.h
PINS = (
    "782b2964e8d5e66134ce2d9c329649dfc49c46746d95ae3b94e9f0658801774d",
    "0fe0bae48acf9aa42632ec48fb364c822c943111d935dcb58953762dbc780c46",
    "3e250e1e4ea3d0963cafec8009ddd6d341d2e12d0ee1a9224b7ca96868533325",
    "067542fb2e98a27a874a932b073fb2a22f80bc470adaadb9eeb25bf08d34933a",
    "962e00adb173b249929962df05e3b68c3c1c5b06325492a24035971134d437f3",
    "c45a1da6bd831f63b337bb93f622a841cb9c56168b38a7c143d628cca3143fe0",
    "8972e3c60c489b11aa9251abcc6394c7abaa0f488ae8f45335b1b701c1085754",
)
DT = datetime.fromisoformat


class _Opened:
    def __init__(self, case, anchor, tape, pairs, night):
        self.rows = {r.execution.bar.bar_end: r for r in (anchor, *tape)}
        self.consumed = []
        self.contexts = {}
        day = list(case["context"])
        for _, current in pairs["15m"]:
            day = day[1:] + [current]
            self.contexts["15m", DT(current["bar_end"])] = day
        for public in night:
            rows = public["context"]
            self.contexts["30m", DT(rows[-1]["bar_end"])] = rows

    def next_endpoint(self, frequency, day, after):
        if frequency.value == "1m":
            end = min(t for t in self.rows if t > after)
            return end, self.rows[end].execution.bar.trading_day
        ends = [stamp for f, stamp in self.contexts if f == frequency.value and stamp > after]
        if not ends:
            # Only a clock bound. The recorded full exit fills at 22:31. No later prices are available.
            if frequency.value != "30m" or after != DT("2026-03-02T22:30:00+08:00"):
                raise ValueError("FOLLOW_CHECK_UNEXPECTED_MANAGEMENT")
            return after + timedelta(minutes=30), day
        return min(ends), self.rows[min(ends)].execution.bar.trading_day

    def minute(self, end, day):
        self.consumed.append(end)
        return self.rows[end]

    def context(self, frequency, day, cutoff):
        if cutoff != self.consumed[-1]:
            raise ValueError("FOLLOW_CHECK_EARLY_ACCESS")
        rows = self.contexts[frequency.value, cutoff]
        return rows, dict(rank1=h.CONTRACT, prefix_sha256=h.digest(h.encoded(rows)))


def _answers(folder, packets):
    paths = ["answer-0001.json", "answer-0002.json"]
    paths.extend("chart-review-through-1500/" + x for x in (
        "owner-annotation.json", "owner-handover.json", "next-30m/owner-answer.json",
        "next-30m-0002/owner-answer.json", "next-30m-0003/owner-answer.json"))
    a, b, group, switch, *night = [json.loads(read(folder / path, pin)) for path, pin in zip(paths, PINS, strict=True)]
    for i, row in enumerate((a, b)):
        if row["step_sha256"] != packets[f"15m_step_{i+1}_sha256"]:
            raise ValueError("FOLLOW_CHECK_OLD_ANSWER")
        old, _ = h.read_json(folder / f"step-{i+1:04d}.json")
        yield old["cutoff"], row["action"], None, [PINS[i]], "PREVIOUSLY_ANSWERED"
    for row in group["actions"]:
        handover = row["bar_end"] == switch["effective_at"]
        yield (row["bar_end"], row["action"], switch["to_frequency"] if handover else None,
               list(PINS[2:4]) if handover else [PINS[2]], "CONTINUOUS_REVIEW")
    for index, answer in enumerate(night, 1):
        if answer["public_sha256"] != packets[f"30m_question_{index}_sha256"]:
            raise ValueError("FOLLOW_CHECK_OLD_30M_ANSWER")
        yield answer["cutoff"], answer["action"], None, [PINS[index + 3]], "AFTER_OWNER_HANDOVER"


def replay():
    case, model, anchor, tape, pairs, hashes = archive._read_tape(h.OUTPUT)
    folder = h.case_directory(h.OUTPUT, case["case"])
    night = archive.old_replay.read_holding(h.OUTPUT, h.read_opening(h.OUTPUT, case["case"])[2])[4]
    source = _Opened(case, anchor, tape, pairs, night)
    first = follow.bridge._first_point(case, model, hashes, {"status": model["status"]}, lambda: nullcontext(source))
    step = first["first_management"]
    history, checks = [], []
    for stamp, action, handover, original, kind in _answers(folder, hashes):
        if step["status"] != "AWAITING_ANSWER" or DT(step["cutoff"]) != DT(stamp):
            raise ValueError("FOLLOW_CHECK_OLD_CONTEXT")
        forecast = step["forecast"]
        if forecast["owner_position"]["quantity"] != 4 or forecast["autonomous_model_position"]["quantity"]:
            raise ValueError("FOLLOW_CHECK_WRONG_POSITION")
        normalized = dict(action=action, handover_to=handover, quantity=None, previous_low_confirmed=False)
        # Recomputed historical values only. Never register as an independently sealed reply.
        history.append(engine.PathStep(step, h.digest(h.encoded(step)), normalized,
                                       h.digest(h.encoded([stamp, original, normalized]))))
        checks.append(dict(kind=kind, sources=original, **follow._comparison(step, normalized)))
        step = engine.advance_path(case, model, first, history, source)
        engine.validate_path(case, model, first, history, last_packet=step)
    owner, auto = (step["projection"][case["case"] + "-holding-" + k] for k in ("owner", "independent"))
    if (source.consumed != list(source.rows) or len(checks) != 9 or step["status"] != "FLAT"
            or owner["position"]["quantity"] or owner["position"]["pending"] or auto["fills"]
            or [f["action"] for f in owner["fills"]] != ["OPEN", "CLEAR"]):
        raise ValueError("FOLLOW_CHECK_TERMINAL_STATE")
    return dict(mode="RELEASED_MARCH_REGRESSION_ONLY", independent_score=None, comparisons=checks,
                minutes_after_signal=len(tape), actual_owner_simulation=owner["fills"], model_fills=auto["fills"])


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
