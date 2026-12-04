"""Freeze physical Canonical warmup and dated Market publication evidence."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from itertools import islice
import json
from math import ceil
import os
from pathlib import Path
import re

from app.market_data.after_market import public_after_market_status
from app.market_data.after_market_history import _bytes
from app.market_data.domain import (
    BarFrequency,
    ContractTradingDayQuery,
    DatasetKey,
    DatasetKind,
    canonical_bar_source_sha256,
)
from app.market_data.market_archive import RECEIPT_DIRECTORY, archive_receipt, formal_archive_root
from app.market_data.market_data_service import MarketDataError
from app.market_data.storage import StorageError

from .codec import digest
from . import sc_weekly_warmup
from .native_signal_bars import (
    PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY,
    PUBLISHED_FREQUENCIES,
    PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY,
    PUBLISHED_JOINT_WARMUP_POLICY,
    PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY,
    PUBLISHED_WARMUP_POLICY,
    PublishedSignalBar,
    SignalPublicationBlocked,
    execution_minute_digest,
)


_REVIEWED_WEEKLY_READBACKS = {
    ("AL2612", date(2026, 10, 23)): ("weekly-al-attempt001", datetime(2026, 10, 23, 13, tzinfo=UTC), {
        "intent.json": "46591a0da8679b265a85b97f3e329327a7ac991537f71bd0f3c32749cea6341c",
        "result.json": "983f17b9b2d5074acc61c6869abc367ab08aaa804b2940e543ce02cd3d565de5",
        "publications.json": "9330bd978a1074103524750beb300ac13eeb978e05659f66edcbe1874e3da1ce",
        "verified.json": "c3508cd26264f8330d314b8b621af7fee9010957b972345bfa532bfd2849913e",
    }),
    ("FU2701", date(2026, 10, 23)): ("weekly-fu-attempt001", datetime(2026, 10, 23, 13, tzinfo=UTC), {
        "intent.json": "6b6a569202a9ecd4a9616cf1eb10870fc40684455b162a2388f97c55b66600e3",
        "result.json": "fcc763ad445abdc406d0637ab87d0082dbd84224064812652f81a47a9ceb89cd",
        "publications.json": "ad303fb5bc84c83bac69e011dd7f0ba2fc7c500824459e85a93887f2ff7ed339",
        "verified.json": "3b491b3da44b77d60d2cf7d61793f2869f453340f77ab00ddd71b107c8bfddca",
    }),
    ("NI2612", date(2026, 10, 23)): ("weekly-ni-attempt001", datetime(2026, 10, 23, 13, tzinfo=UTC), {
        "intent.json": "0755f5365cd67ef339356474ee44e6145764a3f6ad6eb523236a90e63e753d67",
        "result.json": "b69fc5851c551202495c5f0be5caadfa2baf528dc8c726c1cb010affb2732723",
        "publications.json": "5526e8e9188e6c8975ef7c493e384cf3dae6ede2a633504304a4463cc0f55f5f",
        "verified.json": "a4debbdcba81d1149d5e0cdaa2b496a0a0872d22cc94a937e7199ac6dcafa1ca",
    }),
    ("PG2612", date(2026, 10, 23)): ("weekly-pg-attempt001", datetime(2026, 10, 23, 13, tzinfo=UTC), {
        "intent.json": "23f921efa1ebd605e0e96ef8a34f3a9b7648d9283be40e39fa1346dfe63fb445",
        "result.json": "03ae988e0164e87766dc5b945cc145177bfa0bbadbe67b70f5ccde532bedbbfe",
        "publications.json": "d2e498f4ed855ec0b92241ef8c4134eeeafb6aef4c5fe9f37f758b12a2645ddf",
        "verified.json": "fc5d73dc54a8529c3558aa212b82f8da75b55d0e9ca3001d0e7e741cb225e347",
    }),
    ("SI2612", date(2026, 10, 23)): ("weekly-si-attempt001", datetime(2026, 10, 26, 1, tzinfo=UTC), {
        "intent.json": "28cb39cece6f278e0f42be6943a4fb1329061e9a331bb2be6c5cda8d1d3f8e1b",
        "result.json": "2a8ee6b9c3a70454a54233eaa87b33de01c909998ce1aae452135f50871d07b0",
        "publications.json": "77d0b40b757ee347342f17dafaa49ce75449dfec00adfd49baa7cfebdddaf2be",
        "verified.json": "86aa00afb6e9acb70b3a4d963d68d2d36011f1b086772a191b7d8302400ae913",
    }),
    ("ZN2612", date(2026, 10, 23)): ("weekly-zn-attempt001", datetime(2026, 10, 23, 13, tzinfo=UTC), {
        "intent.json": "07f8a191da6c43ab9c06ceab57997ca6806c2ebf289ffbcd2cc06a5ebaafe83f",
        "result.json": "8f9436b28a2812c73e32cb774e954a419106e0dec71ceb10be5fac85343aee82",
        "publications.json": "3d5570c548eb1b0ec9fc7c9057403c23b5f55a429c084dd3b8ca70db8128f4e9",
        "verified.json": "df6b1466398cee3f07505bde21979269bfd1ec4004f7dd345d2401cc4036782b",
    }),
}
_REVIEWED_WEEKLY_TRADE_RANGE_WEEKS = {("PG2612", date(2026, 10, 23)): frozenset((date(2026, 7, 17),))}
@dataclass(frozen=True, slots=True)
class DailyWarmupArchive:
    directory: str
    since: date
    through: date
    hashes: dict[str, str]
    proof_scope: str = PUBLISHED_WARMUP_POLICY


_REVIEWED_DAILY_WARMUP_ARCHIVES = {
    ("contract", "al", "AL2612", "1d"): DailyWarmupArchive(
        "data-repair-three-20261022", date(2025, 12, 16), date(2026, 10, 22), {
            "daily-al-attempt001/intent.json": "87a763564bb64b95c22e291a50d48c281e0c6ef264e790addc0d3061df9a6153",
            "daily-al-attempt001/result.json": "f6b89d6f9d09acb6a81697c5157f40acf60e48154577877828248e42f1d28e1d",
            "daily-al-attempt001/publication-evidence.json": "931ec34608a85bbe7ad48496d0d75e6591524dcf4fae53bd2744e0a25379385e",
            "daily-al-verification.json": "135ee9cd8e4d1b833f1701e1c8a82ab1112fb1cbabe5f0185edf27c6fd56ec3b",
        },
    ),
    ("contract", "fu", "FU2701", "1d"): DailyWarmupArchive(
        "fu-daily-warmup-20261021", date(2026, 1, 5), date(2026, 10, 21), {
            "attempt001/intent.json": "505bb272370925fdbb612ade7dce83544bac6d3bdcc6a77682bf9de1dca014c2",
            "attempt001/result.json": "9fdf4337bf5adcca89f0eadb29190c6a90928d437f072d21ed6c16cf77eb2c13",
            "attempt001/publication-evidence.json": "3d499085bde4223e7ff916521aec65ad69246ddbe440d4a9868bddd595ac8234",
            "verification.json": "dbb85c8a8633a6dff95211b0226175c6e805614603715ce51d83d5ca66d7e3af",
        },
    ),
    ("contract", "si", "SI2612", "1d"): DailyWarmupArchive(
        "data-repair-three-20261022", date(2025, 12, 15), date(2026, 10, 22), {
            "daily-si-attempt001/intent.json": "b5fa553c7f78c0d22e568cb4720a3ca921b504dd077a6b1ed49c3e4503d782fa",
            "daily-si-attempt001/result.json": "8ebb5d490821c54f505d9e8d2ceb822f7307bec7c8476cc7d7aa428817068bdd",
            "daily-si-attempt001/publication-evidence.json": "9d7ba99f5e907143d61f77dca320e0f902e0e47088ef23ad352c32305f17500d",
            "daily-si-verification.json": "691b447615a8cae5030bd74e33e558f831b6888e1b8c638592bd035283874eee",
        }, PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY,
    ),
}
_REVIEWED_LEGACY_MARKET_READBACKS = {
    date(2026, 10, 30): (
        "fecd0a90fe71ab10983d453e80037fea0b22e95ea1e12610c447a240971bd83f",
        "3007dc0078e78f98847127bdd489aab25c8a9813", datetime(2026, 11, 2, 1, tzinfo=UTC),
    ),
    date(2026, 11, 2): (
        "bbaff20502697c6c863fec47758393ee7ab4f28e2564220030ea1caa9ac2376d",
        "3e8229fe8cf2da1bd9f14d5035a32136199c0025", datetime(2026, 11, 3, 1, tzinfo=UTC),
    ),
    date(2026, 11, 3): (
        "4072a1c8ae354bbe5bf24d42e2bad64cff880a06215e0f513e7a350c1026d40c",
        "237d488ebed2b79705dc2b8bf28fd3d6c5da6915", datetime(2026, 11, 5, 1, tzinfo=UTC),
    ),
    date(2026, 10, 20): (
        "8fc2a9d2c76ba9ec0985ca55c9a53416af163e24ce2a0f1a06283e1cdaf246db",
        "13c86b7351b8977b8bca96e17feb2399f181a159", datetime(2026, 10, 21, 12, tzinfo=UTC),
    ),
    date(2026, 10, 26): (
        "2b0405534aa3b6b891292bf9063ce235dbf9ccbfab1a6738ae975fec67f9518e",
        "44de0c4a8f7208a5da71b9c0b4ce26c0249b14fa", datetime(2026, 10, 26, 11, tzinfo=UTC),
    ),
    date(2026, 10, 27): (
        "c432a35b44e15c6a4961f10ca49093c6a410f04c3da81861b997442679835f09",
        "5587cd1483a43ef591ee686ebd4cc53606d201b0", datetime(2026, 10, 27, 12, tzinfo=UTC),
    ),
    date(2026, 10, 28): (
        "c6cc2b2a3124590501c28bb8fef1deb95f93a1c7d0a66c0a16119b50f3f12988",
        "94b488896c4078c57f057bbfe73fd091c13a905d", datetime(2026, 10, 28, 11, tzinfo=UTC),
    ),
    date(2026, 10, 29): (
        "064e1ec313ec7cc85535119117d9bb17cff18a0f3e3df9e5600143c69080ce8e",
        "8d27fa548ed8750f28f221a7eb2e8001aad1642d", datetime(2026, 10, 29, 11, tzinfo=UTC),
    ),
    date(2026, 11, 4): (
        "660e4dad7fab30a7e9adcdf946a29b2603ac89c283c7bbd24f6c0a8e3e6a9358",
        "f8c062d4c349644779dbedf60f2dec23d1dd2761", datetime(2026, 11, 4, 11, tzinfo=UTC),
    ),
    date(2026, 11, 5): (
        "d52ef086fbb5db2c78eb19f750705c8a917554925811cfc8956485501270d934",
        "9de9c146beb9f447a1847122bf53a1ed591a15fb", datetime(2026, 11, 6, 1, tzinfo=UTC),
    ),
    date(2026, 11, 6): (
        "bc258ee43efb2d1b295873ad296333f433276a7afc157e75462624fd3c66a582",
        "d2e4ddae38d8d6b94fdef07e714b599a2950b5fb", datetime(2026, 11, 6, 11, tzinfo=UTC),
    ),
    date(2026, 11, 9): (
        "38020db0ec1489d02ec6aabb2fd5e1a18f1775bbf25c95a03dd590313e3ff355",
        "befb1e0e07b7f87c5b9603b7f2ace2fc7f1e32f6", datetime(2026, 11, 10, 8, tzinfo=UTC),
    ),
    date(2026, 11, 10): (
        "64a94d8abe3bc31426a3fad79ab1182d5ab474109cdf27e49215af706c9332a8",
        "43ea1e4ce41a1a6101108895698de0297b0a84eb", datetime(2026, 11, 10, 12, tzinfo=UTC),
    ),
    date(2026, 11, 11): (
        "561c3e05c3e219e488e2b99af1d5b0f33caede9fe35bb6a00ee9afbfcae1f8a8",
        "4a7e5dfe57dcbce0c61fc17a5947d687b2922072", datetime(2026, 11, 11, 12, tzinfo=UTC),
    ),
    date(2026, 11, 12): (
        "15005acb9296a21b4918e8c500c0f815efbdeec928b35769930f5cf531c4eec7",
        "9bf0954a3901c72d9d02af311891899ea8eeda10", datetime(2026, 11, 12, 11, tzinfo=UTC),
    ),
    date(2026, 11, 13): (
        "9a4a969dc355edd9958f267250a22ef3b0042cbb5fd32dfeaddb2dfca5a5f9dd",
        "859e6c88b0fac2a433a4a547a941fc0960583d38", datetime(2026, 11, 14, 4, tzinfo=UTC),
    ),
    date(2026, 11, 16): (
        "31af4694c459196f4a5bd1f921cdfc3af8780d4b386aebd9ca0b79fd0d3a7494",
        "fcf1b9e9f986048ce964f06d5b4f82200860ca1a", datetime(2026, 11, 16, 11, tzinfo=UTC),
    ),
    date(2026, 11, 17): (
        "792563959fa9556e2d4154f56f0f2f18b803da180ef661183355fd6dbbf71453",
        "fa5bd643715b3eacb418025d1eddf5eff91854f0", datetime(2026, 11, 17, 19, tzinfo=UTC),
    ),
    date(2026, 11, 18): (
        "4ed792e61c48f49dfa27cd254de05f9bbd9974667a31e7a890e1d7eb7b102710",
        "e1e3311d29e30a7b09a8c7b10052bd5b07d73bad", datetime(2026, 11, 19, 1, tzinfo=UTC),
    ),
    date(2026, 11, 19): (
        "db143549325ffbbefaad91d4163d2b1acc9a585a0b7735a8746268a222f8470f",
        "2be7a62af8cd38be67d9d1b671e132673e44f91e", datetime(2026, 11, 20, 0, tzinfo=UTC),
    ),
}


@dataclass(frozen=True, slots=True)
class WeeklyMaintenanceReadback:
    identity: str
    unavailable_weeks: frozenset[date] = frozenset()
    trade_range_weeks: frozenset[date] = frozenset()


@dataclass(frozen=True, slots=True)
class DailyWarmupMaintenanceReadback:
    identity: str
    proof_scope: str = PUBLISHED_WARMUP_POLICY


@dataclass(frozen=True, slots=True)
class LegacyMarketReadback:
    identity: str


def expected_signal_periods(market, product: str, frequency: str, since: date, through: date):
    if frequency == "1d":
        calendar = _exact_calendar(market.calendar_day_facts(symbol=product, since=since, through=through),
                                   since, through)
        return {day: (day,) for day, trading in calendar if trading}
    monday = since - timedelta(days=since.weekday())
    periods = {}
    while monday <= through:
        calendar = _exact_calendar(market.calendar_week_facts(symbol=product, week_monday=monday),
                                   monday, monday + timedelta(days=6))
        dates = tuple(day for day, trading in calendar if trading)
        if dates and since <= dates[0] and dates[-1] <= through:
            periods[dates[-1]] = dates
        monday += timedelta(days=7)
    return periods


def _exact_calendar(calendar, since, through):
    rows = tuple(calendar)
    expected = tuple(since + timedelta(days=offset) for offset in range((through - since).days + 1))
    if tuple(day for day, _ in rows) != expected:
        present = dict(rows)
        raise SignalPublicationBlocked("TRADING_CALENDAR_MISSING", next((day for day in expected if day not in present), since))
    return rows


def _observed_archive(path: Path):
    before = path.lstat()
    raw = _bytes(path)
    after = path.lstat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns,
    ) or after.st_nlink != 1:
        raise ValueError("PLUS_SIGNAL_PUBLICATION_ARCHIVE_CHANGED")
    # Bound observed availability by the immutable snapshot's latest change.
    latest = max(after.st_mtime_ns, after.st_ctime_ns, ceil(getattr(after, "st_birthtime", 0) * 10**9))
    seconds, nanoseconds = divmod(latest, 10**9)
    bound = datetime.fromtimestamp(seconds, UTC) + timedelta(microseconds=(nanoseconds + 999) // 1000)
    return raw, bound


def _verified_receipt(path: Path, *, now: datetime):
    raw, bound = _observed_archive(path)
    status = public_after_market_status(json.loads(raw))
    receipt = archive_receipt(status, now=now)
    if receipt is None or path.name != f"{receipt.identity}.json" or not receipt.finished_at <= bound <= now:
        raise ValueError("PLUS_SIGNAL_PUBLICATION_ARCHIVE_CLOCK_INVALID")
    return receipt, status["last_run"]["historical_publications"], bound, sha256(raw).hexdigest()


def _received_periods(root: Path, product: str, now: datetime):
    directory = root / RECEIPT_DIRECTORY
    if directory.resolve() != directory or not directory.is_dir():
        return {}
    candidates = tuple(islice(directory.iterdir(), 4097))
    if len(candidates) > 4096:
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_ARCHIVES_LIMIT")
    receipts = defaultdict(list)
    for path in sorted(candidates):
        if not re.fullmatch(r"[a-f0-9]{64}\.json", path.name):
            continue
        try:
            receipt, retained, bound, digest = _verified_receipt(path, now=now)
        except (OSError, ValueError) as exc:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID") from exc
        if product in receipt.revisions:
            receipts[receipt.trading_day].append((receipt, retained, bound, digest))
    return receipts


def _reviewed_weekly_readback(root: Path, contract: str, day: date, now: datetime):
    directory, next_open, hashes = _REVIEWED_WEEKLY_READBACKS[contract, day]
    root = root / directory
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
    docs = {}
    bounds = {}
    for name, expected in hashes.items():
        raw, bounds[name] = _observed_archive(root / name)
        if sha256(raw).hexdigest() != expected:
            raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
        docs[name] = json.loads(raw)
    intent, result, publications, verified = (docs[name] for name in ("intent.json", "result.json", "publications.json", "verified.json"))
    postplan = verified["postplan"]

    def check_key(row):
        return tuple(row["dataset"]), row["year"], row["month"]

    scope = postplan["scope_diagnostics"]
    checked = tuple(check_key(row) for row in scope)
    applied = tuple(check_key(row) for row in publications)
    finished = datetime.fromisoformat(verified["at"])
    bound = max(bounds.values())
    if (
        result["command"] != "data.contract-warmup" or result["status"] != "passed" or result["readonly"]
        or result["provider"] != "rqdata" or result["contract"] != contract or result["frequency"] != "1w"
        or result["effective_window"]["through"] != day.isoformat()
        or intent["plan_sha256"] != result["plan_sha256"] or result["blocked"] or result["failed"]
        or not len(applied) == len(set(applied)) == result["applied"] or set(applied) != set(checked)
        or set(applied) != {check_key(row) for row in result["targets"]}
        or verified["status"] != "EXACT_NATIVE_POSTPLAN_EMPTY" or not postplan["readonly"]
        or postplan["contract"] != result["contract"] or postplan["effective_window"] != result["effective_window"]
        or postplan["targets"] or any(row["planned"] for row in scope)
        or not datetime.fromisoformat(intent["at"]) < finished <= bound < next_open
        or bound > now
        or any(row["provenance"]["input_source"] != "rqdata" for row in publications)
    ):
        raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
    unavailable_weeks = _weekly_maintenance_interruptions(scope, contract)
    trade_range_weeks = _REVIEWED_WEEKLY_TRADE_RANGE_WEEKS.get((contract, day), frozenset())
    kind = WeeklyMaintenanceReadback(result["plan_sha256"], unavailable_weeks, trade_range_weeks)
    return kind, publications, bound, digest(hashes)


def _weekly_maintenance_interruptions(scope, contract: str) -> frozenset[date]:
    dataset = ("contract", contract[:-4].lower(), contract, "1w")
    unavailable = set()
    for row in scope:
        interruptions = row.get("weekly_quality_interruptions", ())
        if not row["reason_codes"] and not interruptions:
            continue
        if tuple(row["dataset"]) != dataset or row["reason_codes"] != ["WEEKLY_SOURCE_PRICE_UNAVAILABLE"] or not interruptions:
            raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
        for item in interruptions:
            end = datetime.fromisoformat(item["week_end"])
            if (
                end.utcoffset() is None or (end.year, end.month) != (row["year"], row["month"])
                or not re.fullmatch(r"[a-f0-9]{64}", item["source_identity"])
            ):
                raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
            unavailable.add(end.date())
    return frozenset(unavailable)


def _reviewed_daily_warmup(root: Path, dataset: tuple[str, ...], archive: DailyWarmupArchive, now: datetime):
    root = root / archive.directory
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
    docs = []
    observed = []
    for name, expected in archive.hashes.items():
        raw, bound = _observed_archive(root / name)
        if sha256(raw).hexdigest() != expected:
            raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
        docs.append(json.loads(raw))
        observed.append(bound)
    intent, result, publications, verified = docs
    postplan = verified["postplan"]
    since, through = archive.since, archive.through
    window = {"start": since.isoformat(), "through": through.isoformat()}
    count = result["expected_bar_count"]
    if verified["status"] == "FU_DAILY_WARMUP_VERIFIED":
        checked_rows = ((row["file"], row["sha256"]) for row in verified["active_partitions"])
        complete = (verified["readonly"] and not verified["provider_requests"]
                    and verified["bars"]["count"] == count and not verified["bars"]["quality_facts"])
    elif verified["status"] == "FULL_D1_PREFIX_VERIFIED":
        checked_rows = ((row["path"], row["sha256"]) for row in verified["active_files"])
        complete = (
            (verified["symbol"], verified["contract"]) == dataset[1:3]
            and verified["bars"] == count and not verified["facts"]
            and datetime.fromisoformat(verified["first"]).date() == since
            and datetime.fromisoformat(verified["last"]).date() == through
            and observed[2] < datetime.fromisoformat(verified["at"]) <= observed[3]
        )
    else:
        raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")

    def months(rows):
        return {(tuple(row["dataset"]), row["year"], row["month"]) for row in rows}

    applied = months(publications)
    checked = {
        (int(path.parent.parent.name.removeprefix("year=")), int(path.parent.name.removeprefix("month=")),
         path.name, sha)
        for name, sha in checked_rows if (path := Path(name)).is_absolute()
    }
    pointers = {(row["year"], row["month"], row["file_name"], row["file_name"].split(".")[1])
                for row in publications}
    expected_months = set(range(since.year * 12 + since.month, through.year * 12 + through.month + 1))
    if (
        result["command"] != "data.contract-warmup" or result["status"] != "passed" or result["readonly"]
        or result["provider"] != "rqdata" or result["blocked"] or result["failed"]
        or any((doc["symbol"], doc["contract"], doc["frequency"]) != dataset[1:] for doc in (result, postplan))
        or any(field in intent and intent[field] != value for field, value in zip(
            ("symbol", "contract", "frequency"), dataset[1:], strict=True,
        ))
        or intent["plan_sha256"] != result["plan_sha256"]
        or result["effective_window"] != window or postplan["effective_window"] != window
        or not len(publications) == len(applied) == result["applied"]
        or any(key != dataset or not 1 <= month <= 12 for key, _, month in applied)
        or {year * 12 + month for _, year, month in applied} != expected_months
        or applied != months(result["targets"]) or applied != months(postplan["scope_diagnostics"])
        or not complete
        or not postplan["readonly"] or postplan["targets"]
        or any(row["planned"] or row["reason_codes"] for row in postplan["scope_diagnostics"])
        or not datetime.fromisoformat(intent["at"]) <= observed[0] < observed[1] <= observed[2] < observed[3] <= now
        or observed[3].date() != through
        or not pointers <= checked or any(row["provenance"]["input_source"] != "rqdata" for row in publications)
    ):
        raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
    receipt = DailyWarmupMaintenanceReadback(result["plan_sha256"], archive.proof_scope)
    return receipt, publications, observed[3], digest(archive.hashes)


def _reviewed_legacy_market_readback(
    path: Path, day: date, now: datetime, product: str, contract: str, frequency: str,
):
    expected, code, cutoff = _REVIEWED_LEGACY_MARKET_READBACKS[day]
    if not path.is_absolute():
        raise ValueError("PLUS_SIGNAL_LEGACY_READBACK_INVALID")
    raw, bound = _observed_archive(path)
    if sha256(raw).hexdigest() != expected:
        raise ValueError("PLUS_SIGNAL_LEGACY_READBACK_INVALID")
    status = public_after_market_status(json.loads(raw))
    run = status["last_run"]
    live = run["live_evidence"]
    started, reconciled, cleaned, finished = (datetime.fromisoformat(value) for value in (
        run["started_at"], live["reconciled_at"], live["cleanup_checked_at"], run["finished_at"],
    ))
    if (
        status["schema_version"] != 3 or status["current_run"] is not None or status["last_failure"] is not None
        or run["status"] != "passed" or run["attempts"] != 1 or run["error_code"] is not None
        or run["trading_day"] != day.isoformat() or status["last_successful_trading_day"] != run["trading_day"]
        or live["code_commit"] != code or live["run_started_at"] != run["started_at"]
        or live["attempt"] != run["attempts"] or live["trading_day"] != run["trading_day"]
        or not live["rank1_matches_snapshot"] or live["snapshot_sha256"] != live["formal_rank1_sha256"]
        or not live["cleanup_verified"] or live["remaining_bar_keys"] != 0 or live["subscription_present"]
        or live["canonical_live_exclusion"] != "historical_publications_recorded"
        or not started <= reconciled <= cleaned <= finished <= bound < cutoff or bound > now
    ):
        raise ValueError("PLUS_SIGNAL_LEGACY_READBACK_INVALID")
    publications = [row for row in run["historical_publications"]
                    if row["dataset"][:3] == ["contract", product, contract]]
    if not {frequency, "1m"} <= {row["dataset"][3] for row in publications if row["provenance"]["input_source"] == "rqdata"}:
        return None
    receipt = LegacyMarketReadback(digest({"trading_day": day.isoformat(), "code_revision": code, "archive": expected}))
    return receipt, publications, bound, expected


def _partitions_for(publications, dataset: DatasetKey, day: date):
    key = dataset.as_tuple()
    # The archive readback checks the final registered pointer for each month.
    for publication in reversed(publications):
        if tuple(publication["dataset"]) == key and (publication["year"], publication["month"]) == (day.year, day.month):
            if publication["provenance"]["input_source"] in {"rqdata", "historical_provider"}:
                yield publication["file_name"]
            return


def _with_dated_execution_minutes(market, dataset, proofs, readbacks):
    minute_dataset = replace(dataset, frequency=BarFrequency.M1)
    publications_by_receipt = {(receipt.identity, archive): publications
                               for receipt, publications, _, archive in readbacks}
    months = {}
    for day, proof in proofs.items():
        publications = publications_by_receipt[proof.receipt, proof.archive_sha256]
        for name in _partitions_for(publications, minute_dataset, day):
            month = day.year, day.month, name
            if month not in months:
                grouped = defaultdict(list)
                try:
                    for row in market.store.read_receipted_month(minute_dataset, *month):
                        grouped[row.trading_day].append(row)
                except StorageError:
                    pass
                months[month] = grouped
            rows = months[month].get(day)
            if not rows or rows[-1].bar_end != proof.bar.bar_end or rows[-1].bar_end >= proof.available_at:
                continue
            volume_matches = sum(row.volume for row in rows) == proof.bar.volume
            interest_matches = proof.bar.open_interest is None or rows[-1].open_interest == proof.bar.open_interest
            if not volume_matches or not interest_matches:
                proofs[day] = replace(proof, execution_minutes=(name.split(".")[1], execution_minute_digest(rows)))


def _warmup_proofs(market, dataset, periods, bars, before, readbacks, joint):
    # Content-addressed candidates can exist before commit. Only archived Catalog
    # readback naming the exact bytes establishes official prior availability.
    candidates = sorted(
        ((record, record[0].proof_scope if isinstance(record[0], DailyWarmupMaintenanceReadback)
          else PUBLISHED_WARMUP_POLICY, None)
         for record in readbacks if record[2] < before),
        key=lambda candidate: candidate[0][2],
    )
    if joint is not None:
        record, partition = joint
        if isinstance(record[0], WeeklyMaintenanceReadback):
            candidates.append((record, PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY, None))
        else:
            candidates.append((record, PUBLISHED_JOINT_WARMUP_POLICY, partition))
    proofs = {}
    if dataset.as_tuple() == ("contract", "sc", sc_weekly_warmup.CONTRACT, "1w"):
        observed, receipt, archived, _ = sc_weekly_warmup.archive()
        bound = datetime.fromisoformat(observed)
        if bound < before:
            partitions = {
                (item.year, item.month): match[1]
                for item in market.catalog.all_partitions(dataset)
                if (match := re.fullmatch(r"part\.([0-9a-f]{64})\.parquet", item.file_path.name))
            }
            for day, days in periods.items():
                item = archived.get(day.isoformat())
                source = canonical_bar_source_sha256(bars[day])
                partition = partitions.get((day.year, day.month), "")
                if (item and source == item["bar_source_sha256"] and bars[day].bar_end < bound and partition):
                    proofs[day] = PublishedSignalBar(
                        bars[day], bound, receipt, sc_weekly_warmup.ARCHIVE_SHA256, partition, source, days,
                        proof_scope=sc_weekly_warmup.SCOPE,
                    )
    months = defaultdict(dict)
    for day, days in periods.items():
        if day in proofs:
            continue
        bar = bars[day]
        months[day.year, day.month][day] = (bar, days, canonical_bar_source_sha256(bar))
    for (year, month), unmatched in months.items():
        month_key = date(year, month, 1)
        for (receipt, publications, bound, archive), scope, required_partition in candidates:
            for name in _partitions_for(publications, dataset, month_key):
                partition = name.split(".")[1]
                if required_partition is not None and partition != required_partition:
                    continue
                try:
                    retained = market.store.read_receipted_month(dataset, year, month, name)
                except StorageError:
                    continue
                for row in retained:
                    item = unmatched.get(row.trading_day)
                    if item is None or not row.bar_end < bound:
                        continue
                    proof_scope = scope
                    if isinstance(receipt, WeeklyMaintenanceReadback):
                        if row.trading_day in receipt.unavailable_weeks:
                            continue
                        if scope == PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY and row.trading_day in receipt.trade_range_weeks:
                            proof_scope = PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY
                    bar, days, source = item
                    if canonical_bar_source_sha256(row) == source:
                        proofs[row.trading_day] = PublishedSignalBar(
                            bar, bound, receipt.identity, archive, partition, source, days, proof_scope=proof_scope,
                            maintenance_readback=isinstance(receipt, WeeklyMaintenanceReadback),
                            legacy_daily_readback=dataset.frequency is BarFrequency.D1 and isinstance(receipt, LegacyMarketReadback),
                            legacy_weekly_readback=dataset.frequency is BarFrequency.W1 and isinstance(receipt, LegacyMarketReadback),
                        )
                        del unmatched[row.trading_day]
            if not unmatched:
                break
        if unmatched:
            raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING", next(iter(unmatched)))
    return proofs


def read_signal_publications(
    market, *, product: str, contract: str, frequency: str, since: date, through: date,
    archive_root: Path | None = None, now: datetime | None = None, activation_start: date | None = None,
) -> tuple[dict, ...]:
    """Read each due D1/W1 bar and authenticate its content and availability time."""
    if frequency not in PUBLISHED_FREQUENCIES:
        return ()
    now = now or datetime.now(UTC)
    try:
        expected = expected_signal_periods(market, product, frequency, since, through)
        if not expected:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", since)
        evaluation = {day: days for day, days in expected.items() if activation_start is None or day >= activation_start}
        first_open = None
        if activation_start is not None:
            if not since <= activation_start <= through:
                raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID", activation_start)
            first_open = min(window.start for window in market.session_windows(
                symbol=product, trading_day=activation_start,
            ))
            if first_open.utcoffset() is None or first_open >= now:
                raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID", activation_start)
        receipts = _received_periods(archive_root or formal_archive_root(), product, now)
        if frequency == "1w" and (weekly_dir := os.getenv("GUIYI_BACKTEST_WEEKLY_READBACK_DIR")):
            for reviewed_contract, day in _REVIEWED_WEEKLY_READBACKS:
                if reviewed_contract != contract or day not in expected:
                    continue
                try:
                    reviewed = _reviewed_weekly_readback(Path(weekly_dir), contract, day, now)
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    raise SignalPublicationBlocked("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID", day) from exc
                receipts.setdefault(day, []).append(reviewed)
        legacy_paths = os.getenv("GUIYI_BACKTEST_LEGACY_MARKET_READBACKS")
        if legacy_paths is None and frequency == "1d":
            legacy_paths = os.getenv("GUIYI_BACKTEST_LEGACY_D1_READBACKS")
        if legacy_paths:
            paths = json.loads(legacy_paths)
            if not isinstance(paths, dict):
                raise SignalPublicationBlocked("PLUS_SIGNAL_LEGACY_READBACK_INVALID", since)
            for day in _REVIEWED_LEGACY_MARKET_READBACKS:
                if day not in expected or day.isoformat() not in paths:
                    continue
                try:
                    reviewed = _reviewed_legacy_market_readback(
                        Path(paths[day.isoformat()]), day, now, product, contract, frequency,
                    )
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    if day in evaluation and not receipts.get(day):
                        raise SignalPublicationBlocked("PLUS_SIGNAL_LEGACY_READBACK_INVALID", day) from exc
                    continue
                if reviewed is not None:
                    receipts.setdefault(day, []).append(reviewed)
        if missing := next((day for day in evaluation if not receipts.get(day)), None):
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", missing)
        selected = BarFrequency(frequency)
        dataset = DatasetKey(DatasetKind.CONTRACT, product, contract, selected)
        page = market.query_contract_trading_days(
            ContractTradingDayQuery(product, contract, selected, since, through),
        )
        if page.requested_trading_day_window != (since, through):
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH", since)
    except SignalPublicationBlocked:
        raise
    except MarketDataError as exc:
        raise SignalPublicationBlocked(exc.code) from exc
    except (OSError, ValueError) as exc:
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID") from exc
    by_day = {bar.trading_day: bar for bar in page.bars}
    if tuple(by_day) != tuple(expected) or len(by_day) != len(page.bars):
        missing = next((day for day in expected if day not in by_day), None)
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH", missing)
    proofs = {}
    joint = None
    for day, days in evaluation.items():
        bar = by_day[day]
        source = canonical_bar_source_sha256(bar)
        matched = None
        for record in sorted(receipts[day], key=lambda entry: entry[2]):
            receipt, publications, bound, archive = record
            if bound <= bar.bar_end:
                continue
            if isinstance(receipt, WeeklyMaintenanceReadback) and day in receipt.unavailable_weeks:
                continue
            for name in _partitions_for(publications, dataset, day):
                try:
                    archived = market.store.read_receipted_month(dataset, day.year, day.month, name)
                except StorageError:
                    continue
                matching = tuple(row for row in archived if row.trading_day == day and row.bar_end == bar.bar_end)
                if len(matching) == 1 and canonical_bar_source_sha256(matching[0]) == source:
                    matched = PublishedSignalBar(
                        bar, bound, receipt.identity, archive, name.split(".")[1], source, days,
                        maintenance_readback=isinstance(receipt, WeeklyMaintenanceReadback),
                        legacy_daily_readback=selected is BarFrequency.D1 and isinstance(receipt, LegacyMarketReadback),
                        legacy_weekly_readback=selected is BarFrequency.W1 and isinstance(receipt, LegacyMarketReadback),
                    )
                    break
            if matched:
                if joint is None:
                    joint = (record, matched.partition_sha256)
                break
        if not matched:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_RETAINED_BAR_MISMATCH", day)
        proofs[day] = matched
    readbacks = [record for records in receipts.values() for record in records]
    if first_open is not None:
        warmup = {day: days for day, days in expected.items() if day not in evaluation}
        daily_warmup_dir = os.getenv("GUIYI_BACKTEST_DAILY_WARMUP_READBACK_DIR")
        dataset_identity = dataset.as_tuple()
        if daily_warmup_dir and (daily_archive := _REVIEWED_DAILY_WARMUP_ARCHIVES.get(dataset_identity)):
            if any(daily_archive.since <= day <= daily_archive.through for day in warmup):
                try:
                    readbacks.append(_reviewed_daily_warmup(Path(daily_warmup_dir), dataset_identity, daily_archive, now))
                except (OSError, ValueError, TypeError, KeyError, IndexError):
                    # A bad optional batch cannot disqualify independently proven warmup.
                    pass
        proofs.update(_warmup_proofs(market, dataset, warmup, by_day, first_open, readbacks, joint))
    if selected is BarFrequency.D1:
        _with_dated_execution_minutes(market, dataset, proofs, readbacks)
    return tuple(proofs[day].proof() for day in expected)
