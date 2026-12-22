"""Pre-open study labels only. Never reads trades or issues an entry direction.

The five-day horizon, efficiency penalty and peer vote are research assumptions.
A score is the absolute sum of daily moves times the fraction not retraced.
"""
from collections import Counter
from datetime import datetime
from decimal import Decimal, localcontext
import json
from pathlib import Path

from app.backtest_center.codec import digest, encode

OUTPUT = Path(__file__).resolve().parents[2] / "output/subing-course-20261222/focus"
PINS = {
    "universe": "4a6f243482e4cf1efecad94632ff993093957821787f31aa20fdd142ea4a7c13",
    "forward": "365797afd879025ba7f33fe347b91638bd17b2becfabb04210d9b98c4d31efba",
}


def require(ok, code):
    if not ok:
        raise ValueError("SUBING_FOCUS_" + code)


def scores(moves):
    totals, distances, efficiency, strength = {}, {}, {}, {}
    for p, values in moves.items():
        total = totals[p] = sum(values)
        distance = distances[p] = sum(map(abs, values))
        efficiency[p] = abs(total) / distance if distance else Decimal(0)
        strength[p] = abs(total) * efficiency[p]
    return totals, distances, efficiency, strength


def preopen(returns, opens, sectors):
    """Rank each date once across the fixed universe, using no observations from that date."""
    products = sorted(sectors)
    require(products and opens.keys() == returns.keys() == sectors.keys(), "SCOPE")
    days = sorted(opens[products[0]])
    require(days and all(sorted(opens[p]) == days for p in products), "CALENDAR")
    peers = {p: [q for q in products if p != q and sectors[q] == sectors[p]] for p in products}
    table = {p: {} for p in products}
    for index, day in enumerate(days):
        prior = days[max(0, index - 5):index]
        observations = {p: [returns[p].get(d, (None, None)) for d in prior] for p in products}
        missing = any(value is None or known is None for seq in observations.values() for value, known in seq)
        if len(prior) < 5 or missing:
            for p in products:
                table[p][day] = dict(active=None, known_at=None, rank=None, side=None, sector=sectors[p],
                                     peers=len(peers[p]), agreeing=None, move=None, path=None, efficiency=None,
                                     score=None, reason="WARMUP" if len(prior) < 5 else "MISSING")
            continue
        known = max(time for seq in observations.values() for _, time in seq)
        require(known < min(opens[p][day] for p in products), "CLOCK")
        totals, distances, efficiency, strength = scores({
            p: [value for value, _ in seq] for p, seq in observations.items()
        })
        for p in products:
            rank = 1 + sum(value > strength[p] for value in strength.values())
            side = "LONG" if totals[p] > 0 else "SHORT" if totals[p] < 0 else None
            agreeing = sum(totals[p] * totals[q] > 0 for q in peers[p])
            reason = next((why for passed, why in (
                (bool(peers[p]), "NO_PEERS"), (side is not None, "FLAT"),
                (rank <= 10, "OUTSIDE_TOP_TEN"), (2 * agreeing > len(peers[p]), "NO_MAJORITY")
            ) if not passed), "FOCUS")
            table[p][day] = dict(active=None if not peers[p] else reason == "FOCUS",
                                 known_at=known.isoformat(), rank=rank, side=side, sector=sectors[p],
                                 peers=len(peers[p]), agreeing=agreeing, move=str(totals[p]),
                                 path=str(distances[p]), efficiency=str(efficiency[p]),
                                 score=str(strength[p]), reason=reason)
    return table


def rebuild(window):
    """Use the exact archived physical daily inputs and verify their original pre-open projection."""
    from app.market_data.product_taxonomy import load_product_taxonomy
    from scripts.research import subing_atr_breadth as breadth
    from scripts.research import subing_course_forward as forward
    from scripts.research import subing_course_market as market

    require(window in PINS, "WINDOW")
    products = breadth.PRODUCTS
    taxonomy = load_product_taxonomy()
    sectors = {p: taxonomy[p].sector for p in products}
    opens, returns = {}, {}
    with localcontext() as ctx:
        ctx.prec = 28
        if window == "universe":
            _, manifests = breadth.evidence()
            scope = json.loads((breadth.ARCHIVE / "scope.json").read_bytes())
            for p in products:
                _, returns[p], _ = breadth.market(p, manifests[p], scope[p])
                rank, *_ = breadth.source(p, scope[p])
                opens[p] = {r["trading_day"]: datetime.fromisoformat(r["first_session_open"]) for r in rank}
            expected = market.ATTENTION_PIN
        else:
            manifests = forward.manifests(products)
            require(digest(manifests) == forward.FACTORS_PIN, "FACTORS")
            for p in products:
                opens[p], returns[p] = forward.daily(p, manifests[p])
            expected = forward.ATTENTION_PIN
        require(digest(market.preopen(returns, opens, sectors)) == expected, "PREOPEN_DRIFT")
        return preopen(returns, opens, sectors)


def focus(window):
    """Read a validated whole-pool table. Side describes past direction, not an order filter."""
    require(window in PINS, "WINDOW")
    path = OUTPUT / (PINS[window] + ".json")
    require(path.resolve() == path and path.is_file(), "CACHE_MISSING")
    data = json.loads(path.read_bytes())
    require(digest(data) == PINS[window], "CACHE_CHANGED")
    return data


def main():
    from scripts.research.subing_v5_universe import seal

    for window in PINS:
        labels = rebuild(window)
        pin = digest(labels)
        require(pin == PINS[window], "LABEL_DRIFT")
        path = OUTPUT / (pin + ".json")
        require(path.resolve() == path, "CACHE_PATH")
        seal(path, encode(labels).encode())
        require(focus(window) == labels, "READBACK")
        print(window, pin, Counter(r["reason"] for book in labels.values() for r in book.values()), flush=True)


if __name__ == "__main__":
    main()
