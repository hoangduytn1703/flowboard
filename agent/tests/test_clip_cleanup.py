"""Deleting a clip takes its project and its files; listing jobs never pulls deleted videos back from the cloud (9/12)."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from flowboard.db import get_session
from flowboard.db.models import Asset, Board, Node, Product
from flowboard.services import clip_cleanup, dub, file_store, video_cut, video_edit
from flowboard.services import media as media_service


@pytest.fixture
def media_dir(monkeypatch, tmp_path):
    from flowboard import config

    monkeypatch.setattr(media_service, "MEDIA_CACHE_DIR", tmp_path)
    monkeypatch.setattr(config, "STORAGE_DIR", tmp_path)
    dub.JOBS.clear()
    video_cut.SESSIONS.clear()
    yield tmp_path
    dub.JOBS.clear()
    video_cut.SESSIONS.clear()


def _file(media_dir: Path, media_id: str) -> Path:
    p = media_dir / f"{media_id}.mp4"
    p.write_bytes(b"x" * 100)
    with get_session() as db:
        db.add(Asset(kind="video", uuid_media_id=media_id, local_path=str(p), mime="video/mp4"))
        db.commit()
    return p


def _job(jid: str, *, source: str, media: str, kind: str = "", board_id: int | None = None) -> dub.Job:
    job = dub.Job(id=jid, url=None, source_media_id=source, voice="vi-VN-HoaiMyNeural", keep_bgm=False, kind=kind,
                  status="done", media_id=media, board_id=board_id)
    dub.persist(job)
    dub.JOBS[jid] = job
    return job


def _board(name: str, *, job_id: str, export: str, template: str = "dub") -> int:
    with get_session() as db:
        b = Board(name=name, data={"quicktool": {"template_id": template, "dub": {"job_id": job_id}}})
        db.add(b)
        db.commit()
        db.refresh(b)
        db.add(Node(board_id=b.id, short_id="exp", type="export", x=0, y=0, data={"mediaId": export}, status="done"))
        db.commit()
        return int(b.id)


def _drain(seconds: float = 10.0) -> None:
    end = time.time() + seconds
    while time.time() < end and clip_cleanup._QUEUE.unfinished_tasks:
        time.sleep(0.05)


def test_listing_jobs_never_fetches_a_deleted_source_from_the_cloud(client, media_dir, monkeypatch):
    src = _file(media_dir, "aaaa0000src")
    _job("job1", source="aaaa0000src", media="aaaa0000out")
    src.unlink()  # the seller deleted the video from the data folder
    dub.JOBS.clear()
    fetched: list = []
    monkeypatch.setattr(file_store, "enabled", lambda: True)
    monkeypatch.setattr(file_store, "ensure_local", lambda p: fetched.append(p) or time.sleep(5))
    started = time.time()
    assert client.get("/api/cut/sessions").status_code == 200
    assert client.get("/api/dub/jobs?all=true&brief=true").status_code == 200
    assert time.time() - started < 3 and fetched == []
    assert dub.JOBS["job1"].src_path is None
    # the work that needs the file asks for it then
    monkeypatch.setattr(media_service, "cached_path", lambda mid: fetched.append(mid) or None)
    assert dub.ensure_source(dub.JOBS["job1"]) is None and fetched == ["aaaa0000src"]


def test_deleting_a_clip_takes_its_project_and_files_but_keeps_what_others_use(client, media_dir, monkeypatch):
    removed: list[str] = []

    class Bucket:
        def delete_object(self, Bucket, Key):  # noqa: N803
            removed.append(Key)

    monkeypatch.setattr(file_store, "enabled", lambda: True)
    monkeypatch.setattr(file_store, "client", lambda: Bucket())
    monkeypatch.setattr(file_store, "_bucket", lambda: "b")
    monkeypatch.setattr(file_store, "key_for", lambda p: f"u/media/{Path(p).name}")

    shared = _file(media_dir, "bbbb0000src")      # one long video, two parts cut from it
    part1, part2 = _file(media_dir, "cccc0001part"), _file(media_dir, "cccc0002part")
    photo = _file(media_dir, "dddd0000photo")      # a product photo on the clip
    with get_session() as db:
        db.add(Product(name="Áo", media_ids=["dddd0000photo"]))
        db.commit()
    _job("cut1", source="cccc0001part", media="cccc0001part", kind="cut")
    _job("cut2", source="cccc0002part", media="cccc0002part", kind="cut")
    b1 = _board("Phần 1", job_id="cut1", export="cccc0001part", template="cut_part")
    b2 = _board("Phần 2", job_id="cut2", export="cccc0002part", template="cut_part")
    with get_session() as db:
        db.add(Node(board_id=b1, short_id="p", type="visual_asset", x=0, y=0, data={"mediaId": "dddd0000photo"}, status="done"))
        db.commit()
    for jid, bid in (("cut1", b1), ("cut2", b2)):
        dub.JOBS[jid].board_id = bid
        dub.persist(dub.JOBS[jid])
    s = video_cut.Session(id="sess1", run_id="run1", source_media_id="bbbb0000src", status="done",
                          parts=[{"index": 1, "job_id": "cut1", "board_id": b1, "start": 0, "end": 5},
                                 {"index": 2, "job_id": "cut2", "board_id": b2, "start": 5, "end": 9}])
    video_cut.SESSIONS[s.id] = s
    video_cut.persist(s)
    video_edit._save_ids(["cut1", "cut2"])

    assert client.delete(f"/api/boards/{b1}").status_code == 200
    _drain()
    assert not (media_dir / "dub" / "cut1").exists() and "cut1" not in dub.JOBS
    assert not part1.exists() and "u/media/cccc0001part.mp4" in removed
    assert photo.exists() and shared.exists() and part2.exists()   # still used by the product / the other part
    assert [p["job_id"] for p in video_cut.SESSIONS["sess1"].parts] == ["cut2"]
    assert video_edit._ids() == ["cut2"]

    assert client.delete(f"/api/boards/{b2}").status_code == 200
    _drain()
    assert not part2.exists() and "sess1" not in video_cut.SESSIONS
    assert not shared.exists() and "u/media/bbbb0000src.mp4" in removed   # its last part gone: the long video goes too
    assert photo.exists()
    with get_session() as db:
        assert {a.uuid_media_id for a in db.exec(dub.select(Asset)).all()} == {"dddd0000photo"}
