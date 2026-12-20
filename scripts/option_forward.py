"""Adapter called by the local OEB10 observer. All writes stay under output."""

from pathlib import Path
from datetime import datetime
from decimal import Decimal as D
import json
import os
from tempfile import NamedTemporaryFile

from app.market_data.option_observation import TZ, check, itm, observe, fetch_live

LOCK = "ebf24b97032f749e6da732eefb1edbe7269329045f586d2644a4bc247011af9f"
ROOT = Path(__file__).resolve().parents[1] / "output" / "oeb-watch-20261220"


def save(path, value):
    check(path.resolve() == path and path.is_relative_to(ROOT), "LOCAL_PATH")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def market(v, active, plan, accounts, read, now, stamp, *, sample=False):
    """Read selected physical legs, plus a near strike per supported direction in quiet windows."""
    check(v.lock == LOCK and not v.test, "PROFILE")
    day = v.asof
    dst = ROOT / ("演练" if sample else "行情") / day
    check(dst.resolve() == dst, "PATH")
    path = dst / "最新.json"
    old = json.loads(path.read_bytes()) if path.exists() else {}
    previous = old.get("prefixes", {})
    data = dict(
        lock=LOCK,
        day=day,
        asof=now.isoformat(),
        products={},
        quotes={},
        errors={},
        prefixes=dict(previous),
    )
    for p, (win, main, e, u) in active.items():
        try:
            w = v.h.maps[p][day]
            check(
                (str(e), u, win.contract.upper()) == (w["e"], w["u"], w["c"]), "MAPPING"
            )
            row = data["products"][p] = dict(
                main=w["c"],
                underlying=u,
                expiry=str(e),
                bar_end=datetime.fromtimestamp(main[-1][3], TZ).isoformat(),
            )
            codes = set()
            # A carried leg keeps its original contract even beyond the last entry window.
            held = {z["编号"] for a in accounts.values() for z in a["逐笔"] if z["余"]}
            for x in plan:
                if x["p"] != p or (x["day"] != day and x["id"] not in held):
                    continue
                symbol = itm(
                    v.chain[x["u"], x["expiry"], x["cp"]],
                    p,
                    x["u"],
                    x["expiry"],
                    x["day"],
                    x["cp"],
                    x["spot"],
                )
                check(symbol == x["option"] and day <= x["expiry"], "LEG")
                codes.add(symbol)
            if not codes and (sample or v.today[p, day]):
                values = v.fut[u, day]
                check(values[-1][3] == main[-1][3], "UNDERLYING_CLOCK")
                row["spot"] = str(D(str(values[-1][7])))
                for cp in {"ma": "CP", "p": "C", "ag": "P"}[p]:
                    codes.add(
                        itm(v.chain[u, str(e), cp], p, u, str(e), day, cp, row["spot"])
                    )
            for c in sorted(codes):
                try:
                    args = (c, day, v.calendar[p][day], now, previous.get(c))
                    if any(x["option"] == c and x["day"] == day for x in plan):
                        fact = observe(read(c, day)[0], *args)
                    else:
                        fact = fetch_live(v.h.api(), v.h.left, *args)
                    data["quotes"][c] = fact
                    data["prefixes"][c] = fact
                except Exception as exc:
                    data["errors"][c] = public_error(exc)
        except Exception as exc:
            data["errors"][p] = public_error(exc)
    data["observed_at"] = datetime.now(TZ).isoformat()
    save(dst / (stamp + ".json"), data)
    if not data["errors"]:
        save(path, data)
    return data


def public_error(exc):
    import re

    return str(exc) if re.fullmatch("OPTION_[A-Z_]+", str(exc)) else type(exc).__name__
