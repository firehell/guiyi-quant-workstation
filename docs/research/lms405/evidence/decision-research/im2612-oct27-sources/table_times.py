"""Identify compatible times from the published commodity marks in the two portfolios."""
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from app.market_data.domain import canonical_bar_source_sha256
from lms405_plan_driven_replay import local_market_case
from lms405_replay import read_session_series
from lms_near405_replay import encoded, sha


def clocks(*, market_input):
    session, market = market_input
    path = Path("docs/research/lms405/evidence/portfolio-oct-aligned-quotes.json")
    photos = {s["source"]: s["quotes"] for s in json.loads(path.read_text())["snapshots"]
              if s["source"] in {"WRoAkcEppg", "U03"}}
    assert len(photos) == 2
    day = date(2026, 10, 27)
    local = ZoneInfo("Asia/Shanghai")
    bars = {}
    for contract in sorted({c for marks in photos.values() for c in marks}):
        bars[contract] = read_session_series(session, market, contract[:-4].lower(), contract,
                                             "1m", timedelta(minutes=1), (day,))

    results = {}
    for name, quotes in photos.items():
        covers, closes = [], []
        for contract, value in quotes.items():
            mark = Decimal(value)
            series = bars[contract]
            covers.append({b.bar_end for b in series if b.low <= mark <= b.high})
            closes.append({b.bar_end for b in series if b.close == mark})
        results[name] = {
            "marks": quotes,
            "common_minute_close": [t.astimezone(local).isoformat() for t in sorted(set.intersection(*closes))],
            "common_minute_range": [t.astimezone(local).isoformat() for t in sorted(set.intersection(*covers))],
        }
    return {
        "quotes_only": results,
        "bar_sources": {c: {"count": len(series),
                            "sha256": sha(encoded([canonical_bar_source_sha256(b) for b in series]).encode())}
                        for c, series in bars.items()},
    }


if __name__ == "__main__":
    print(encoded(local_market_case(Path(".env"), case=clocks)), end="")
