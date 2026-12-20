"""Isolated long-option accounts. Reconcile the frozen model, never submit an order."""

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal as D, localcontext

from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from app.market_data.option_observation import PRODUCTS, check, local
from guiyi_quant.htdy_paper.journal import journal, inspect, append

ACCOUNTS = tuple(a + t for a in ("A", "B", "C", "AG") for t in "12")
INITIAL = D("100000")


class OptionAccount:
    def __init__(self, key):
        check(key in ACCOUNTS, "ACCOUNT")
        self.key = key
        self.cash = INITIAL
        self.fees = self.slippage = self.premium = D(0)
        self.open = {}
        self.orders = {}
        self.used = Counter()
        self.net = defaultdict(D)
        self.cost = defaultdict(D)
        self.last = None
        self.fills = 0

    def order(self, x):
        k = x["id"]
        check(
            k not in self.orders
            and x["p"] in PRODUCTS
            and (x["p"] == "ag") == (self.key[:-1] == "AG"),
            "ORDER_SCOPE",
        )
        check(
            x["cp"] in ("C", "P")
            and x["option"] == x["u"] + x["cp"] + str(int(D(x["strike"])))
            and x["u"][:-4] == x["p"].upper()
            and x["u"][-4:].isdigit()
            and len(x["u"]) == len(x["p"]) + 4
            and D(x["strike"]) == int(D(x["strike"])) > 0,
            "ORDER_CONTRACT",
        )
        check(
            type(x["requested"]) is int
            and x["requested"] >= 0
            and local(x["entry"]) == local(x["signal"]) + timedelta(seconds=120),
            "ORDER_TERMS",
        )
        self.orders[k] = x

    def fill(self, r):
        k = r["id"]
        x = self.orders[k]
        p = x["p"]
        m = PRODUCTS[p]
        side = r["side"]
        n = r["lots"]
        at = local(r["at"])
        day = r["day"]
        check(
            x["day"] <= day <= x["expiry"]
            and at > local(x["entry"])
            and (self.last is None or at >= self.last),
            "FILL_CLOCK",
        )
        check(
            side in ("B", "S")
            and type(n) is int
            and n > 0
            and type(r["depth"]) is int
            and r["depth"] >= n,
            "FILL_SIZE",
        )
        px = D(r["price"])
        check(px.is_finite() and px > 0 and px % D(".5") == 0, "FILL_PRICE")
        group = x["group"]
        token = (at, x["option"], side)
        self.used[token] += n
        check(self.used[token] <= r["depth"], "SHARED_DEPTH")
        fee = (D(2) if p == "ag" else D(".5")) * n
        slip = D(m) * int(self.key[-1]) * n / 2
        if side == "B":
            check(
                k not in self.cost
                and day == x["day"]
                and at <= local(x["entry"]) + timedelta(seconds=60),
                "BUY_WINDOW",
            )
            self.used[group] += n
            check(self.used[group] <= x["requested"], "ALLOCATION")
            self.open[k] = dict(
                contract=x["option"],
                lots=n,
                price=str(px),
                expiry=x["expiry"],
                group=group,
            )
            self.premium += px * m * n
            amount = px * m * n + fee + slip
            delta = -amount
        else:
            check(k in self.open and self.open[k]["lots"] >= n, "OVERSELL")
            if day == x["day"] and p != "p":
                fee = D(0)
            self.premium -= D(self.open[k]["price"]) * m * n
            self.open[k]["lots"] -= n
            if not self.open[k]["lots"]:
                del self.open[k]
            amount = delta = px * m * n - fee - slip
        self.cash += delta
        self.net[group] += delta
        self.cost[k] += fee + slip
        self.fees += fee
        self.slippage += slip
        self.last = at
        self.fills += 1
        check(
            self.cash >= 0
            and self.premium >= 0
            and (self.cash, self.premium, amount)
            == tuple(D(r[z]) for z in ("cash", "used", "amount")),
            "CASH_MISMATCH",
        )

    def summary(self, marks):
        pending = {v["group"] for v in self.open.values()}
        closed = {k: net for k, net in self.net.items() if k not in pending}
        equity = self.cash
        for k, v in self.open.items():
            mark = D(marks[v["contract"]])
            check(mark.is_finite() and mark > 0, "MARK")
            equity += mark * v["lots"] * PRODUCTS[self.orders[k]["p"]]
        check(self.cash == INITIAL + sum(self.net.values()), "REPLAY_CASH")
        return dict(
            cash=str(self.cash),
            equity=str(equity),
            premium=str(self.premium),
            fees=str(self.fees),
            slippage=str(self.slippage),
            positions={k: dict(v) for k, v in self.open.items()},
            orders=len(self.orders),
            fills=self.fills,
            closed_groups=len(closed),
            realized=str(sum(closed.values(), D(0))),
        )


def replay(identity, events):
    check(
        events
        and events[0] == ("profile", identity)
        and identity["auto_order"] is False,
        "PAPER_IDENTITY",
    )
    accounts = {key: OptionAccount(key) for key in ACCOUNTS}
    last = None
    for day, item in events[1:]:
        check(
            (not last or day > last)
            and day == item["day"]
            and set(item["accounts"]) == set(ACCOUNTS),
            "PAPER_SEQUENCE",
        )
        for key, account in accounts.items():
            batch = item["accounts"][key]
            for order in batch["orders"]:
                check(
                    order["day"] == day
                    and local(order["signal"]) > local(identity["start"]),
                    "BEFORE_FREEZE",
                )
                account.order(order)
            for row in batch["fills"]:
                check(row["day"] == day, "PAPER_DAY")
                account.fill(row)
        last = day
    return accounts


def summaries(accounts, marks):
    return {k: a.summary(marks) for k, a in accounts.items()}


def commit(path, identity, events, expected):
    with localcontext(MONEY_CONTEXT):
        accounts = replay(identity, events)
        current = summaries(accounts, events[-1][1].get("marks", {}))
        check(set(expected) == set(ACCOUNTS), "ACCOUNT_SET")
        for key, account in accounts.items():
            r = current[key]
            ref = expected[key]
            check(
                (
                    D(r["equity"]),
                    D(r["realized"]),
                    r["closed_groups"],
                    sum(z["lots"] for z in account.open.values()),
                )
                == (D(ref["权益"]), D(ref["平仓净额"]), ref["完整组"], ref["未平手数"]),
                "STATEMENT",
            )
            check(
                {z["编号"]: D(z["成本"]) for z in ref["逐笔"] if z["手数"]}
                == dict(account.cost),
                "COST",
            )
            check(
                {z["编号"]: z["余"] for z in ref["逐笔"] if z["余"]}
                == {k: z["lots"] for k, z in account.open.items()},
                "POSITION",
            )
            r["intraday_drawdown_pct"] = str(ref["盘中回撤"])
        with journal(path) as db:
            sha = append(db, identity, events)
        with journal(path, readonly=True) as db:
            saved, after = inspect(db, identity)
            check(after == sha and saved == events, "JOURNAL_READBACK")
            check(
                summaries(replay(identity, saved), saved[-1][1].get("marks", {}))
                == summaries(accounts, events[-1][1].get("marks", {})),
                "RESTART",
            )
        return dict(
            identity=identity,
            days=len(events) - 1,
            through=events[-1][0] if len(events) > 1 else None,
            sha=sha,
            accounts=current,
        )
