"""Post-reveal snapshot quote comparison on the same physical session; prices are marks."""
import argparse
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from lms405_plan_driven_replay import local_market_case
from lms405_replay import check_session_coverage, photo_comparison, read_local
from lms405_right_side_study import LOCAL, ONE
from lms_near405_replay import encoded


def study(session, market):
    from app.market_data.domain import canonical_bar_source_sha256
    from app.market_data.market_data_service import MarketDataError
    from app.market_data.session_clock import SessionClockError, resolved_session_windows_for_trading_day

    marks = {
        "TA2601": "4710", "FG2601": "1050", "OI2601": "9985", "SA2601": "1234",
        "JM2601": "1209.50", "J2601": "1688.50", "SH2601": "2349", "I2601": "779.50", "RU2601": "15335",
    }
    day = date(2025, 11, 14)
    start = datetime(2025, 11, 13, 21, tzinfo=LOCAL)
    partial_upper = datetime(2025, 11, 13, 22, 6, tzinfo=LOCAL)
    all_bars, identity, unavailable = {}, {}, {}
    for contract in marks:
        symbol = contract[:-4].lower()
        try:
            market_rows = read_local(market, symbol, contract, "1m", day, day).bars
            sessions = resolved_session_windows_for_trading_day(
                session, exchange=market.catalog.exchange_for_symbol(symbol), symbol=symbol, trading_day=day,
            )
            check_session_coverage(market_rows, {day: sessions}, ONE)
        except (MarketDataError, SessionClockError) as error:
            unavailable[contract] = error.code
            continue
        bars = [bar for bar in market_rows if start < bar.bar_end <= partial_upper]
        all_bars[contract] = bars
        identity[contract] = [
            {"end": bar.bar_end.astimezone(LOCAL), "hash": canonical_bar_source_sha256(bar),
             "low": bar.low, "high": bar.high, "close": bar.close}
            for bar in bars if bar.low <= Decimal(marks[contract]) <= bar.high
        ]
    scope = dict(figure="after-unlock.jpg", published_at="2025-11-13T22:05:50+08:00",
                 marks_derived_as="visible open average plus long price or minus short price difference",
                 intended_contracts=list(marks), unavailable=unavailable)
    return scope | dict(
        completed_before_publication=photo_comparison(
            all_bars, start, datetime(2025, 11, 13, 22, 5, 50, tzinfo=LOCAL),
            {contract: marks[contract] for contract in all_bars},
        ),
        possible_formed_bar_envelope=photo_comparison(
            all_bars, start, datetime(2025, 11, 13, 22, 7, tzinfo=LOCAL),
            {contract: marks[contract] for contract in all_bars},
        ),
        canonical_matching_rows=identity,
    )


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("env", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
result = local_market_case(args.env, case=lambda *, market_input: study(*market_input))
with args.output.open("x", encoding="utf-8") as target:
    target.write(encoded(result))
