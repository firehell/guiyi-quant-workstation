"""Read-only provider preflight for missing old-contract exits. No catalog or partition publication."""

from contextlib import redirect_stdout, redirect_stderr
import os
from pathlib import Path
import sys

from app.market_data.composition import build_historical_data_manager
from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind
from app.market_data.historical_data_manager import BarFetchRequest
from app.market_data.storage import PublishRequest
from app.private_settings import load_private_execution_settings
from scripts.research.subing_adaptive_universe47 import local_market
from s9d_inputs import (
    DAY,
    OUT,
    PRODUCTS,
    ROOT,
    digest,
    error,
    minutes,
    plan,
    put,
    read,
    require,
)


def gaps():
    for p in PRODUCTS:
        s = plan(p)
        for part in s["segments"]:
            c = part["contract"]
            require(c[:-4] == p.upper() and c[-4:].isdigit())
            if (OUT / f"minute/{c}.json").is_file():
                continue
            days = [
                d
                for d in sorted(s["sessions"])
                if part["warmup"] <= d <= part["through"]
            ]
            missing = [d for d in days if not (OUT / f"split/{c}-{d}.json").is_file()]
            require(
                set(missing) <= {part["through"]}
                and len(missing) == 1
                and part["end"] < part["through"],
                "UNEXPECTED_GAP",
            )
            yield p, c, days, missing[0]


def preflight():
    tasks = list(gaps())
    require((OUT / "calendar.json").is_file() and len(tasks) <= 5)
    if not tasks:
        return
    settings, _ = load_private_execution_settings(
        Path.home() / "Library/Application Support/GuiyiQuant/project.env"
    )
    with local_market() as market:
        manager = build_historical_data_manager(
            market.catalog.session,
            data_root=OUT / "unpublished",
            config_root=ROOT,
            provider_settings=settings,
        )
        for p, c, days, d in tasks:
            key = DatasetKey(DatasetKind.CONTRACT, p, c, BarFrequency.M1)
            ends = manager.coverage.expected_bar_ends_for_trading_days(key, (DAY(d),))
            calendar = manager.coverage.trading_days_for_bar_ends(key, ends)
            require(ends and set(calendar) == {DAY(d)})
            with (
                open(os.devnull, "w") as dev,
                redirect_stdout(dev),
                redirect_stderr(dev),
            ):
                (batch,) = manager.provider.fetch_many(
                    (BarFetchRequest(key, ends, calendar),)
                )
            require(
                not batch.price_unavailable
                and all(b.trading_day == DAY(d) for b in batch.bars)
            )
            manager.store.validate(PublishRequest(key, 2026, 12, batch.bars, ends))
            raw = minutes(batch.bars)
            put(
                f"preflight/{c}-{d}.json",
                dict(
                    contract=c,
                    day=d,
                    sha256=digest(raw),
                    rows=raw,
                    source="RQData_readonly_staging",
                    published=False,
                ),
            )
            merged = [
                r
                for day in days
                for r in (raw if day == d else read(f"split/{c}-{day}.json"))
            ]
            put(f"minute/{c}.json", merged)
            print(c, d, len(raw), flush=True)


if __name__ == "__main__":
    sys.excepthook = lambda t, e, tb: print("FAIL", error(e), flush=True)
    preflight()
