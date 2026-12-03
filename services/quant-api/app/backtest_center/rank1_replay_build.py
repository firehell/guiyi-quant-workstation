"""Build historical rank1 source facts from reviewed RQData and native Plus files.

The workbench consumes the resulting per-product JSON from its configured replay
directory. Build in an isolated directory before making that directory available.
"""

import argparse
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import pickle
import re

from .codec import digest, encode
from .plus_bundle_access import bundle_access
from .plus_inputs import _bundle_file, _stat, _volume, local
from .rank1_replay import REPLAY_INDEX, REPLAY_POLICY


def _read_verified(path: Path, checksum: str) -> dict:
    data = path.read_bytes()
    if sha256(data).hexdigest() != checksum:
        raise ValueError("BACKTEST_RANK1_SOURCE_DIGEST_MISMATCH")
    return json.loads(data)


def _physical_lifetimes(records, product, start, end):
    pattern = re.compile(rf"{re.escape(product.upper())}[0-9]{{2}}(?:0[1-9]|1[0-2])")
    rows = []
    for record in records:
        contract = record["order_book_id"]
        if record.get("type", "Future") != "Future" or not pattern.fullmatch(contract):
            continue
        listed, expired = record["listed_date"], record["de_listed_date"]
        if listed <= end and expired >= start:
            rows.append((contract, listed, expired))
    if len(rows) != len(set(row[0] for row in rows)):
        raise ValueError("BACKTEST_RANK1_CONTRACT_UNIVERSE_INVALID")
    return tuple(sorted(rows))


def _expected_ends(windows):
    result = []
    end = None
    minute = timedelta(minutes=1)
    for first, last in windows:
        starts_at, closes_at = map(datetime.fromisoformat, (first, last))
        if (any(at.utcoffset() is None for at in (starts_at, closes_at))
                or starts_at >= closes_at or (end is not None and starts_at < end)
                or (closes_at - starts_at) % minute):
            raise ValueError("BACKTEST_RANK1_SOURCE_CLOCK_INVALID")
        start = local(starts_at)
        result.extend(int((start + minute * i).strftime("%Y%m%d%H%M%S"))
                      for i in range(1, (closes_at - starts_at) // minute + 1))
        end = closes_at
    return result


def _contract_minutes(bundle, contract, days, clocks):
    import h5py
    import numpy as np

    relative = f"h5/future/{contract}.h5"
    if not (bundle / relative).is_file():
        return {}
    path = _bundle_file(bundle, relative, "PLUS_EXECUTION_MINUTES_MISSING")
    before = _stat(path)
    candidates = {}
    with h5py.File(path, "r") as source:
        index, values = source["index"][:], source["data"]
        if (len(index) > 1 and (not (np.diff(index["date"]) > 0).all()
                               or not (np.diff(index["line_no"].astype("int64")) > 0).all())):
            raise ValueError("BACKTEST_RANK1_SOURCE_MINUTE_INDEX_INVALID")
        for day in days:
            serial = int(day.replace("-", ""))
            i = int(index["date"].searchsorted(serial))
            if i == len(index) or index[i]["date"] != serial:
                continue
            first = int(index[i]["line_no"])
            last = int(index[i + 1]["line_no"]) if i + 1 < len(index) else len(values)
            if not 0 <= first < last <= len(values):
                raise ValueError("BACKTEST_RANK1_SOURCE_MINUTE_INDEX_INVALID")
            rows = values[first:last]
            if not np.array_equal(clocks[day], rows["datetime"]):
                continue
            # Old native files did not store a per-row trading_date. The dated
            # provider index plus every expected civil endpoint identifies it.
            if "trading_date" in rows.dtype.names and not np.isin(rows["trading_date"], (0, serial)).all():
                continue
            volume, interest = rows["volume"], rows[-1]["open_interest"]
            if (not (np.isfinite(volume) & (volume >= 0) & (volume == np.floor(volume))).all()
                    or not np.isfinite(interest) or interest < 0 or interest != int(interest)):
                continue
            candidates[day] = (contract, int(volume.sum()), int(interest), sha256(rows.tobytes()).hexdigest())
    if _stat(path) != before:
        raise ValueError("BACKTEST_RANK1_SOURCE_CHANGED")
    return candidates


def _minute_supplement(path, checksum):
    raw = _read_verified(path, checksum)
    if (raw["source"] != "rqdata.get_price:1m:none"
            or raw["sha256"] != digest({key: value for key, value in raw.items() if key != "sha256"})):
        raise ValueError("BACKTEST_RANK1_SOURCE_DIGEST_MISMATCH")
    rows = {(row["contract"], row["source_day"]): row["minutes"] for row in raw["reports"]}
    if len(rows) != len(raw["reports"]):
        raise ValueError("BACKTEST_RANK1_SOURCE_MINUTE_INDEX_INVALID")
    return rows


def _supplemental_candidate(contract, day, raw, expected_ends):
    if not raw or len(raw) != len(expected_ends):
        raise ValueError("BACKTEST_RANK1_SOURCE_CLOCK_INVALID")
    volume = 0
    for row, expected in zip(raw, expected_ends, strict=True):
        stamp = local(datetime.fromisoformat(row["datetime"]))
        if (row["order_book_id"] != contract or datetime.fromisoformat(row["trading_date"]).date().isoformat() != day
                or int(stamp.strftime("%Y%m%d%H%M%S")) != expected or stamp.microsecond):
            raise ValueError("BACKTEST_RANK1_SOURCE_CLOCK_INVALID")
        volume += _volume(row["volume"])
    return contract, volume, _volume(raw[-1]["open_interest"]), digest(raw)


def _settlement_sources(rqdata_path, rqdata_sha, report_specs):
    provider = _read_verified(rqdata_path, rqdata_sha)
    settled = {}
    for product, source_day, path, checksum in report_specs:
        raw = _read_verified(Path(path), checksum)
        day_key = source_day.replace("-", "")
        if raw["report_date"] != day_key or not raw["update_date"].startswith(f"{day_key} "):
            raise ValueError("BACKTEST_RANK1_SOURCE_CLOCK_INVALID")
        available = local(datetime.strptime(raw["update_date"], "%Y%m%d %H:%M:%S"))
        if printed := raw.get("print_date"):
            report_print = local(datetime.strptime(printed, "%Y%m%d %H:%M:%S"))
            if report_print.date() != available.date() or report_print < available:
                raise ValueError("BACKTEST_RANK1_SOURCE_CLOCK_INVALID")
            available = report_print
        evidence, = [row for row in provider["rows"] if row["product"].lower() == product
                     and row["source_day"] == source_day]
        quotes = {f"{product.upper()}{row['DELIVERYMONTH']}": (_volume(row["VOLUME"]), _volume(row["OPENINTEREST"]))
                  for row in raw["o_curinstrument"] if row["PRODUCTID"].strip().lower() == f"{product}_f"
                  and re.fullmatch(r"[0-9]{4}", row["DELIVERYMONTH"])}
        candidates = []
        for row in sorted(evidence["exchange_daily"], key=lambda item: item["order_book_id"]):
            code, volume, interest = row["order_book_id"], _volume(row["volume"]), _volume(row["open_interest"])
            if datetime.fromisoformat(row["date"]).date().isoformat() != source_day or quotes[code] != (volume, interest):
                raise ValueError("BACKTEST_RANK1_SETTLEMENT_SOURCE_MISMATCH")
            candidates.append((code, volume, interest, digest(row)))
        if set(quotes) != {row[0] for row in candidates} or len(quotes) != len(candidates):
            raise ValueError("BACKTEST_RANK1_CONTRACT_UNIVERSE_MISMATCH")
        if (product, source_day) in settled:
            raise ValueError("BACKTEST_RANK1_SETTLEMENT_SOURCE_MISMATCH")
        settled[product, source_day] = (candidates, available, digest([rqdata_sha, checksum]))
    return settled


def _build_product(bundle, product, sessions, lifetime_rows, calendar, minute_supplement, settled):
    edges = {day: _expected_ends(windows) for day, windows in sessions.items() if day in calendar}
    pairs = [(day, previous) for day, previous in calendar.items() if day in edges and previous in edges]
    needed = {previous: [] for _, previous in pairs}
    universe = defaultdict(list)
    for contract, start, end in lifetime_rows:
        days = sorted(day for day in needed if start <= day <= end)
        if not days:
            continue
        candidates = _contract_minutes(bundle, contract, days, edges)
        for day in days:
            universe[day].append(contract)
            if day in candidates:
                needed[day].append(candidates[day])
            elif supplement := minute_supplement.get((contract, day)):
                needed[day].append(_supplemental_candidate(contract, day, supplement, edges[day]))
    records = []
    for day, previous in pairs:
        facts = needed[previous]
        provenance = {}
        if settlement := settled.get((product, previous)):
            facts, available, availability_sha256 = settlement
            provenance = {"source_available_at": available.isoformat(), "availability_sha256": availability_sha256}
        if not facts or [row[0] for row in facts] != universe[previous]:
            if provenance:
                raise ValueError("BACKTEST_RANK1_CONTRACT_UNIVERSE_MISMATCH")
            continue
        normalized = [[datetime.fromisoformat(at).astimezone(UTC).isoformat() for at in window]
                      for window in sessions[previous]]
        records.append({"trading_day": day, "source_day": previous, "source_sessions_sha256": digest(normalized),
                        "source_closed_at": sessions[previous][-1][-1],
                        "first_session_open": sessions[day][0][0], "candidates": facts, **provenance})
    return {"policy": REPLAY_POLICY, "product": product, "universe": lifetime_rows, "days": records}


def main():
    import hdf5plugin  # noqa: F401  # Register codecs used by older Plus files.
    import numpy as np

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("calendar_scope", type=Path)
    parser.add_argument("calendar_sha256")
    parser.add_argument("rqdata_snapshot", type=Path)
    parser.add_argument("rqdata_sha256")
    parser.add_argument("output", type=Path)
    parser.add_argument("--product", action="append")
    parser.add_argument("--minute-supplement", nargs=2, metavar=("PATH", "SHA256"))
    parser.add_argument("--settlement-rqdata", nargs=2, metavar=("PATH", "SHA256"))
    parser.add_argument("--settlement-shfe", action="append", nargs=4, metavar=("PRODUCT", "DAY", "PATH", "SHA256"))
    options = parser.parse_args()
    scope = _read_verified(options.calendar_scope, options.calendar_sha256)
    if scope["sha256"] != digest({key: value for key, value in scope.items() if key != "sha256"}):
        raise ValueError("BACKTEST_RANK1_SOURCE_DIGEST_MISMATCH")
    provider = _read_verified(options.rqdata_snapshot, options.rqdata_sha256)
    minutes = _minute_supplement(Path(options.minute_supplement[0]), options.minute_supplement[1]) if options.minute_supplement else {}
    if bool(options.settlement_rqdata) != bool(options.settlement_shfe):
        parser.error("settlement evidence requires both RQData and SHFE source files")
    settled = (_settlement_sources(Path(options.settlement_rqdata[0]), options.settlement_rqdata[1], options.settlement_shfe)
               if options.settlement_rqdata else {})
    root = options.bundle.resolve(strict=True)
    with bundle_access(root):
        dates_path = _bundle_file(root, "trading_dates.npy", "PLUS_TRADING_CALENDAR_COVERAGE_MISSING")
        universe_path = _bundle_file(root, "instruments.pk", "PLUS_BASE_BUNDLE_INCOMPLETE")
        source_stamps = _stat(dates_path), _stat(universe_path)
        dates = tuple(datetime.strptime(str(raw), "%Y%m%d").date().isoformat()
                      for raw in np.load(dates_path, allow_pickle=False))
        if tuple(sorted(set(dates))) != dates:
            raise ValueError("BACKTEST_RANK1_SOURCE_CALENDAR_INVALID")
        calendar = dict(zip(dates[1:], dates))
        with universe_path.open("rb") as file:
            native_universe = pickle.load(file)  # Trusted local Plus bundle, as loaded by the engine.
        outputs = {}
        for product in options.product or sorted(scope["sessions"]):
            sessions = scope["sessions"][product]
            native = _physical_lifetimes(native_universe, product, min(sessions), max(sessions))
            official = _physical_lifetimes(provider["instruments"], product, min(sessions), max(sessions))
            if not native or native != official:
                raise ValueError(f"BACKTEST_RANK1_CONTRACT_UNIVERSE_MISMATCH: {product}")
            packet = _build_product(root, product, sessions, native, calendar, minutes, settled)
            outputs[product] = encode(packet)
            print(product, len(packet["days"]), flush=True)
        if source_stamps != (_stat(dates_path), _stat(universe_path)):
            raise ValueError("BACKTEST_RANK1_SOURCE_CHANGED")
    options.output.mkdir(parents=True, exist_ok=False)
    products = {}
    for product, rows in outputs.items():
        contents = (rows + "\n").encode()
        (options.output / f"{product}.json").write_bytes(contents)
        products[product] = sha256(contents).hexdigest()
    sources = {"catalog_scope_sha256": options.calendar_sha256, "rqdata_snapshot_sha256": options.rqdata_sha256}
    if options.minute_supplement:
        sources["minute_supplement_sha256"] = options.minute_supplement[1]
    if options.settlement_rqdata:
        sources["settlement_rqdata_sha256"] = options.settlement_rqdata[1]
        sources["settlement_shfe_sha256"] = [[product, day, checksum]
                                             for product, day, _, checksum in options.settlement_shfe]
    index = (encode({"policy": REPLAY_POLICY, "sources": sources, "products": products}) + "\n").encode()
    (options.output / REPLAY_INDEX).write_bytes(index)
    print("rank1 replay index SHA256", sha256(index).hexdigest(), flush=True)


if __name__ == "__main__":
    main()
