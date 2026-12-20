"""Bind daily RQData parameters, CZCE settlement and order witnesses to existing Plus checks."""

from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256
import json
import re
from xml.etree import ElementTree as ET

from app.backtest_center.plus_costs import DatedCosts, CZCE_DATED_DAILY_LIMIT
from scripts.research.htdy_forward_terms import SHFE_LIMIT, CZCE_MARKET
from s9d_inputs import DAY, OUT, put, read, require, digest


@lru_cache(None)
def exchange(day):
    paths = [OUT / "czce" / f"{day}.{suffix}" for suffix in ("txt", "xml")]
    require(all(p.resolve() == p for p in paths))
    clear, reference = (p.read_bytes() for p in paths)
    title, columns, *lines = clear.decode("utf-8-sig").splitlines()
    require(
        title.strip() == f"郑州商品交易所期货结算参数表({day})"
        and columns.endswith("|交易限额")
    )
    table = {}
    for line in lines:
        fields = [v.strip() for v in line.split("|")]
        if not fields[0]:
            continue
        require(fields[0] not in table)
        table[fields[0]] = dict(zip(columns.split("|"), fields, strict=True))
    root = ET.fromstring(reference)
    require(root.tag == "Contracts")
    return table, root, sha256(clear).hexdigest(), sha256(reference).hexdigest()


def proof(day, c, row, settlement, margin):
    key = c[:-4] + c[-3:]
    table, root, clr, ref = exchange(day)
    r = table[key]
    (node,) = root.findall(f"Contract[CtrCd='{key}']")
    require(
        node.findtext("YrCd") == "20" + c[-4:-2]
        and node.findtext("MnthCd") == c[-2:]
        and node.findtext("PrdCd") == c[:-4]
        and node.findtext("ExchCd") == "XZCE"
        and node.findtext("PrdTp") == "期货"
        and node.findtext("MaxOrdSz") == "限价指令1000手|市价指令200手"
        and len(node.findall("TradingLimit")) == 1
        and node.findtext("TradingLimit") == r["交易限额"],
        "CZCE_ORDER",
    )
    require(
        D(r["当日结算价"].replace(",", "")) == settlement
        and D(r["交易保证金率(%)"]) == 100 * D(margin["long_margin_ratio"]),
        "CZCE_SETTLEMENT",
    )
    kind, divisor = {"绝对值": ("by_volume", 1), "比例值": ("by_money", 10000)}[
        r["手续费收取方式"]
    ]
    require(
        row["commission_type"] == kind
        and D(r["交易手续费"]) / divisor
        == D(row["open_commission"])
        == D(row["close_commission"])
        and D(r["日内平今仓交易手续费"]) / divisor == D(row["close_commission_today"]),
        "CZCE_COST",
    )
    return dict(
        exchange_contract=key,
        clearing_limit=r["交易限额"],
        reference_limit=node.findtext("TradingLimit"),
        clearing_sha256=clr,
        reference_sha256=ref,
    )


def terms(h, cfg, packet):
    c, p = cfg.contract, cfg.product
    full = read(f"rates/{c}.json")
    rows = {DAY(r["trading_date"]): r for r in full}
    calendar = list(map(DAY, read("calendar.json")))
    successor = dict(zip(calendar, calendar[1:]))
    days = h.execution_calendar(cfg, packet)
    require(
        len(rows) == len(full) and list(rows) == sorted(rows) and set(days) <= set(rows)
    )
    metal = p in ("al", "zn")
    require(h.GUIDED_PRODUCTS[p].exchange == ("SHFE" if metal else "CZCE"))
    active = {d: rows[d] for d in days}
    following = {d: rows[successor[d]] for d in days}
    for row in rows.values():
        require(
            row["contract"] == c
            and D(row["min_order_quantity"]) == 1
            and D(row["long_margin_ratio"]) == D(row["short_margin_ratio"])
            and 0 < D(row["short_margin_ratio"]) <= 1
            and int(re.search("[0-9]+", row["trade_unit"])[0])
            == h.GUIDED_PRODUCTS[p].multiplier,
            "TERMS",
        )
    # The successor supplies only the settlement margin. Future fees may
    # still be unpublished; they cannot fund or price today's fills.
    for row in active.values():
        require(
            row["commission_type"] in ("by_volume", "by_money")
            and all(
                D(row[k]).is_finite() and D(row[k]) >= 0
                for k in (
                    "open_commission",
                    "close_commission",
                    "close_commission_today",
                )
            ),
            "TERMS",
        )
    changes = {
        d: successor[d]
        for d in active
        if D(active[d]["long_margin_ratio"]) != D(following[d]["long_margin_ratio"])
    }
    interval = dict(
        effective_trading_date=str(min(days)),
        valid_through_sample_trading_date=str(max(days)),
    )
    ex = h.GUIDED_PRODUCTS[p].exchange.lower()
    # Only the modeled low-message tier carries over. Preserve the actual
    # coverage of the previous review and identify this extension as research.
    old = p.upper() + ("2703" if p == "pk" else "2701")
    archive = h.archived_contract()
    path = archive.reviewed_cost_path(old, historical=True)
    pin = archive.reviewed_order_terms(old, historical=True)[1]
    require(path.resolve() == path and path.parent == h.TERMS / "inputs")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == pin, "MESSAGE_SOURCE")
    original = json.loads(raw)["evidence"][ex + "_order_report_fee"]
    reporting = dict(
        original,
        effective_from_trading_date=str(min(days)),
        valid_through_sample_trading_date=str(max(days)),
    )
    require(
        original["dated_rule_sources"]
        and D(reporting["zero_fee_cny_per_message"]) == 0
        and original["valid_through_sample_trading_date"] == "2026-12-02"
    )
    for d in days:
        minutes = sum(
            (s.end - s.start).total_seconds() / 60
            for s in packet.sessions
            if s.day == d
        )
        require(
            0 < minutes <= reporting["modeled_max_native_minutes"]
            and 3 * minutes
            <= min(
                reporting["max_modeled_messages_per_contract_per_day"],
                reporting["zero_fee_max_daily_messages"],
            ),
            "MESSAGE_BOUND",
        )
    evidence = {
        ex + "_order_report_fee": reporting,
        "reporting_basis": {
            "original": original,
            "sha256": pin,
            "contract": old,
            "mode": "research_continuation_only",
        },
        "order_source": SHFE_LIMIT if metal else CZCE_MARKET[p],
    }
    policy = None
    if metal:
        require(all(D(r["max_order_quantity"]) >= 1 for r in active.values()))
        policy = h.archived_contract().HISTORICAL_LIMIT_POLICY
    else:
        evidence["czce_market_order_quantity"] = dict(
            contracts=[c],
            order_type="MarketOrder",
            minimum_per_order="1",
            maximum_per_order="200",
            separate_daily_opening_limit=None,
            **interval,
        )
        evidence["czce_daily_opening_limit"] = dict(
            physical_contract=c,
            source=CZCE_DATED_DAILY_LIMIT,
            trading_days={
                str(d): proof(d, c, active[d], packet.days[d].settlement, following[d])
                for d in days
            },
        )
    name = f"terms/{cfg.start}-{c}.json"
    put(
        name,
        dict(
            rows=list(active.values()),
            settlement={str(d): v for d, v in following.items()},
            evidence=evidence,
            order_policy=policy,
            rates_source="rqdata.futures.get_trading_parameters",
            rates_sha256=digest(full),
        ),
    )
    path = OUT / name
    pin = h.hashfile(path)
    costs = DatedCosts(
        path,
        pin,
        digest(list(active.values())),
        active,
        following,
        c,
        c + "_s9d_202612_v1",
        ("rqdata.futures.get_trading_parameters", evidence["order_source"]),
        changes,
        order_policy=policy,
        order_policy_evidence_sha256=pin,
    )
    costs.verify_unchanged()
    h.limits(cfg, packet, costs)
    return costs
