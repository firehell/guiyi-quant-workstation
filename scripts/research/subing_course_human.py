"""Post-run comparison with answered charts only. Never imported by the entry policy.

V01–V06 are a subset of the 35 answers. None of the 54 charts is a new blind
test. PASS describes an entry rule, an application a selected signal, neither
describes a fill. A binary comparison cannot distinguish observe from abandon.
"""
import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from app.backtest_center.codec import digest, encode

OUTPUT = Path(__file__).resolve().parents[2] / "output"
COURSE = OUTPUT / "subing-course-20261222"
# Batch 63 retained both original and corrected actual-volume replies (U01).
ANSWER_PIN = "b217c6ab65530ec7aeccc2eedc47b0e0cc46f93310c141da36abeb52cf17e485"
V_PIN = "fb1003d66a93fc197ef8905a2d34b154be30d9753e3bd78a90779c89e3a4b595"
V_CASES = {f"V{i:02}" for i in range(1, 7)}
AT = datetime.fromisoformat


def check(ok, code):
    if not ok:
        raise ValueError("COURSE_HUMAN_" + code)


def _sealed(path, pin):
    check(path.resolve() == path, "PATH")
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == pin, "ANSWER_PIN")
    return json.loads(raw)


def answers():
    data = _sealed(OUTPUT / "subing-adaptive-63/percentile" / (ANSWER_PIN + ".json"), ANSWER_PIN)
    blind = _sealed(OUTPUT / "subing-original-evidence-39/short/report.json", V_PIN)["items"]
    actions = {tuple(a["key"]): a for a in data["actions"]["rows"]}
    check(len(actions) == len(data["actions"]["rows"]) == 35, "ACTION_SCOPE")
    rows = []
    for item in data["cases"]:
        product, contract, frequency, day, at, side = key = tuple(item["key"])
        case, = item["case_ids"]
        view = item["view"]
        check((contract, frequency, at, side) == (view["contract"], view["frequency"],
              view["bar_end"], view["direction"]) and product in ("jm", "sa")
              and day <= "2026-03-31" and item["human"] in ("NEAR", "FAR"), "CHART")
        original = corrected = old_pass = None
        if key in actions:
            answer = actions.pop(key)
            original, corrected = (answer["answers"][era]["actual"] for era in ("original", "revised"))
            old_pass = answer["rank59"]["category"] == "OPEN"
            check(answer["cases"] == [case] and answer["human_geometry"] == item["human"]
                  and answer["facts"]["source"] == view["target_source"]
                  and all(a in ("OPEN_" + side, "OBSERVE", "DO_NOT_OPEN") for a in (original, corrected)),
                  "REPLY")
        if case in V_CASES:
            old = blind[case]
            check((old["product"], old["contract"], old["frequency"], old["trading_day"], old["at"], "SHORT") == key
                  and old["answers"]["actual"]["human"] == original
                  and old["answers"]["near"]["human"] == item["human"], "V_BINDING")
        rows.append(dict(case=case, product=product, contract=contract, frequency=frequency, trading_day=day,
                         at=at, side=side, source=view["target_source"], human_near=item["human"],
                         old_v_decision=blind[case]["answers"]["actual"]["prediction"] if case in V_CASES else None,
                         original=original, corrected=corrected, historical_rank59=old_pass))
    names = {r["case"] for r in rows}
    check(not actions and len(names) == len(rows) == len({_key(r) for r in rows}) == 54 and V_CASES <= names
          and [r["case"] for r in rows if r["original"] != r["corrected"]] == ["U01"], "ANSWER_SCOPE")
    return rows


def _key(row):
    at = AT(row["at"])
    check(at.utcoffset() is not None, "CLOCK")
    return row["contract"], row["frequency"], at, row["side"]


def _index(run, window, product):
    snap, result = run["snapshot"], run["result"]
    check((snap["window"], snap["product"], snap["variant"], snap["ticks"]) == (window, product, "course", 1)
          and digest(snap) == run["run_id"] and digest(result) == run["result_sha256"], "RUN")
    report = result["report"]
    check(snap["study"] == "subing_course_v1" and digest(report["filters"]) == snap["filters"], "FILTERS")
    applications = [{k: v for k, v in a.items() if k != "status"} for a in report["applications"]]
    check(snap["selected"] == digest(applications), "APPLICATION_PIN")
    crossed, selected = {}, {}
    for row in report["filters"]:
        check(row["kind"] in ("CROSS", "BREAK"), "KIND")
        if row["kind"] == "CROSS":
            key = _key(row)
            check(key not in crossed and AT(row["cross_at"]) == key[2]
                  and row["near"] in ("NEAR", "FAR", "UNPROVEN"), "CROSS")
            crossed[key] = row
    for row in report["applications"]:
        key = _key(row)
        check(key not in selected, "DUPLICATE_APPLICATION")
        if row["kind"] == "CROSS":
            check(key in crossed and crossed[key]["source"] == row["source"]
                  and crossed[key]["reason"] == "PASS", "SELECTED_CROSS")
        else:
            check(row["kind"] == "BREAK" and key not in crossed and AT(row["cross_at"]) < key[2], "BREAK")
        selected[key] = row["status"]
    return crossed, selected


def _match(label, crossed, selected):
    key = _key(label)
    row = crossed.get(key)
    # A delayed breakout, another period or another instrument is not the chart's cross.
    if row is None:
        return dict(label, near=None, reason="CROSS_NOT_FOUND", passed=None, selected=None, status=None)
    check(row["trading_day"] == label["trading_day"] and row["source"] == label["source"], "MARKET")
    passed = row["reason"] == "PASS"
    check(passed or key not in selected, "APPLICATION")
    same_time = [k for k in selected if k[0] == key[0] and k[2] == key[2] and k != key]
    check(len(same_time) <= 1, "SAME_CLOCK")
    other = same_time[0] if same_time else None
    return dict(label, near=row["near"], reason=row["reason"], passed=passed, selected=key in selected,
                prior=row.get("prior", []), other_frequency=other[1] if other else None,
                other_side=other[3] if other else None, status=selected.get(key))


def _binary(rows, reply, field):
    answered = [r for r in rows if r[reply] is not None]
    comparable = [r for r in answered if r[field] is not None]
    opened = [r for r in comparable if r[reply].startswith("OPEN_")]
    hits = sum(r[field] for r in opened)
    extras = sum(r[field] for r in comparable if not r[reply].startswith("OPEN_"))
    return dict(answers=len(answered), missing=len(answered)-len(comparable), human_opens=len(opened),
                both_open=hits, missed=len(opened)-hits, extra=extras,
                both_skip=len(comparable)-len(opened)-extras, agree=hits+len(comparable)-len(opened)-extras)


def _scores(rows):
    return dict(charts=len(rows), missing=sum(r["near"] is None for r in rows),
                unproven=sum(r["near"] == "UNPROVEN" for r in rows),
                near_correct=sum(r["near"] == r["human_near"] for r in rows),
                near_wrong=sum(r["near"] in ("NEAR", "FAR") and r["near"] != r["human_near"] for r in rows),
                missed_reasons=dict(Counter(r["reason"] for r in rows
                                            if r["original"] == "OPEN_" + r["side"] and r["passed"] is False)),
                **{era: {stage: _binary(rows, era, stage) for stage in ("historical_rank59", "passed", "selected")}
                   for era in ("original", "corrected")})


def compare(development, soda=None):
    """Use JM development once and SA common-window once. Missing charts remain in scope."""
    inputs = {"jm": _index(development, "development", "jm"),
              "sa": _index(soda, "universe", "sa") if soda is not None else ({}, {})}
    rows = [_match(label, *inputs[label["product"]]) for label in answers()]
    groups = {"all": rows, "V01–V06": [r for r in rows if r["case"] in V_CASES]}
    for product, frequency in sorted({(r["product"], r["frequency"]) for r in rows}):
        groups[product + "_" + frequency] = [r for r in rows if (r["product"], r["frequency"]) == (product, frequency)]
    return dict(scope="HISTORICAL_ANSWERED_CHARTS_BINARY_ONLY", independent_score=None,
                answer_pin=ANSWER_PIN, v_pin=V_PIN, runs=[x["run_id"] for x in (development, soda) if x is not None],
                summary={name: _scores(group) for name, group in groups.items()}, rows=rows)


def _read(window, product, uid):
    check((window, product) in {("development", "jm"), ("universe", "sa")}
          and re.fullmatch(r"[a-f0-9]{64}", uid), "RUN_ID")
    path = COURSE / window / product / (uid + ".json")
    check(path.resolve() == path, "PATH")
    run = json.loads(path.read_bytes())
    check(run["run_id"] == uid, "IDENTITY")
    return run


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jm", help="development JM course 1-tick Run ID")
    parser.add_argument("sa", help="universe SA course 1-tick Run ID")
    args = parser.parse_args()
    print(encode(compare(_read("development", "jm", args.jm), _read("universe", "sa", args.sa))))
