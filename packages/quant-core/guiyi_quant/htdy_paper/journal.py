"""Single-owner local research event log with atomic append and prefix recovery."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from . import require, VERSION


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(previous, key, payload):
    return sha256(canonical([previous, key, payload]).encode()).hexdigest()


def private_parent(path: Path, *, create: bool):
    directory = path.parent
    require(path.resolve() == path.absolute(), "PAPER_PRIVATE_PATH_REQUIRED")
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(path.resolve() == path.absolute() and directory.stat().st_uid == os.getuid()
            and not directory.stat().st_mode & 0o077, "PAPER_PRIVATE_PATH_REQUIRED")


@contextmanager
def journal(path: Path, *, readonly=False, create=True):
    create = create and not readonly
    private_parent(path, create=create)
    if create and not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    info = path.lstat()
    require(path.is_file() and not path.is_symlink() and info.st_uid == os.getuid()
            and info.st_nlink == 1 and not info.st_mode & 0o077, "PAPER_PRIVATE_PATH_REQUIRED")
    uri = path.absolute().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if readonly:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            yield db
            return
        db.execute("PRAGMA synchronous=FULL")
        if create:
            db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, "
                       "key TEXT NOT NULL UNIQUE, body TEXT NOT NULL, sha TEXT NOT NULL)")
        yield db


def inspect(db, identity):
    previous = fingerprint(VERSION, "identity", identity)
    entries = []
    for seq, key, body, sha in db.execute("SELECT seq,key,body,sha FROM events ORDER BY seq"):
        require(seq == len(entries) + 1 and sha == fingerprint(previous, key, body),
                "PAPER_CHAIN_DIVERGED")
        entries.append((key, json.loads(body)))
        previous = sha
    return entries, previous


def append(db, identity, events):
    """Recover a prefix by comparing original events, never replace a prior day's truth."""
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        prefix, previous = inspect(db, identity)
        require(len(prefix) <= len(events), "PAPER_SOURCE_TRUNCATED")
        for i, (key, data) in enumerate(events, start=1):
            body = canonical(data)
            if i <= len(prefix):
                old_key, old_data = prefix[i - 1]
                require(old_key == key and canonical(old_data) == body, "PAPER_EVENT_CONFLICT")
                continue
            previous = fingerprint(previous, key, body)
            db.execute("INSERT INTO events VALUES(?,?,?,?)", (i, key, body, previous))
    return previous
