"""Two dubs on the way at once: the next video is heard while the one before it reads its voice; the voice itself
stays one video at a time (27/12). Plus what the batched Whisper hands back, and who picks the parts of a cut."""
import asyncio
import json
import threading
import time

import pytest

from flowboard.services import dub, dub_runner, plan_ai, video_cut
from flowboard.services.llm import gemini_api


def _job(jid, at, **kw):
    return dub.Job(id=jid, url="https://x.y/" + jid, source_media_id=None, status="queued", started_at=at, **kw)


@pytest.fixture
def queue(monkeypatch, tmp_path):
    jobs, started = {}, []
    monkeypatch.setattr(dub, "JOBS", jobs)
    monkeypatch.setattr(dub, "FEEDER", None)
    monkeypatch.setattr(dub, "_launch", lambda job, render: started.append(job.id))
    monkeypatch.setattr(dub, "persist", lambda job: None)
    monkeypatch.setattr(dub, "_VOICE_LANE", threading.Lock())
    return jobs, started


def test_the_next_video_is_heard_once_the_first_has_been(queue, monkeypatch):
    jobs, started = queue
    monkeypatch.setenv("FLOWBOARD_DUB_OVERLAP", "1")
    for i, x in enumerate("abc"):
        jobs[x] = _job(x, i)
    dub._pump()
    assert started == ["a"]  # Whisper is busy with a
    jobs["a"]._heard = True
    dub._pump()
    dub._pump()
    assert started == ["a", "b"] and jobs["c"].status == "queued"  # never a third
    jobs["b"]._heard = True
    dub._pump()
    assert started == ["a", "b"]
    jobs["a"].status = "done"
    dub._pump()
    assert started == ["a", "b", "c"]


def test_without_a_card_it_stays_one_at_a_time(queue, monkeypatch):
    from flowboard.services import machine, voice_server

    jobs, started = queue
    monkeypatch.delenv("FLOWBOARD_DUB_OVERLAP", raising=False)
    monkeypatch.setattr(machine, "gpu", lambda: None)
    monkeypatch.setattr(voice_server, "total_ram_gb", lambda: 32.0)
    assert dub.overlap_dubs() is False
    monkeypatch.setattr(machine, "gpu", lambda: {"name": "RTX"})
    assert dub.overlap_dubs() is True
    monkeypatch.setattr(voice_server, "total_ram_gb", lambda: 8.0)
    assert dub.overlap_dubs() is False
    jobs["a"], jobs["b"] = _job("a", 0), _job("b", 1)
    dub._pump()
    jobs["a"]._heard = True
    dub._pump()
    assert started == ["a"]


def test_the_voice_is_one_video_at_a_time_and_the_lane_is_always_given_back(queue, monkeypatch):
    jobs, _ = queue
    a, b = _job("a", 0), _job("b", 1)
    assert dub._take_voice_lane(a, wait=False) and dub._take_voice_lane(a)  # its own lane is not waited for twice
    assert dub._take_voice_lane(b, wait=False) is False
    got = []
    th = threading.Thread(target=lambda: got.append(dub._take_voice_lane(b)))
    th.start()
    time.sleep(0.5)
    assert not got and b.phase == "Chờ video trước đọc xong giọng"
    dub._leave_voice_lane(a)
    th.join(3)
    assert got == [True]
    c = _job("c", 2)
    c.stop = True
    with pytest.raises(dub.DubError):  # "Dừng" while waiting for its turn
        dub._take_voice_lane(c)

    # a video that fails between its translation and its render gives the lane back
    def broken(job):
        dub._leave_voice_lane(b)
        assert dub._take_voice_lane(job, wait=False)
        raise dub.DubError("hỏng")

    monkeypatch.setattr(dub, "_prepare", broken)
    d = _job("d", 3)
    jobs["d"] = d
    dub._run_job(d, False)
    assert d.status == "error" and dub._VOICE_LANE.acquire(blocking=False)
    dub._VOICE_LANE.release()


def test_lines_heard_side_by_side_never_sit_on_each_other():
    rows = [{"start": 5.0, "end": 9.0, "text": "b"}, {"start": 0.0, "end": 5.3, "text": "a"}, {"start": 8.9, "end": 8.95, "text": "x"},
            {"start": 9.0, "end": 12.0, "text": "c"}]
    assert [(r["start"], r["end"], r["text"]) for r in dub_runner.tidy_times(rows)] == [(0.0, 5.3, "a"), (5.3, 9.0, "b"), (9.0, 12.0, "c")]


def _session():
    s = video_cut.Session(id="s", run_id="r")
    s.title, s.duration_s, s.how, s.heard = "Video", 100.0, "ai", True
    s.segments = [{"start": i * 10.0, "end": i * 10.0 + 9, "text": f"câu {i}"} for i in range(10)]
    return s


def test_the_parts_come_from_whichever_ai_answers_first(monkeypatch):
    s = _session()
    monkeypatch.setattr(gemini_api, "configured", lambda: True)

    async def picked(feature, **kw):
        return "claude"

    monkeypatch.setattr(plan_ai.registry, "picked_ai", picked)
    good = json.dumps({"name": "", "parts": [{"from": 2, "to": 4, "title": "Claude chọn"}], "note": ""})
    asked = []

    async def claude(feature, prompt, **kw):
        asked.append(kw["effort"])
        await asyncio.sleep(0.05)
        return good

    monkeypatch.setattr(plan_ai.registry, "run_llm", claude)

    async def slow_race(parts, accept, **kw):
        assert all(m not in gemini_api.RACE_SAFETY_NETS for m, _ in kw["models"])  # no weak pick while there is a backup
        await asyncio.sleep(5)

    monkeypatch.setattr(gemini_api, "race", slow_race)
    t = time.monotonic()
    rows, _note, _name = asyncio.run(video_cut.ai_rows(s))
    assert rows[0]["title"] == "Claude chọn" and asked == ["low"] and time.monotonic() - t < 2  # not after 25 s

    async def fast_race(parts, accept, **kw):
        with pytest.raises(ValueError):  # an answer without a usable part is refused the way the race understands
            accept('{"parts": []}')
        return gemini_api.RaceResult(accept(good.replace("Claude", "Gemini")), "gemini-3.5-flash")

    monkeypatch.setattr(gemini_api, "race", fast_race)
    rows, _note, _name = asyncio.run(video_cut.ai_rows(s))
    assert rows[0]["title"] == "Gemini chọn"
