"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"
POOL = {}
POOL_LOCK = threading.Lock()


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    expected = [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known:
        applied = {
            row[0] for row in conn.execute("SELECT name FROM service_metadata")
        }
        # Applying migrations takes the write lock; an initialized store returns
        # with a read, so ordinary reads do not queue behind writers.
        if all(not path.is_file() or key in applied for key, path in expected):
            return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in expected:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def connect(path=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        # WAL keeps committed transactions readable after a process crash. NORMAL
        # defers the fsync to a checkpoint instead of every commit, which is what
        # keeps a desk confirmation well under the interactive budget.
        conn.execute("PRAGMA synchronous=NORMAL")
        initialize(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def shared(path=None):
    """Reuse one connection per store.

    Closing the last connection checkpoints and fsyncs the WAL, which costs more
    than the desk operation itself. A pooled connection is handed to one caller
    at a time, so serial use keeps the SQLite handle safe across server threads.
    The storage job checkpoints and snapshots on its own cycle.
    """
    target = str(Path(path) if path is not None else location())
    with POOL_LOCK:
        available = POOL.get(target)
        if available:
            return available.pop()
    return connect(target)


MAX_IDLE = 8
MAX_POOLED = 32


def release(conn, path=None):
    target = str(Path(path) if path is not None else location())
    with POOL_LOCK:
        available = POOL.setdefault(target, [])
        if len(available) < MAX_IDLE and sum(len(v) for v in POOL.values()) < MAX_POOLED:
            available.append(conn)
        else:
            conn.close()
        if not available:
            POOL.pop(target, None)


@contextmanager
def transaction(path=None, *, write=True):
    conn = shared(path)
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
    finally:
        release(conn, path)
