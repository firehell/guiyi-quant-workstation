from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from xml.etree.ElementTree import fromstring

import pytest
from scripts.research import s9d_native, s9d_terms


def test_legacy_fee_is_not_charged_twice():
    class PriceFill:
        def record_native_fill(self, event, *, execution_cost_per_lot=None):
            assert execution_cost_per_lot is None
            return dict(fee="3", price="6104")

    class LegacyBase(PriceFill):
        def record_native_fill(self, event):
            raise AssertionError(
                "Legacy price slippage cannot run the independent debit"
            )

    adapter = SimpleNamespace(
        Leg=LegacyBase, HTDYLeg=PriceFill, Shared=object, Sleeve=object
    )
    sleeve, _ = s9d_native.legacy_classes(adapter)
    leg = sleeve.leg_type()
    leg.config = SimpleNamespace(slippage_ticks=1)
    assert leg.record_native_fill(None) == dict(
        fee="3", price="6104", commission="3", execution_cost="0"
    )
    leg.config.slippage_ticks = 0
    with pytest.raises(ValueError):
        leg.record_native_fill(None)


def test_terms_cross_check_exchange_and_next_settlement(monkeypatch):
    node = fromstring("""
    <Contracts><Contract><CtrCd>UR703</CtrCd><YrCd>2027</YrCd><MnthCd>03</MnthCd>
    <PrdCd>UR</PrdCd><ExchCd>XZCE</ExchCd><PrdTp>期货</PrdTp>
    <MaxOrdSz>限价指令1000手|市价指令200手</MaxOrdSz><TradingLimit/></Contract></Contracts>""")
    table = {
        "UR703": {
            "交易限额": "",
            "当日结算价": "1,800.00",
            "交易保证金率(%)": "8",
            "交易手续费": "1",
            "日内平今仓交易手续费": "1",
            "手续费收取方式": "比例值",
        }
    }
    monkeypatch.setattr(
        s9d_terms, "exchange", lambda d: (table, node, "a" * 64, "b" * 64)
    )
    rates = dict(
        commission_type="by_money",
        open_commission="0.0001",
        close_commission="0.0001",
        close_commission_today="0.0001",
    )
    args = (date(2026, 12, 18), "UR2703", rates, D(1800))
    successor = dict(long_margin_ratio="0.08")
    assert s9d_terms.proof(*args, successor)["clearing_limit"] == ""
    with pytest.raises(ValueError, match="CZCE_SETTLEMENT"):
        s9d_terms.proof(*args, dict(long_margin_ratio="0.09"))
    rates["open_commission"] = "0.00011"
    with pytest.raises(ValueError, match="CZCE_COST"):
        s9d_terms.proof(*args, successor)
