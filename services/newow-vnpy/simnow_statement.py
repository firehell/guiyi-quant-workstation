"""Read-only CTP daily statement. Only a complete, inactive CNY MTM day is admissible."""

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import re
from threading import Event, Lock
from time import monotonic

from app.simulation_center.readback import ReadbackError
from guiyi_quant.simnow_execution.credentials import fingerprint_for
from guiyi_quant.subing_decision import _digest


_ERROR = "SIMNOW_STATEMENT_UNPROVEN"
_MAX_FRAGMENTS = 128
_BALANCES = {"期初结存", "期末结存", "客户权益", "市值权益", "可用资金"}
_ZERO = {
    "出入金", "平仓盈亏", "持仓盯市盈亏", "期权执行盈亏", "手续费", "行权手续费", "交割手续费",
    "货币质入", "货币质出", "质押变化金额", "权利金收入", "权利金支出", "货币质押变化金额",
    "基础保证金", "质押金额", "货币质押保证金占用", "保证金占用", "交割保证金",
    "多头期权市值", "空头期权市值", "风险度", "应追加资金",
}
_AMOUNT = re.compile(r"-?[0-9]{1,16}\.[0-9]{2}")
_ITEM = re.compile(r"([一-龥]+)[A-Za-z][A-Za-z./()]*:?(" + _AMOUNT.pattern + r")(%)?")
_HASH = re.compile(r"[a-f0-9]{64}")


def _funds(text, user, day):
    # The empty SimNow MTM report ends with the two-column funds table. Consume
    # the entire document: even a net-zero round trip adds a detail section.
    if "\ufffd" in text or "\x00" in text or re.search(r"(?:[0-9]\s+[.0-9]|[0-9]\.\s+[0-9])", text.partition("CNY")[2]):
        raise ValueError
    compact = re.sub(r"[ \t\r\n\u3000]", "", re.sub(r"(?m)^[ \t]*[-=]{3,}[ \t]*\r?$", "", text))
    compact = compact.translate(str.maketrans("（）：", "():"))
    header = re.match(
        r"SimNow社区系统制表时间CreationDate:([0-9]{8})([0-9]{2}:[0-9]{2}:[0-9]{2})?"
        r"交易结算单\(盯市\)SettlementStatement\(MTM\)"
        rf"客户号ClientID:{re.escape(user)}客户名称ClientName:[^:]{{0,100}}?"
        rf"日期Date:{day:%Y%m%d}资金状况币种:人民币AccountSummaryCurrency:CNY",
        compact,
    )
    if not header:
        raise ValueError
    if datetime.strptime(header[1], "%Y%m%d").date() < day:
        raise ValueError
    if header[2]:
        datetime.strptime(header[2], "%H:%M:%S")
    values = {}
    offset = header.end()
    while offset < len(compact):
        item = _ITEM.match(compact, offset)
        if not item:
            raise ValueError
        label, amount, percent = item.groups()
        if label == "质押金":
            label = "质押金额"
        if label in values or bool(percent) != (label == "风险度"):
            raise ValueError
        values[label] = amount
        offset = item.end()
    return values


def verify_statement(proof, day: str, account_key: str, balance: Decimal) -> None:
    """Recheck the normalized facts against the immutable account and ledger balance."""
    try:
        if (not isinstance(proof, dict) or set(proof) != {
                "schema", "trading_day", "account_key", "currency", "settlement_id",
                "fragments", "content_sha256", "balance", "funds", "detail_sections", "digest"}
                or proof["schema"] != "simnow_ctp_daily_mtm_v1"
                or date.fromisoformat(day).isoformat() != day or proof["trading_day"] != day
                or not _HASH.fullmatch(account_key) or proof["account_key"] != account_key
                or proof["currency"] != "CNY" or proof["detail_sections"] != []
                or type(proof["settlement_id"]) is not int or proof["settlement_id"] < 0
                or type(proof["fragments"]) is not int or not 1 <= proof["fragments"] <= _MAX_FRAGMENTS
                or not _HASH.fullmatch(proof["content_sha256"])
                or not isinstance(balance, Decimal) or not balance.is_finite() or balance <= 0
                or not isinstance(proof["funds"], dict) or set(proof["funds"]) != _BALANCES | _ZERO
                or proof["balance"] != proof["funds"]["期初结存"]
                or any(not _AMOUNT.fullmatch(value) or Decimal(value) != (balance if key in _BALANCES else 0)
                       for key, value in proof["funds"].items())
                or proof["digest"] != _digest({key: val for key, val in proof.items() if key != "digest"})):
            raise ValueError
    except (TypeError, ValueError, KeyError):
        raise ValueError(_ERROR) from None


def normalize_statement(rows, day: date, user: str) -> dict:
    """Validate native row identities before joining any private content."""
    try:
        account_key = _digest(fingerprint_for(user))
        if not 1 <= len(rows) <= _MAX_FRAGMENTS or type(day) is not date:
            raise ValueError
        first = rows[0]["SequenceNo"]
        settlement = rows[0]["SettlementID"]
        if first not in (0, 1):
            raise ValueError
        for seq, row in enumerate(rows, first):
            if (type(row["SequenceNo"]) is not int or row["SequenceNo"] != seq
                    or type(row["SettlementID"]) is not int or row["SettlementID"] != settlement
                    or row["BrokerID"] != "9999" or row["InvestorID"] != user or row["AccountID"] != user
                    or row["TradingDay"] != day.strftime("%Y%m%d") or row["CurrencyID"] != "CNY"
                    or not isinstance(row["Content"], str) or not 1 <= len(row["Content"]) <= 500):
                raise ValueError
        text = "".join(row["Content"] for row in rows)
        values = _funds(text, user, day)
        proof = dict(schema="simnow_ctp_daily_mtm_v1", account_key=account_key, trading_day=day.isoformat(),
                     settlement_id=settlement, currency="CNY", fragments=len(rows), detail_sections=[],
                     content_sha256=sha256(text.encode()).hexdigest(), funds=values, balance=values["期初结存"])
        proof["digest"] = _digest(proof)
        verify_statement(proof, day.isoformat(), account_key, Decimal(proof["balance"]))
        return proof
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ReadbackError(_ERROR) from None


class StatementReader:
    """One private response buffer. Never place settlement rows on the shared event bus."""

    def __init__(self):
        self.lock = Lock()
        self.pending = None

    def reply(self, data, error, reqid, last):
        with self.lock:
            if self.pending is None or type(reqid) is not int or reqid != self.pending:
                return False
            code = error.get("ErrorID") if isinstance(error, dict) and error else 0
            if (self.done.is_set() or type(last) is not bool or type(code) is not int or code != 0
                    or not isinstance(error, dict)
                    or not isinstance(data, dict) or not data or len(self.rows) >= _MAX_FRAGMENTS):
                self.failed = True
                self.done.set()
            else:
                self.rows.append(dict(data))
                if last:
                    self.done.set()
            return True

    def query(self, td, day, stop, timeout):
        with self.lock:
            if self.pending is not None or stop.is_set() or td.brokerid != "9999":
                raise ReadbackError(_ERROR)
            user = td.userid
            td.reqid += 1
            self.pending = td.reqid
            self.rows, self.failed, self.done = [], False, Event()
        try:
            deadline = monotonic() + timeout
            request = dict(BrokerID="9999", InvestorID=user, AccountID=user, CurrencyID="CNY",
                           TradingDay=day.strftime("%Y%m%d"))
            code = td.reqQrySettlementInfo(request, self.pending)
            if type(code) is not int or code != 0:
                raise ReadbackError(_ERROR)
            while not stop.is_set() and monotonic() < deadline:
                if self.done.wait(min(0.05, max(0, deadline - monotonic()))):
                    with self.lock:
                        if self.failed or stop.is_set() or monotonic() >= deadline:
                            break
                        return normalize_statement(self.rows, day, user)
        except Exception:
            raise ReadbackError(_ERROR) from None
        finally:
            with self.lock:
                self.pending = None
                self.rows.clear()
        raise ReadbackError(_ERROR)
