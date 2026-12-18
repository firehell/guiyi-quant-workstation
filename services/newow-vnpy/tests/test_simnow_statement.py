from datetime import date
from decimal import Decimal
import json
from queue import Queue
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from app.simulation_center.readback import ReadbackError
from guiyi_quant.simnow_execution.credentials import fingerprint_for
from guiyi_quant.subing_decision import _digest
from simnow_statement import StatementReader, normalize_statement, verify_statement

DAY = date(2026, 12, 17)
USER = "013579"
ACCOUNT = _digest(fingerprint_for(USER))
BALANCE = Decimal("100000.00")
TEXT = f"""
SimNow社区系统                  制表时间 Creation Date: 20261217
交易结算单(盯市) Settlement Statement(MTM)
客户号 Client ID: {USER}  客户名称 Client Name: 仅测试   日期 Date: 20261217
资金状况 币种：人民币 Account Summary Currency: CNY
-------------------------------------------------------------------
期初结存 Balance b/f: 100000.00        基础保证金 Initial Margin: 0.00
出入金 Deposit/Withdrawal: 0.00        期末结存 Balance c/f: 100000.00
平仓盈亏 Realized P/L: 0.00            质押金额 Pledge Amount: 0.00
持仓盯市盈亏 MTM P/L: 0.00             客户权益 Client Equity: 100000.00
期权执行盈亏 Exercise P/L: 0.00        货币质押保证金占用 FX Pledge Occ.: 0.00
手续费 Commission: 0.00               保证金占用 Margin Occupied: 0.00
行权手续费 Exercise Fee: 0.00          交割保证金 Delivery Margin: 0.00
交割手续费 Delivery Fee: 0.00          多头期权市值 Market value(long): 0.00
货币质入 New FX Pledge: 0.00           空头期权市值 Market value(short): 0.00
货币质出 FX Redemption: 0.00           市值权益 Market value(equity): 100000.00
质押变化金额 Chg in Pledge Amt: 0.00    可用资金 Fund Avail.: 100000.00
权利金收入 Premium received: 0.00      风险度 Risk Degree: 0.00%
权利金支出 Premium paid: 0.00          应追加资金 Margin Call: 0.00
货币质押变化金额 Chg in FX Pledge: 0.00
-------------------------------------------------------------------
"""


def rows(text=TEXT):
    return [dict(TradingDay="20261217", SettlementID=1, BrokerID="9999", InvestorID=USER,
                 AccountID=USER, CurrencyID="CNY", SequenceNo=i + 1, Content=text[start:start + 257])
            for i, start in enumerate(range(0, len(text), 257))]


def test_only_normalized_statement_is_replayable():
    proof = normalize_statement(rows(), DAY, USER)
    wire = json.dumps(proof, ensure_ascii=False)
    assert USER not in wire and "仅测试" not in wire and "Content" not in wire
    verify_statement(json.loads(wire), DAY.isoformat(), ACCOUNT, BALANCE)
    for day, key, balance in [
        ("2026-12-16", ACCOUNT, BALANCE), (str(DAY), "b" * 64, BALANCE), (str(DAY), ACCOUNT, BALANCE + 1),
    ]:
        with pytest.raises(ValueError, match="SIMNOW_STATEMENT_UNPROVEN"):
            verify_statement(proof, day, key, balance)
    for faulty in [
        dict(proof, trading_day="2026-12-16"), dict(proof, content_sha256="a" * 64),
        dict(proof, private="unexpected"), dict(proof, detail_sections=["交易"]),
        dict(proof, funds=dict(proof["funds"], 手续费="1.00")), None, {},
    ]:
        with pytest.raises(ValueError, match="SIMNOW_STATEMENT_UNPROVEN"):
            verify_statement(faulty, str(DAY), ACCOUNT, BALANCE)
    # A valid checksum cannot turn an active statement into an inactive one.
    for label in proof["funds"]:
        changed = {k: v for k, v in proof.items() if k != "digest"}
        changed["funds"] = {**proof["funds"], label: "1.00"}
        changed["digest"] = _digest(changed)
        with pytest.raises(ValueError, match="SIMNOW_STATEMENT_UNPROVEN"):
            verify_statement(changed, str(DAY), ACCOUNT, BALANCE)


@pytest.mark.parametrize("change", [
    {"BrokerID": "0000"}, {"InvestorID": "0000"}, {"AccountID": ""}, {"CurrencyID": "USD"},
    {"SequenceNo": 1}, {"SequenceNo": 3}, {"SequenceNo": True}, {"SettlementID": 2},
    {"TradingDay": "20261218"}, {"Content": ""}, {"Content": None},
])
def test_every_fragment_requires_exact_identity_and_sequence(change):
    parts = rows()
    parts[1].update(change)
    with pytest.raises(ReadbackError, match="^SIMNOW_STATEMENT_UNPROVEN$"):
        normalize_statement(parts, DAY, USER)


@pytest.mark.parametrize("text", [
    TEXT.replace("Creation Date: 20261217", "Creation Date: 20261301"),
    TEXT.replace("0.00", "0. 00"),
    TEXT.replace(USER, "123"), TEXT.replace("20261217", "20261216"), TEXT.replace("CNY", "USD"),
    TEXT.replace("人民币", "美元"), TEXT.replace("Commission: 0.00", "Commission: 1.00"),
    TEXT.replace("Balance c/f: 100000.00", "Balance c/f: 100000.01"),
    TEXT.replace("Deposit/Withdrawal: 0.00", "Deposit/Withdrawal: -1.00"),
    TEXT.replace("Margin Occupied: 0.00", "Margin Occupied: 0.001"),
    TEXT.replace("Margin Occupied: 0.00", "Margin Occupied: 0 0.00"),
    TEXT.replace("Fee: 0.00", "Fee: NaN"), TEXT.replace("手续费 Commission: 0.00", ""),
    TEXT.replace("MTM P/L: 0.00", "MTM P/L: -0.01"), TEXT[:-100], TEXT[10:],
    TEXT + "成交记录 Transaction Record", TEXT + "持仓合约 Positions Detail", TEXT + "出入金明细",
    TEXT + "手续费 Commission: 0.00", TEXT + TEXT, TEXT + "\ufffd",
])
def test_full_document_must_be_inactive_and_unambiguous(text):
    with pytest.raises(ReadbackError, match="^SIMNOW_STATEMENT_UNPROVEN$"):
        normalize_statement(rows(text), DAY, USER)


@pytest.mark.parametrize("fault", ["error", "missing_last", "duplicate_last", "stop", "rejected", "exception"])
def test_private_callback_fails_closed_and_discards_late_rows(fault):
    reader, stop = StatementReader(), Event()
    def send(request, reqid):
        if fault == "exception":
            raise RuntimeError(USER)
        if fault == "rejected":
            return -2
        if fault == "stop":
            stop.set()
        for i, row in enumerate(rows()):
            last = i == len(rows()) - 1 and fault != "missing_last"
            reader.reply(row, {"ErrorID": 1, "ErrorMsg": USER} if fault == "error" else {}, reqid, last)
        if fault == "duplicate_last":
            reader.reply(row, {}, reqid, True)
        return 0
    td = SimpleNamespace(reqid=0, userid=USER, brokerid="9999", reqQrySettlementInfo=send)
    with pytest.raises(ReadbackError, match="^SIMNOW_STATEMENT_UNPROVEN$"):
        reader.query(td, DAY, stop, 0.05)
    assert not reader.reply(rows()[0], {}, 1, True)
    assert not reader.rows and reader.pending is None


def test_competing_query_cannot_steal_or_replace_private_buffer():
    reader, stop = StatementReader(), Event()
    def send(request, reqid):
        with pytest.raises(ReadbackError):
            reader.query(td, DAY, stop, 0.1)
        parts = rows()
        for i, row in enumerate(parts):
            reader.reply(row, {}, reqid, i == len(parts) - 1)
        return 0
    td = SimpleNamespace(reqid=0, userid=USER, brokerid="9999", reqQrySettlementInfo=send)
    verify_statement(reader.query(td, DAY, stop, 1), str(DAY), ACCOUNT, BALANCE)
    assert td.reqid == 1 and reader.pending is None and not reader.rows


def test_gateway_callback_is_read_only_and_fenced(tmp_path):
    pytest.importorskip("vnpy_ctp")
    from simulation_observer import build_gateway, claim_workdir
    messages = Queue()
    workdir = tmp_path.resolve()
    workdir.chmod(0o700)
    with claim_workdir(workdir, "isolated-a"):
        engine, gateway = build_gateway(messages, Event(), subing_contract="JM2705")
        td = gateway.td_api
        try:
            td.brokerid, td.userid, td.reqid = "9999", USER, 1
            td.login_status = td.front_open = True
            gateway.pilot_day = "2026-12-18"
            td.reqSettlementInfoConfirm = lambda *a: pytest.fail("unexpected confirmation")
            def send(request, reqid):
                assert request == dict(BrokerID="9999", InvestorID=USER, AccountID=USER,
                                       CurrencyID="CNY", TradingDay="20261217")
                td.onRspQrySettlementInfo({}, {"ErrorID": 1}, reqid - 1, True)
                def deliver():
                    parts = rows()
                    for i, row in enumerate(parts):
                        td.onRspQrySettlementInfo(row, {}, reqid, i == len(parts) - 1)
                thread = Thread(target=deliver)
                thread.start()
                thread.join(timeout=1)
                assert not thread.is_alive()
                return 0
            td.reqQrySettlementInfo = send
            verify_statement(gateway.previous_statement(DAY, Event()), str(DAY), ACCOUNT, BALANCE)
            assert not gateway.settled and messages.empty() and td.reqid == 2
            with pytest.raises(ReadbackError):
                gateway.previous_statement(date(2026, 12, 18), Event())
            def fail(request, reqid):
                td.onRspError({"ErrorID": 2, "ErrorMsg": USER}, reqid, True)
                return 0
            td.reqQrySettlementInfo = fail
            with pytest.raises(ReadbackError, match="STATEMENT_UNPROVEN"):
                gateway.previous_statement(DAY, Event())
            def change(request, reqid):
                td.onRtnTrade({})
                return send(request, reqid)
            td.reqQrySettlementInfo = change
            with pytest.raises(ReadbackError, match="NATIVE_FENCE_CHANGED"):
                gateway.previous_statement(DAY, Event())
            assert messages.get(timeout=2) == ("changed",)
        finally:
            engine.close()
