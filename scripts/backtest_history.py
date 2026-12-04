"""Dispatch or extend one fixed historical member through the local Backtest Center."""

import argparse
from datetime import date
from hashlib import sha256
import json
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


PREFIX_FAILURES = {
    "BACKTEST_CHECKPOINT_INVALID", "BACKTEST_CHECKPOINT_UNAUTHENTICATED", "BACKTEST_CHECKPOINT_VERSION_CHANGED",
    "BACKTEST_EXTENSION_SELECTION_CHANGED",
    "BACKTEST_INCREMENTAL_ENGINE_STATE_INVALID", "BACKTEST_INCREMENTAL_PREFIX_CHANGED",
    "BACKTEST_CHECKPOINT_UNAVAILABLE", "BACKTEST_EXTENSION_SOURCE_UNAVAILABLE", "BACKTEST_ROLLOVER_EXTENSION_UNAVAILABLE",
}
INTERRUPTED = {"BACKTEST_INTERRUPTED_BEFORE_PUBLICATION", "PLUS_PROCESS_EXITED_WITHOUT_RESULT"}
TIMELINE_VERSION = "plus_settled_physical_timeline_v1"


class Rejected(Exception):
    def __init__(self, diagnostic):
        super().__init__(diagnostic["code"])
        self.diagnostic = diagnostic


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_api(url):
    target = urlsplit(url)
    if (target.scheme != "http" or target.hostname != "127.0.0.1" or target.port is None
            or target.netloc != f"127.0.0.1:{target.port}" or target.path not in ("", "/")
            or target.query or target.fragment):
        raise ValueError("Use a local HTTP workstation origin with an explicit port")
    origin = f"http://{target.netloc}"
    opener = build_opener(ProxyHandler({}), LocalOnly())

    def request(path, body=None):
        encoded = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json", "Origin": origin}
        req = Request(origin + "/api/v1/backtests" + path, data=encoded, headers=headers)
        try:
            with opener.open(req, timeout=300) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                detail = json.load(exc)["detail"]
            except (ValueError, KeyError, TypeError):
                detail = None
            raise Rejected(detail if isinstance(detail, dict) and "code" in detail
                           else {"code": f"BACKTEST_HTTP_{exc.code}"}) from None

    return request


def request_key(selection, preflight_id, source_id, retry=False):
    body = json.dumps([selection, preflight_id, source_id, retry], sort_keys=True, separators=(",", ":"))
    return "history-" + sha256(body.encode()).hexdigest()


def archived_candidates(request, selection):
    filters = {key: selection[key] for key in ("product", "strategy_id", "signal_frequency")}
    filters.update(status="SUCCEEDED", sample_type="historical", start=selection["start"], end=selection["end"], limit=100)
    offset, rows = 0, []
    while True:
        page = request("/runs?" + urlencode({**filters, "offset": offset}))
        for run in page["items"]:
            proof = (run["submission_identity"] or {}).get("selection_proof") or {}
            scope = proof.get("selection") or {}
            if all(scope.get(key) == selection[key] for key in ("product", "strategy_id", "signal_frequency", "start")):
                rows.append(run)
        offset += len(page["items"])
        if not page["items"] or offset >= page["total"]:
            return sorted(rows, key=lambda run: (run["config"]["end"], run["created_at"]), reverse=True)


def dispatch(request, selection, *, wait_seconds=900, pause=sleep):
    preflight = request("/preflight", selection)
    if preflight["status"] != "READY":
        raise Rejected(preflight["diagnostic"])
    frozen = preflight["preflight_id"]
    candidates = archived_candidates(request, selection)
    for run in candidates:
        proof = run["submission_identity"]["selection_proof"]
        if run["config"]["end"] == selection["end"] and proof.get("preflight_id") == frozen:
            return readback(request, run)

    prefixes = [run for run in candidates if run["can_extend"] and run["config"]["end"] < selection["end"]
                and run["snapshot"].get("continuation_policy") == TIMELINE_VERSION]
    rejected_prefixes = []
    for source in (*prefixes, None):
        source_id = source["run_id"] if source else None
        for retry in (False, True):
            key = request_key(selection, frozen, source_id, retry)
            try:
                if source_id is None:
                    accepted = request("/runs", {"selection": selection, "preflight_id": frozen, "request_key": key})
                else:
                    accepted = request(f"/runs/{source_id}/extend", {
                        "end": selection["end"], "preflight_id": frozen, "request_key": key,
                    })
            except Rejected as exc:
                if source is not None and exc.diagnostic["code"] in PREFIX_FAILURES:
                    rejected_prefixes.append({"run_id": source_id, "code": exc.diagnostic["code"]})
                    break
                raise
            deadline = monotonic() + wait_seconds
            run = request(f"/runs/{accepted['run_id']}")
            while run["status"] in ("QUEUED", "RUNNING", "CANCELING") and monotonic() < deadline:
                pause(1)
                run = request(f"/runs/{accepted['run_id']}")
            if run["status"] == "SUCCEEDED":
                return readback(request, run, rejected_prefixes)
            diagnosis = run["diagnostic"]
            if source is not None and diagnosis in PREFIX_FAILURES:
                rejected_prefixes.append({"run_id": source_id, "code": diagnosis})
                break
            if diagnosis not in INTERRUPTED or retry:
                raise Rejected({"code": diagnosis or "BACKTEST_HISTORY_WAIT_INCOMPLETE", "run_id": run["run_id"]})
    raise Rejected({"code": "BACKTEST_HISTORY_RUN_UNAVAILABLE"})


def readback(request, run, rejected_prefixes=None):
    run_id = run["run_id"]
    report = request(f"/runs/{run_id}/report")
    through = report["evaluation_trading_days"][-1]
    settlement = request(f"/runs/{run_id}/settlements/{through}")
    output = {"run_id": run_id, "source_run_id": run["source_run_id"], "through": through,
              "result_digest": run["result_digest"], "incremental": run["incremental"], "settlement": settlement}
    if rejected_prefixes:
        output["rejected_prefixes"] = rejected_prefixes
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product")
    parser.add_argument("strategy_id")
    parser.add_argument("signal_frequency", choices=("5m", "15m", "30m", "60m", "1d", "1w"))
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--origin", default="http://127.0.0.1:5175")
    args = parser.parse_args()
    selection = {"product": args.product.lower(), "strategy_id": args.strategy_id,
                 "signal_frequency": args.signal_frequency, "start": args.start.isoformat(), "end": args.end.isoformat()}
    try:
        output = dispatch(local_api(args.origin), selection)
    except Rejected as exc:
        print(json.dumps({"diagnostic": exc.diagnostic}, ensure_ascii=False))
        return 1
    except ValueError:
        print(json.dumps({"diagnostic": {"code": "BACKTEST_LOCAL_REQUEST_INVALID"}}))
        return 1
    except OSError:
        print(json.dumps({"diagnostic": {"code": "BACKTEST_LOCAL_API_UNREACHABLE"}}))
        return 1
    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
