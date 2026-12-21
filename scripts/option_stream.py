"""Short, renewable option L1 leases owned by the existing OEB10 observer."""

from contextlib import closing
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from app.market_data.minute_rqdata_client import create_minute_client
from app.market_data.option_observation import TZ, check, itm, local
from app.market_data.option_stream import PROFILE, channels, decode, health, subscribe
from app.market_data.rqdata_adapter import RQDataClient
from app.private_settings import load_private_execution_settings
from scripts.option_forward import LOCK, ROOT, save, public_error, check_due

DIR = ROOT / "订阅"
TYPES = {"ma": "CP", "p": "C", "ag": "P"}


def read(path):
    check(path.resolve() == path and path.is_relative_to(DIR), "PATH")
    return json.loads(path.read_bytes()) if path.exists() else {}


def provider():
    cfg = load_private_execution_settings(
        Path.home() / "Library/Application Support/GuiyiQuant/project.env"
    )[0]
    client = RQDataClient(settings=cfg)
    quota = client.api.user.get_quota()
    limit, used = int(quota["bytes_limit"]), int(quota["bytes_used"])
    check(
        min(limit, used) >= 0 and (not limit or limit - used > 100 * 1024**2), "QUOTA"
    )
    return client


def lease(product, now, day, start, end, codes):
    channels(codes)
    check(
        product in TYPES
        and all(c.startswith(product.upper()) for c in codes)
        and start <= now < end,
        "LEASE",
    )
    folder = DIR / product
    req = dict(
        profile=PROFILE,
        lock=LOCK,
        day=day,
        start=start.isoformat(),
        end=end.isoformat(),
        until=min(end, now + timedelta(minutes=19)).isoformat(),
        symbols=sorted(codes),
    )
    save(folder / "request.json", req)
    status = read(folder / "status.json")
    state = health(status, datetime.now(TZ), day, codes)
    # A live owner picks up changes on its next receive timeout. The child also
    # fences concurrent starts in case a previous observer died during startup.
    with (folder / "owner.lock").open("a") as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if state == "SUBSCRIBED":
                if status.get("check_error"):
                    return "CHECK_UNVERIFIED"
                books = status["quotes"]
                return dict(
                    status=state,
                    count=status["count"],
                    books={
                        c: "WAITING"
                        if c not in books
                        else "STALE"
                        if (
                            local(datetime.now(TZ)) - local(books[c]["exchange_at"])
                        ).total_seconds()
                        > 60
                        else books[c]["status"]
                        for c in codes
                    },
                )
            return state
    subprocess.Popen(
        [sys.executable, "-B", "-m", "scripts.option_stream", product],
        cwd=ROOT.parents[1],
        env={**os.environ, "PYTHONPATH": ".:services/quant-api:packages/quant-core"},
        start_new_session=True,
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return (
        "CONNECTING"
        if state in ("NO_STREAM", "OUT_OF_SESSION", "SUBSCRIBED", "ENDED")
        else state
    )


def refresh(v, ww, state, plan, active):
    """Use the same calendar, expiry resolver and ITM selector as watch.py."""
    now = datetime.now(TZ)
    check(v.lock == LOCK and not v.test and state["lock"] == LOCK, "PROFILE")
    cfg, _, book = ww.setup()
    result = {}
    with ww.market() as (m, _):
        for p in TYPES:
            try:
                for d, sessions in m.session_windows_overlapping_window(
                    symbol=p, start=now - timedelta(seconds=1), end=now
                ):
                    span = next((w for w in sessions if w.start <= now < w.end), None)
                    if not span:
                        continue
                    check(tuple(cfg[p]["window"]) == tuple(v.h.windows[p]), "WINDOW")
                    expiry, u, inside = ww.expiry(book, cfg, p, d)
                    codes = {
                        z["期权"]
                        for a in state["accounts"].values()
                        for z in a["逐笔"]
                        if z["余"] and z["期权"].startswith(p.upper())
                    }
                    codes.update(
                        x["option"] for x in plan if x["p"] == p and x["day"] == str(d)
                    )
                    if inside:
                        if not v.chain:
                            v.bundle()
                        if p in active and (u, str(d)) in v.fut:
                            spot = v.fut[u, str(d)][-1][7]
                        else:
                            v.h.left()
                            tick = v.h.api().current_snapshot(u)
                            check(
                                tick.order_book_id == u
                                and local(span.start.astimezone(TZ))
                                <= local(tick.datetime)
                                <= local(datetime.now(TZ)),
                                "UNDERLYING_CLOCK",
                            )
                            spot = tick.last
                        for cp in TYPES[p]:
                            codes.add(
                                itm(
                                    v.chain[u, str(expiry), cp],
                                    p,
                                    u,
                                    str(expiry),
                                    str(d),
                                    cp,
                                    spot,
                                )
                            )
                    if codes:
                        result[p] = lease(
                            p,
                            now,
                            str(d),
                            span.start.astimezone(TZ),
                            span.end.astimezone(TZ),
                            codes,
                        )
            except Exception as exc:
                result[p] = public_error(exc)
    return result


def run(product):
    check(product in TYPES, "PRODUCT")
    folder = DIR / product
    check(folder.resolve() == folder, "PATH")
    with (folder / "owner.lock").open("a") as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        collect(folder, product)


def collect(folder, product):
    attempts = 0
    previous = {}
    while True:
        scope = read(folder / "request.json")
        now = datetime.now(TZ)
        check(
            scope["lock"] == LOCK
            and scope["profile"] == PROFILE
            and all(c.startswith(product.upper()) for c in scope["symbols"])
            and local(scope["until"])
            <= min(local(scope["end"]), local(now) + timedelta(minutes=19)),
            "LEASE",
        )
        if not local(scope["start"]) <= local(now) < local(scope["until"]):
            return
        channels(scope["symbols"])
        generation = uuid4().hex
        state = {
            **scope,
            "generation": generation,
            "confirmed": [],
            "quotes": {},
            "count": 0,
        }

        def publish(status):
            state.update(status=status, updated_at=datetime.now(TZ).isoformat())
            save(folder / "status.json", state)

        publish("CONNECTING")
        try:
            with closing(create_minute_client(provider())) as client:
                ack = subscribe(client, scope["symbols"])
                state["confirmed"] = [x[5:] for x in ack]
                publish("SUBSCRIBED")
                path = folder / (generation + ".jsonl")
                last = time.monotonic()
                watch = ROOT / "执行核验" / "待核.json"
                completed_batch = None
                with path.open("x") as log:
                    os.fchmod(log.fileno(), 0o600)
                    print(json.dumps(state), file=log, flush=True)
                    while local(datetime.now(TZ)) < local(scope["until"]):
                        try:
                            msg = json.loads(client._client.recv(timeout=1))
                        except TimeoutError:
                            msg = None
                        received = datetime.now(TZ)
                        if local(received) >= local(scope["until"]):
                            break
                        # Re-read at the decision boundary, including cancellations. A
                        # replacement written after entry must not revive an older request.
                        if watch.exists() and watch.resolve() == watch:
                            try:
                                version = watch.stat().st_mtime_ns
                                if completed_batch != version:
                                    batch = json.loads(watch.read_bytes())
                                    due = [
                                        local(x["entry"]) <= local(received)
                                        for x in batch["items"]
                                    ]
                                    if any(due):
                                        latest = read(folder / "request.json")
                                        if dict(latest, until=scope["until"]) != scope:
                                            break
                                        check_due(batch, state, received)
                                    if all(due):
                                        completed_batch = version
                            except Exception as exc:
                                state["check_error"] = public_error(exc)
                        if msg is not None:
                            c = msg["order_book_id"]
                            row = decode(msg, scope, received, previous.get(c))
                            if row is not previous.get(c):
                                state["quotes"][c] = previous[c] = row
                                state["count"] += 1
                                print(json.dumps(row), file=log, flush=True)
                        if time.monotonic() - last >= 1:
                            updated = read(folder / "request.json")
                            if dict(updated, until=scope["until"]) != scope:
                                break
                            check(
                                local(updated["until"])
                                <= min(
                                    local(scope["end"]),
                                    local(received) + timedelta(minutes=19),
                                ),
                                "LEASE",
                            )
                            scope["until"] = state["until"] = updated["until"]
                            publish("SUBSCRIBED")
                            last = time.monotonic()
                publish("ENDED")
                attempts = 0
        except Exception as exc:
            publish(public_error(exc))
            attempts += 1
            if attempts >= 3 or isinstance(exc, ValueError):
                return
            time.sleep(2**attempts)


if __name__ == "__main__":
    os.umask(0o077)
    run(sys.argv[1])
