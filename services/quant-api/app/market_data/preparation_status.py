"""Bounded projection of the coordinator's most recent authority pass."""

from datetime import date, datetime
import re

from app.market_data.contract_preparation import FREQUENCIES, STATES

LIMIT = 64
FIELDS = ("status", "reason", "stage", "missing_months", "missing_bars", "retry_at", "validated_at",
          "inspection_error", "checked_at", "plan_sha256", "attempts")


def current_rows(current, state):
    rows = []
    for demand, previous in current:
        record = state["requests"].get(demand.key, {})
        units = {}
        for frequency in demand.frequencies:
            source = record.get("units", {}).get(frequency, {"status": "PENDING"})
            unit = {k: source[k] for k in FIELDS if k in source}
            if unit["status"] == "READY":
                unit.pop("missing_months", None)
                unit.pop("missing_bars", None)
            recovery = source.get("reconciliation")
            if recovery:
                unit["recovered_at"] = recovery["at"]
                if recovery.get("receipt_sha256"):
                    unit["receipt_sha256"] = recovery["receipt_sha256"]
            units[frequency] = unit
        rows.append(dict(product=demand.product, contract=demand.contract, previous=previous,
                         trading_day=demand.trading_day.isoformat(), through=demand.through.isoformat(), units=units))
    return rows


def public_rows(rows):
    """Project only known fields; an invalid cache is not evidence of readiness."""
    def require(condition):
        if not condition:
            raise ValueError("CONTRACT_PREPARATION_STATUS_INVALID")

    require(isinstance(rows, list) and len(rows) <= LIMIT)
    seen = set()
    result = []
    for row in rows:
        require(isinstance(row, dict))
        product = row["product"]
        require(re.fullmatch("[a-z]{1,4}", product) and product not in seen)
        seen.add(product)
        pattern = product.upper() + "[0-9]{3,4}"
        require(re.fullmatch(pattern, row["contract"]) and (
            row["previous"] is None or re.fullmatch(pattern, row["previous"])))
        require(date.fromisoformat(row["through"]) < date.fromisoformat(row["trading_day"]))
        require(isinstance(row["units"], dict) and set(row["units"]) == set(FREQUENCIES))
        units = {}
        for freq, unit in row["units"].items():
            require(isinstance(unit, dict) and unit["status"] in STATES)
            require(unit["status"] != "READY" or "validated_at" in unit)
            projected = {"status": unit["status"]}
            for key in ("reason", "stage", "inspection_error"):
                if key in unit:
                    require(re.fullmatch("[A-Z][A-Z0-9_]{1,99}", unit[key]))
                    projected[key] = unit[key]
            for key in ("retry_at", "validated_at", "checked_at", "recovered_at"):
                if key in unit:
                    require(datetime.fromisoformat(unit[key]).utcoffset() is not None)
                    projected[key] = unit[key]
            for key in ("receipt_sha256", "plan_sha256"):
                if key in unit:
                    require(re.fullmatch("[a-f0-9]{64}", unit[key]))
                    projected[key] = unit[key]
            for key in ("missing_bars", "attempts"):
                if key in unit:
                    require(type(unit[key]) is int and 0 <= unit[key] <= 100_000_000)
                    projected[key] = unit[key]
            if "missing_months" in unit:
                months = unit["missing_months"]
                require(isinstance(months, list) and len(months) <= 360
                        and all(re.fullmatch(r"[0-9]{4}-(0[1-9]|1[012])", m) for m in months))
                projected["missing_months"] = months
            units[freq] = projected
        result.append({k: row[k] for k in ("product", "previous", "contract", "through", "trading_day")}
                      | {"units": units})
    return result


def summarize(rows):
    days = {r["trading_day"] for r in rows}
    ready = changed = failed = pending = 0
    for row in rows:
        changed += int(row["previous"] is not None and row["contract"] != row["previous"])
        states = {item["status"] for item in row["units"].values()}
        if states == {"READY"}:
            ready += 1
        elif states & {"READBACK_REQUIRED", "BUDGET_EXCEEDED", "ADMISSION_TIME_EXCEEDED"}:
            failed += 1
        else:
            pending += 1
    return {"trading_day": next(iter(days)) if len(days) == 1 else None, "confirmed": len(rows),
            "changed": changed, "ready": ready, "blocked": failed, "pending": pending}
