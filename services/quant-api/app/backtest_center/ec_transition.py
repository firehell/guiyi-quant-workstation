"""Dated INE order admission and settlement references for EC."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from .codec import digest
from .errors import BacktestError

FRIDAY, MONDAY = date(2026, 5, 8), date(2026, 5, 11)
DAYS = (FRIDAY, MONDAY)
CONTRACT = "EC2606"
POLICY = "ine_ec2606_tick_transition_limit_research_v1"
ERROR = "PLUS_EC_SETTLEMENT_BRIDGE_UNVERIFIED"
NOTICE = "https://www.ine.cn/publicnotice/notice/202601/t20260116_830126.html"
ORDER_DAY_LIMIT = "https://www.shfe.com.cn/publicnotice/notice/202603/t20260303_830541.html"
LIMIT_RULE = "https://www.shfe.com.cn/publicnotice/notice/202511/t20251128_829646.html"
REPORT_FEE_TABLE = "https://www.shfe.com.cn/publicnotice/notice/202405/W020240522560662390342.jpg"
MONTHLY_TERMS = "https://www.ine.cn/reports/businessdata/adjtomonthlysettlementprm/202604/W020260429601494643851.xlsx"
MARGIN_RULE = "https://www.shfe.com.cn/publicnotice/notice/202603/t20260304_830551.html"
ORDER_DAYS = frozenset((date(2026, 5, 6), date(2026, 5, 7), *DAYS))
ORDER_EVIDENCE_SHA256 = "ace3d1210d9216202c736055ab9b63d8debb165a1dd3f489022609b160728397"
EXECUTION_EVIDENCE = (
    NOTICE, LIMIT_RULE, ORDER_DAY_LIMIT, REPORT_FEE_TABLE, MONTHLY_TERMS, MARGIN_RULE,
    *(f"https://www.ine.cn/data/busiparamdata/future/Settlement{day:%Y%m%d}.dat"
      for day in (date(2026, 4, 30), *sorted(ORDER_DAYS))),
)
LAUNCH_CONTRACT = "EC2404"
LAUNCH_POLICY = "ine_ec2404_listing_limit_research_v1"
LIMIT_ORDER_POLICIES = frozenset((POLICY, LAUNCH_POLICY))
_LAUNCH_START, _LAUNCH_END = date(2023, 8, 18), date(2023, 9, 26)
# Every weekday in this closed interval is present in the reviewed INE archive.
_LAUNCH_DATES = (_LAUNCH_START + timedelta(days=offset) for offset in range((_LAUNCH_END - _LAUNCH_START).days + 1))
LAUNCH_ORDER_DAYS = frozenset(day for day in _LAUNCH_DATES if day.weekday() < 5)
_LAUNCH_FEE_CHANGE = date(2023, 9, 11)
_LAUNCH_MINIMUM = 1
_LAUNCH_MAXIMUM = 500
_LAUNCH_DAILY_OPEN_LIMIT = 1000
_SESSIONS = (75, 60, 90)
_PERIODS = {"5m": 5, "15m": 15, "30m": 30, "60m": 60}
_LAUNCH_PERIODS = frozenset(("15m", "30m", "60m"))
_LAUNCH_SETTLEMENTS_SHA256 = "69eb041d8dab18c9372a8e702c75a62fa538e89bdd870bf141560912559ca85e"
LAUNCH_EXECUTION_EVIDENCE = (
    "https://www.ine.cn/news/notice/130243.html",
    "https://www.ine.com.cn/index/othercontents/2023_EC/EC-FJ3.pdf#page=3",
    "https://www.shfe.com.cn/content/2023_EC/QA_EC.pdf#page=39",
    "https://xdsfutures.com.cn/company-news-details.aspx?category=18&id=899",
    "https://www.xdsfutures.com.cn/company-news-details.aspx?category=18&id=916",
    *(f"https://www.ine.com.cn/data/busiparamdata/future/Settlement{day:%Y%m%d}.dat" for day in sorted(LAUNCH_ORDER_DAYS)),
)
# Digest of sorted "YYYY-MM-DD sha256\n" records from the exchange settlement originals.
LAUNCH_ORDER_EVIDENCE_SHA256 = digest({"settlements": _LAUNCH_SETTLEMENTS_SHA256, "notices": LAUNCH_EXECUTION_EVIDENCE})
_COST_FIELDS = ("open_commission", "close_commission", "close_commission_today", "long_margin_ratio", "short_margin_ratio")
_COST_VALUES = tuple(map(Decimal, (".0006", ".0006", ".0012", ".22", ".22")))
ORIGINALS = {
    FRIDAY.isoformat(): "382531f60f989323271b891afb87af8fb2e735fd8dea99e34f1bbf7159f71dcd",
    MONDAY.isoformat(): "baed5fa43115cd59b7886fc3703c7ae557715b12fada055eabf3df0725a5a5cd",
}
# Raw bundle values (settlement, previous settlement, close, upper, lower).
_BUNDLE = {
    FRIDAY: tuple(map(Decimal, ("2355.0", "2290.8", "2376.0", "2748.9", "1832.6"))),
    MONDAY: tuple(map(Decimal, ("2444.5", "2355.0", "2424.5", "2826.0", "1884.0"))),
}
_LIMITS = {
    date(2026, 5, 6): (Decimal("2731.9"), Decimal("1821.2")),
    date(2026, 5, 7): (Decimal("2800.4"), Decimal("1866.9")),
    **{day: row[-2:] for day, row in _BUNDLE.items()},
}


@dataclass(frozen=True, slots=True)
class SettlementBridge:
    policy: str
    observed: dict[date, tuple[Decimal, ...]]
    friday_settlement: Decimal
    monday_margin_reference: Decimal


# The official daily files contain both contracts. Order admission remains separate.
_BRIDGES = {
    CONTRACT: SettlementBridge(POLICY, _BUNDLE, Decimal("2355.1"), Decimal("2355.0")),
    "EC2607": SettlementBridge(
        "ine_ec2607_tick_transition_marks_v1",
        {
            FRIDAY: tuple(map(Decimal, ("2593.5", "2549.3", "2618.5", "3059.1", "2039.4"))),
            MONDAY: tuple(map(Decimal, ("2679.5", "2593.5", "2671.5", "3112.0", "2074.5"))),
        },
        Decimal("2593.3"),
        Decimal("2593.5"),
    ),
}


class TransitionBlocked(BacktestError):
    def __init__(self, trading_day: date):
        super().__init__(ERROR)
        self.trading_day = trading_day


def project_day(contract: str, fact):
    """Verify the stored quotation facts before projecting the economic settlement."""
    if contract == CONTRACT and fact.day in ORDER_DAYS:
        if (fact.limit_up, fact.limit_down) != _LIMITS[fact.day]:
            raise TransitionBlocked(fact.day)
    if fact.day not in DAYS:
        return fact
    observed = (fact.settlement, fact.previous_settlement, fact.last_close, fact.limit_up, fact.limit_down)
    bridge = _BRIDGES.get(contract)
    if bridge is None or observed != bridge.observed[fact.day]:
        raise TransitionBlocked(fact.day)
    if fact.day == FRIDAY:
        return replace(fact, settlement=bridge.friday_settlement)
    return replace(fact, previous_settlement=bridge.friday_settlement,
                   intraday_margin_reference=bridge.monday_margin_reference)


def identity(contract, day):
    bridge = _BRIDGES.get(contract)
    if bridge is None or day not in DAYS:
        return None
    return {"policy": bridge.policy, "notice": NOTICE, "day": day.isoformat(),
            "official_daily_sha256": ORIGINALS[day.isoformat()],
            "observed_and_economic_values_sha256": digest(
                [tuple(map(str, bridge.observed[day])), str(bridge.friday_settlement), str(bridge.monday_margin_reference)]
            )}


def position_margin_value(reference, latest, old_quantity, today_quantity, multiplier):
    return (old_quantity * reference + today_quantity * latest) * multiplier


def check_limit_order_terms(days, rows, settlement, signal_frequency):
    # One opening per completed bucket, including the final short bucket of
    # each continuous session. Allow one submission and up to three reportable
    # cancellation actions per minute; every possible path stays in the free tier.
    if not set(days) <= ORDER_DAYS or signal_frequency not in _PERIODS:
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    maximum_opens = _maximum_daily_opens(signal_frequency)
    if maximum_opens > 50 or any(
        Decimal(row["min_order_quantity"]) != 1 or Decimal(row["max_order_quantity"]) != 50
        for row in rows.values()
    ):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    if 4 * sum(_SESSIONS) > 4000:
        raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
    if any(
        row["commission_type"] != "by_money"
        or tuple(Decimal(row[key]) for key in _COST_FIELDS) != _COST_VALUES
        or tuple(Decimal(settlement[day][key]) for key in _COST_FIELDS[-2:]) != _COST_VALUES[-2:]
        for day, row in rows.items()
    ):
        raise BacktestError("PLUS_HISTORICAL_COST_CONFLICT")


def _maximum_daily_opens(signal_frequency):
    period = _PERIODS[signal_frequency]
    return sum((minutes + period - 1) // period for minutes in _SESSIONS)


def check_launch_order_terms(days, rows, settlement, signal_frequency):
    if (not days or not set(days) <= LAUNCH_ORDER_DAYS or signal_frequency not in _LAUNCH_PERIODS
            or _LAUNCH_MINIMUM > _LAUNCH_MAXIMUM
            or _LAUNCH_MINIMUM * _maximum_daily_opens(signal_frequency) > _LAUNCH_DAILY_OPEN_LIMIT):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    if 4 * sum(_SESSIONS) > 4000:
        raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
    margin = Decimal(".12")
    for day in days:
        row = rows[day]
        fee = Decimal(".00001" if day < _LAUNCH_FEE_CHANGE else ".00005")
        close_today = Decimal(0) if day < _LAUNCH_FEE_CHANGE else fee
        if (Decimal(row["min_order_quantity"]) != _LAUNCH_MINIMUM or row["max_order_quantity"] is not None):
            raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
        if (row["commission_type"] != "by_money"
                or tuple(Decimal(row[key]) for key in _COST_FIELDS) != (fee, fee, close_today, margin, margin)
                or tuple(Decimal(settlement[day][key]) for key in _COST_FIELDS[-2:]) != (margin, margin)):
            raise BacktestError("PLUS_HISTORICAL_COST_CONFLICT")


def limit_price(day, fact, *, buy, policy=POLICY):
    eligible = {POLICY: ORDER_DAYS, LAUNCH_POLICY: LAUNCH_ORDER_DAYS}.get(policy, ())
    if day not in eligible or fact.day != day:
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    return fact.limit_up if buy else fact.limit_down


class NativeTransition:
    """Separate the carry reference from Plus's valuation and order freeze prices."""

    def __init__(self, env, contract, facts):
        self._settling = None
        self.contract = contract
        account = env.get_account(contract)
        if any(p.quantity for p in account.get_positions()):
            raise BacktestError(ERROR)
        self._install_prices(env.data_proxy, contract, facts)
        if MONDAY in facts:
            self._install_margin(account, env, facts[MONDAY].intraday_margin_reference)

    @staticmethod
    def _install_prices(proxy, contract, facts):
        native_settlement = proxy.get_settle_price
        native_previous = proxy.get_prev_settlement

        def settlement(code, at):
            day = at.date() if isinstance(at, datetime) else at
            if code == contract and day in facts:
                return float(facts[day].settlement)
            return native_settlement(code, at)

        def previous(code, at):
            day = at.date() if isinstance(at, datetime) else at
            if code == contract and day in facts:
                return float(facts[day].previous_settlement)
            return native_previous(code, at)

        proxy.get_settle_price = settlement
        proxy.get_prev_settlement = previous

    def _install_margin(self, account, env, reference):
        from rqalpha.mod.rqalpha_mod_sys_accounts.position_model import FuturePosition

        old_factory = account._init_position
        transition = self

        class CarriedMarginPosition(FuturePosition):
            # Preserve the SDK's shared registry. This class is account-local.
            __instrument_types__ = ()

            @property
            def margin(self):
                day = env.trading_dt.date()
                if day != MONDAY or transition._settling == day or not self.old_quantity:
                    return super().margin
                value = position_margin_value(
                    float(reference), self.last_price, self.old_quantity, self.today_quantity, self.contract_multiplier,
                )
                return value * self.margin_rate

        def make_position(code, direction, quantity, price=None):
            if code == self.contract:
                return CarriedMarginPosition(code, direction, quantity, price)
            return old_factory(code, direction, quantity, price)

        account._init_position = make_position

    def begin_settlement(self, day):
        self._settling = day


def bind_native_transition(env, contract, days):
    facts = {day: fact for day, fact in days.items() if identity(contract, day) is not None}
    return NativeTransition(env, contract, facts) if facts else None
