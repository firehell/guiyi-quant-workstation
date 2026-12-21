"""Native Plus adapter for fixed MA, P and AG option buyer fills. Called by oeb_plus."""

from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import io
import pickle

import rqalpha_plus
from rqalpha.const import (
    INSTRUMENT_TYPE,
    SIDE,
    POSITION_EFFECT,
    POSITION_DIRECTION,
    MATCHING_TYPE,
    RUN_TYPE,
)
from rqalpha.core.events import EVENT, Event
from rqalpha.environment import Environment
from rqalpha.interface import TransactionCost
from rqalpha.model.order import Order, LimitOrder
from rqalpha.model.tick import TickObject
from rqalpha.portfolio.account import Account
from rqalpha.utils import RqAttrDict
from rqalpha.utils.config import default_config
from rqalpha_mod_option.data import Instrument
from rqalpha_mod_option.matcher import OptionCounterPartyMatcher
from rqalpha_mod_option.position import OptionPosition
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_reconcile import raw_money


class Metadata(pickle.Unpickler):
    def find_class(self, *args):
        raise ValueError("OPTION_METADATA_CLASS")

    def persistent_load(self, *args):
        raise ValueError("OPTION_METADATA_LINK")


def instruments(bundle, symbols):
    # Match the reviewed workstation bundle before decoding any metadata.
    files = {
        "instruments.pk": "26e38a16b589519f1fc5474d111f83db4eb8e09feacf7a39fa904708a939349b",
        "option_instruments.pkl": "2f62c51568dbb9d92e2ce399d8fd0d0641462e013916eef1644193da48e1edaf",
    }
    if not __debug__ or rqalpha_plus.__version__ != "4.5.0":
        raise ValueError("OPTION_PLUS_VERSION")
    result = {}
    with bundle_access(bundle):
        for name, pin in files.items():
            path = bundle / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("OPTION_METADATA_PATH")
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != pin:
                raise ValueError("OPTION_METADATA_CHANGED")
            for row in Metadata(io.BytesIO(raw)).load():
                symbol = row["order_book_id"]
                if symbol in symbols:
                    if symbol in result:
                        raise ValueError("OPTION_METADATA_DUPLICATE")
                    result[symbol] = row
    if result.keys() != symbols:
        raise ValueError("OPTION_METADATA_MISSING")
    return result


class Facts:
    def __init__(self, meta, x):
        Environment.get_instance().set_data_proxy(self)
        self.x = x
        self.u = Instrument(meta[x["u"]])
        self.c = x["option"]
        self.ins = Instrument(meta[self.c])
        if (
            self.ins.type != INSTRUMENT_TYPE.OPTION
            or self.ins.contract_multiplier != int(x["mult"])
            or self.ins.underlying_order_book_id != x["u"]
        ):
            raise ValueError("OPTION_METADATA_CONTRACT")

    def get_active_instrument(self, c, d):
        assert self.ins.listed_date.date() <= d.date() <= self.ins.de_listed_date.date()
        return self.instrument_not_none(c)

    def instrument_not_none(self, c):
        if c == self.x["u"]:
            return self.u
        assert c == self.c
        return self.ins

    instrument = instrument_not_none
    instruments = instrument_not_none

    def get_instrument_history(self, c, d):
        return [self.instrument_not_none(c)]

    def get_tick_size(self, c):
        assert c == self.c
        return 0.5

    def get_last_price(self, c):
        assert c == self.c
        return float(self.cur["bid"])

    def get_limit_up(self, c):
        return float(self.cur["up"])

    def get_limit_down(self, c):
        return float(self.cur["down"])

    def get_next_trading_date(self, at):
        ds = sorted(self.marks) + [self.x["last"]]
        return datetime.fromisoformat(ds[ds.index(str(at)[:10]) + 1])

    def get_previous_trading_date(self, at):
        return datetime.fromisoformat(self.cur["session_prev"])

    def get_settle_price(self, c, d):
        return float(self.marks[str(d)[:10]])

    get_settlement = get_settle_price

    def get_prev_settlement(self, c, d):
        return float(self.cur["prev"])

    def calc(self, args):
        p = self.x["p"]
        charge = 2.0 if p == "ag" else 0.5
        if (
            p != "p"
            and args.position_effect != POSITION_EFFECT.OPEN
            and args.close_today_quantity
        ):
            charge = 0.0
        return TransactionCost(charge * args.quantity, 0.0, 0.0)


def execute(meta, case):
    x = case["x"]
    c = x["option"]
    cfg = RqAttrDict(default_config())
    cfg.base.run_type = RUN_TYPE.BACKTEST
    cfg.base.start_date = date.fromisoformat(x["day"])
    cfg.base.end_date = date.fromisoformat(x["last"])
    cfg.base.frequency = "tick"
    cfg.base.accounts = {"FUTURE": 1000000.0}
    cfg.base.auto_update_bundle = cfg.base.persist = False
    cfg.base.rqdatac_uri = "disabled"
    cfg.mod.sys_simulation.update(
        dict(
            matching_type=MATCHING_TYPE.COUNTERPARTY_OFFER,
            price_limit=True,
            liquidity_limit=True,
            volume_limit=False,
            slippage_model="PriceRatioSlippage",
            slippage=0,
            volume_percent=1.0,
            inactive_limit=False,
        )
    )
    # Only historical quoted ticks are passed to the native counterparty matcher.
    env = Environment(cfg, False)
    facts = Facts(meta, x)
    facts.cur = case["buy"]
    facts.marks = case["marks"]
    env.set_data_proxy(facts)
    env.set_price_board(facts)
    env.set_transaction_cost_decider(INSTRUMENT_TYPE.OPTION, facts)
    matcher = OptionCounterPartyMatcher(env, cfg.mod.sys_simulation)
    cash = D(1000000)
    fills = []

    def on_trade(event):
        tr = event.trade
        assert event.account is acc
        acc.apply_trade(tr, event.order)
        fills.append(
            dict(
                id=str(tr.exec_id),
                at=str(tr.datetime),
                contract=tr.order_book_id,
                side=tr.side.name,
                qty=int(tr.last_quantity),
                price=str(tr.last_price),
                fee=str(tr.transaction_cost),
                cash=str(acc.cash),
            )
        )

    env.event_bus.add_listener(EVENT.TRADE, on_trade)

    def stamp(t, day):
        env.update_time(t, datetime.combine(date.fromisoformat(day), t.time()))

    acc = pos = prevday = order = None
    left = 0
    old = None
    ordered = 0
    for i, r in enumerate([case["buy"]] + case["sells"]):
        qty = r["qty"] if i else case["qty"]
        assert 0 < qty <= r["bv" if i else "av"]
        facts.cur = r
        assert r["status"] == "OK"
        tm = datetime.fromisoformat(r["at"]).replace(tzinfo=None)
        now = datetime.fromisoformat(r["order"] if i else x["entry"]).replace(
            tzinfo=None
        )
        day = r["day"] if i else x["day"]
        if i and prevday != day:
            ds = sorted(case["marks"]) + [x["last"]]
            for sd, nxt in zip(ds, ds[1:]):
                if sd < prevday or sd >= day:
                    continue
                stamp(datetime.fromisoformat(sd + " 15:00:00"), sd)
                mark = float(case["marks"][sd])
                pos.update_last_price(mark)
                raw_money(
                    cash + left * D(str(mark)) * int(x["mult"]),
                    acc.total_value,
                    account=True,
                )
                pos.settlement(date.fromisoformat(sd))
                facts.cur = dict(facts.cur, session_prev=sd, prev=mark)
                pos.before_trading(date.fromisoformat(nxt))
        prevday = day
        assert (
            now < tm
            and (i > 0 or (tm - now).total_seconds() <= 60)
            and abs((tm - now).total_seconds() - r["delay"]) < 0.000001
        )
        if now != old:
            stamp(now, day)
        if not i:
            acc = Account("FUTURE", float(cash), {}, 0.0, env)
        side = SIDE.SELL if i else SIDE.BUY
        effect = POSITION_EFFECT.CLOSE if i else POSITION_EFFECT.OPEN
        if now != old:
            ordered = left if i else case["qty"]
            order = Order.__from_create__(
                c, ordered, side, LimitOrder(float(r["down" if i else "up"])), effect
            )
            order.active()
            old = now
        stamp(tm, day)
        # Sells may be split. Only the allocated slice of this bid belongs
        # to the leg; using the full book would double count shared liquidity.
        tick = TickObject(
            facts.ins,
            dict(
                datetime=tm,
                asks=[r["ask"]],
                bids=[r["bid"]],
                ask_vols=[r["av"]],
                bid_vols=[qty if i else r["bv"]],
                limit_up=float(r["up"]),
                limit_down=float(r["down"]),
            ),
        )
        ev = Event(EVENT.TICK, tick=tick)
        matcher._pre_tick(ev)
        matcher.update(ev)
        matcher.match(acc, order, False)
        left += -qty if i else qty
        assert (
            fills[i]["qty"] == qty
            and order.filled_quantity == (ordered - left if i else qty)
            and len(fills) == i + 1
            and D(fills[i]["price"]) == D(r["px"])
        )
        pos = acc.get_position(c, POSITION_DIRECTION.LONG)
        assert isinstance(pos, OptionPosition) and pos.quantity == left
        cash += qty * D(r["px"]) * int(x["mult"]) * (1 if i else -1) - D(
            fills[i]["fee"]
        )
        raw_money(cash, acc.cash, account=True)
    assert left == 0
    raw_money(cash, acc.total_value, account=True)
    return dict(id=x["id"], level=x["level"], fills=fills, net=str(cash - D(1000000)))
