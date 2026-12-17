"""17/12: one account's open "Hôm nay" page used up the cloud database's monthly transfer, and a database that did not
answer left the app spinning. Lists read light, polls repeat their answer until something is written, an outage says so."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from flowboard import accounts
from flowboard.db import get_session, read_cache
from flowboard.db.models import Board, Node, Schedule
from flowboard.db.session import engine
from flowboard.services import autopilot, board_rows, scheduler

POLL = {"X-DFlow-Poll": "1"}
DUB = {"job_id": "j1", "voice": "v", "snapshot": {"job_id": "j1", "url": "https://x/1", "segments": [{"text": "câu dài " * 50}]},
       "layout": {"y": 0.8}}


@pytest.fixture
def reads():
    seen: list[str] = []

    def note(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        seen.append(statement)

    event.listen(engine, "after_cursor_execute", note)
    yield seen
    event.remove(engine, "after_cursor_execute", note)


def _clip(name: str = "Clip") -> int:
    with get_session() as s:
        b = Board(name=name, data={"quicktool": {"template_id": "dub", "step": 5, "dub": DUB}})
        s.add(b)
        s.commit()
        s.add(Node(board_id=b.id, short_id="n1", type="video", status="done", data={"mediaId": "m1", "narration": "dài " * 100}))
        s.add(Node(board_id=b.id, short_id="n2", type="export", status="done", data={"mediaId": "m2"}))
        s.commit()
        return b.id


def test_lists_leave_the_saved_project_in_the_database_and_saving_a_step_keeps_it(client):
    bid = _clip()
    for url in ("/api/boards", "/api/boards?summary=true"):
        row = client.get(url).json()[0]
        assert row["data"]["quicktool"]["dub"] == {"job_id": "j1", "voice": "v"} and row["data"]["quicktool"]["step"] == 5
    assert row["summary"]["clips_done"] == 1 and row["summary"]["export_media"] == "m2"
    # the wizard sends the list's copy back with its new step
    client.patch(f"/api/boards/{bid}", json={"data": {"quicktool": {**row["data"]["quicktool"], "step": 3}}})
    qt = client.get(f"/api/boards/{bid}").json()["board"]["data"]["quicktool"]
    assert qt["step"] == 3 and qt["dub"] == DUB


def test_a_different_project_does_not_inherit_the_old_ones_parts():
    assert board_rows.keep_heavy({"dub": DUB}, {"dub": {"job_id": "other"}}) == {"dub": {"job_id": "other"}}
    assert board_rows.keep_heavy({"dub": DUB}, {"step": 1}) == {"step": 1}
    newer = {"dub": {**DUB, "layout": {"y": 0.1}}}
    assert board_rows.keep_heavy({"dub": DUB}, newer) == newer


def test_a_page_left_open_stops_reading_and_sees_a_change_at_once(client, reads):
    _clip("Một")
    client.get("/api/boards?summary=true", headers=POLL)
    client.get("/api/running")
    reads.clear()
    for _ in range(3):
        assert [b["name"] for b in client.get("/api/boards?summary=true", headers=POLL).json()] == ["Một"]
        client.get("/api/running")
    assert reads == []
    _clip("Hai")
    assert [b["name"] for b in client.get("/api/boards?summary=true", headers=POLL).json()] == ["Một", "Hai"]


def test_a_rolled_back_or_failing_read_is_not_kept():
    def boom():
        raise ValueError("x")

    with pytest.raises(ValueError):
        read_cache.cached("k", boom)
    assert read_cache.cached("k", lambda: 1) == 1
    assert read_cache.cached("k", lambda: 2) == 1
    assert read_cache.cached("k", lambda: 3, max_age=0) == 3

    def writes():
        _clip()
        return "old"

    read_cache.cached("w", writes)
    assert read_cache.cached("w", lambda: "new") == "new"


@pytest.mark.asyncio
async def test_the_loops_are_silent_until_a_slot_is_due(reads, monkeypatch):
    now = datetime.now(timezone.utc)
    with get_session() as s:
        s.add(Schedule(kind="post", post_id=1, channel_id=1, scheduled_at=now + timedelta(hours=1), status="planned", auto=True))
        s.commit()
    await scheduler.tick()
    await autopilot.tick()
    reads.clear()
    assert await scheduler.tick() == 0 and await autopilot.tick() == 0
    assert reads == []
    tried = []

    async def publish(slot_id, **_kw):
        tried.append(slot_id)
        return {"status": "posted"}

    monkeypatch.setattr(scheduler, "publish", publish)
    monkeypatch.setattr(scheduler, "_now", lambda: now + timedelta(hours=1, minutes=1))
    assert scheduler.due_mark() == 1
    assert await scheduler.tick() == 1 and len(tried) == 1


def test_a_database_that_does_not_answer_is_said_so(client, monkeypatch):
    from flowboard.db import session as db_session

    class Cloud:
        class dialect:  # noqa: N801
            name = "postgresql"

    calls = []

    def down(_eng):
        calls.append(1)
        raise OperationalError("connect", {}, Exception("ERROR: Your account or project has exceeded the quota."))

    before = dict(db_session._state)
    monkeypatch.setattr(accounts, "auth_enabled", lambda: True)
    monkeypatch.setattr(accounts, "user_from_request", lambda _r, idle=False: {"id": 7, "username": "ban", "backend": {}})
    monkeypatch.setattr(accounts, "data_engine", lambda _u: Cloud)
    monkeypatch.setattr(accounts, "init_db", down)
    monkeypatch.setattr(accounts, "_point_storage", lambda _d: None)
    monkeypatch.setattr(accounts, "_active", {"user": None, "since": None})
    monkeypatch.setattr(accounts, "_down", {"id": None, "until": 0.0, "text": ""})
    try:
        for _ in range(3):
            r = client.get("/api/boards")
            assert r.status_code == 503 and r.json()["code"] == "data_down" and "không mất" in r.json()["detail"]
            assert "hạn mức" in r.json()["detail"]
        assert len(calls) == 1  # the others are told at once instead of each waiting for the server
        assert accounts.active_user() is None
    finally:
        db_session._state.update(before)
