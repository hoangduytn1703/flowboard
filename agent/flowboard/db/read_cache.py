"""Answers kept between polls, so an idle app does not keep reading the cloud database (17/12).

The pages ask the same questions over and over ("việc đang chạy" every 15 s, "Hôm nay" every minute, the calendar loop
every minute). Against Neon each of those travels over the internet and counts: one account with 1375 clips moved 15 MB a
minute and used up the month's transfer, which stops the database for everyone — and a database asked something every
minute never goes to sleep.

:func:`cached` keeps an answer until **anything is written through this engine** (so this machine always sees its own
changes at once) or until ``max_age``, which is how long a change made on *another* machine may go unseen.

Writes are noticed on the connection: a statement that is not a read marks it, and the mark counts when the connection goes
back to the pool — after the commit, so an answer read before it is never kept past it.
"""
from __future__ import annotations

import re
import time
from contextvars import ContextVar
from typing import Any, Callable

from sqlalchemy import event
from sqlalchemy.engine import Engine

#: How long a background poll may reuse an answer (a change from another machine shows within this).
IDLE_AGE_S = 30 * 60.0
#: Answers kept per engine; more than this and the store starts over.
MAX_KEYS = 300

_WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE|MERGE|WITH|CREATE|DROP|ALTER|TRUNCATE)\b", re.I)


class Tracker:
    def __init__(self) -> None:
        self.version = 0
        self.store: dict[Any, tuple[int, float, Any]] = {}

    def bump(self) -> None:
        self.version += 1


def track(eng: Engine) -> Tracker:
    """The write counter of ``eng`` (attached on first use)."""
    found = getattr(eng, "_fb_tracker", None)
    if found is not None:
        return found
    tracker = Tracker()

    @event.listens_for(eng, "after_cursor_execute")
    def _mark(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001, ARG001
        if _WRITE.match(statement):
            conn.info["fb_wrote"] = True

    @event.listens_for(eng.pool, "checkin")
    def _count(dbapi_conn, record) -> None:  # noqa: ANN001, ARG001
        if record.info.pop("fb_wrote", None):
            tracker.bump()

    eng._fb_tracker = tracker  # type: ignore[attr-defined]
    return tracker


def version() -> tuple[int, int]:
    """Which data is open and how often it was written to — equal twice = nothing changed here in between."""
    from flowboard.db.session import current_engine

    eng = current_engine()
    return id(eng), track(eng).version


#: Set while a page's timer is being answered (main._repeat_polls): small reads that must be exact when work is sent off
#: may then repeat their last answer.
idle: ContextVar[bool] = ContextVar("fb_idle", default=False)


def polled(key: Any, fn: Callable[[], Any]) -> Any:
    """:func:`cached` for a page's timer, a plain ``fn()`` for anybody else."""
    return cached(key, fn) if idle.get() else fn()


def peek(key: Any, max_age: float = IDLE_AGE_S) -> Any:
    """The kept answer, or None when there is none that still holds."""
    from flowboard.db.session import current_engine

    tracker = track(current_engine())
    hit = tracker.store.get(key)
    return hit[2] if hit is not None and hit[0] == tracker.version and 0 <= time.time() - hit[1] < max_age else None


def keep(key: Any, value: Any, seen: tuple[int, int]) -> None:
    """Keep ``value``, worked out from what the data was at ``seen`` (:func:`version` before reading it)."""
    from flowboard.db.session import current_engine

    if version() != seen:  # written to, or another account's data open, while it was worked out
        return
    tracker = track(current_engine())
    if len(tracker.store) >= MAX_KEYS:
        tracker.store.clear()
    tracker.store[key] = (seen[1], time.time(), value)


def cached(key: Any, fn: Callable[[], Any], max_age: float = IDLE_AGE_S) -> Any:
    """``fn()``, or its last answer when nothing was written since and it is younger than ``max_age`` seconds. The value
    is shared: callers must not change it."""
    from flowboard.db.session import current_engine

    seen = version()
    tracker = track(current_engine())
    hit = tracker.store.get(key)
    if hit is not None and hit[0] == tracker.version and 0 <= time.time() - hit[1] < max_age:
        return hit[2]
    value = fn()
    keep(key, value, seen)
    return value
