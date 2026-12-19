"""✂️ Cắt video (services/video_cut): links / files → many short videos, each a clip + an editing project of kind "cut"."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from flowboard.db import get_session
from flowboard.db.models import Asset, Board, Node
from flowboard.services import dub, video_cut
from flowboard.services.llm.base import LLMError
from flowboard.services.video_export import probe_clip

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def _clip(path: Path, seconds: float) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=160x284:rate=10:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}", "-shortest", "-c:a", "aac",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _session(seconds: float = 120.0, lines: int = 12) -> video_cut.Session:
    s = video_cut.Session(id="c0ffee000001", run_id="run000000001", title="Mẹo vặt nhà bếp", duration_s=seconds,
                          prepared=True, heard=True, status="review")
    step = seconds / lines
    s.segments = [{"start": round(i * step + 0.3, 2), "end": round((i + 1) * step - 0.4, 2), "text": f"câu {i + 1}"} for i in range(lines)]
    return s


def _wait(pred, seconds: float = 60.0) -> None:
    for _ in range(int(seconds * 4)):
        if pred():
            return
        time.sleep(0.25)
    raise AssertionError("timed out")


def test_options_are_kept_in_range():
    assert video_cut.normalize_lengths(1, 2) == (5.0, 10.0)
    assert video_cut.normalize_lengths("30", "20") == (30.0, 35.0)
    assert video_cut.normalize_lengths(None, None) == (video_cut.DEFAULT_MIN_S, video_cut.DEFAULT_MAX_S)
    assert video_cut.normalize_how("oops") == "ai" and video_cut.normalize_max_parts(999) == 30
    assert len(video_cut.clean_prompt("x  " * 3000)) == video_cut.PROMPT_MAX
    # a long structured prompt keeps its lines
    assert video_cut.clean_prompt("Tiêu  đề:\r\n- 3 đến 8 từ\n\n\n\n2. Thời lượng  ") == "Tiêu đề:\n- 3 đến 8 từ\n\n2. Thời lượng"
    assert video_cut.normalize_title_lang(" Tây Ban Nha\n(x) ") == "Tây Ban Nha x"


def test_an_even_cut_ends_in_pauses_and_keeps_to_the_count_asked():
    s = _session(120.0)
    s.min_s, s.max_s = 20, 40
    rows = video_cut.even_rows(s)
    assert 3 <= len(rows) <= 5 and rows[0]["start"] == 0 and rows[-1]["end"] == 120.0
    pauses = {round((a["end"] + b["start"]) / 2, 2) for a, b in zip(s.segments, s.segments[1:])}
    assert all(r["end"] in pauses for r in rows[:-1])
    s.max_parts = 2
    assert len(video_cut.even_rows(s)) == 2


def test_the_ai_follows_the_request_and_says_when_it_cannot(monkeypatch):
    s = _session()
    s.how, s.prompt, s.min_s, s.max_s, s.max_parts = "prompt", "chỉ giữ đoạn có mẹo", 15, 45, 2
    seen = {}

    async def fake_llm(feature, prompt, **kw):
        seen["prompt"], seen["system"] = prompt, kw["system_prompt"]
        return ('{"parts": [{"from": 2, "to": 3, "title": "Mẹo một"}, {"from": 6, "to": 7, "title": "Mẹo hai"},'
                ' {"from": 9, "to": 10, "title": "Mẹo ba"}], "note": "Video chỉ có hai mẹo rõ"}')

    monkeypatch.setattr(video_cut, "run_llm", fake_llm)
    res = asyncio.run(video_cut.suggest(s))
    assert res["by"] == "ai" and [r["title"] for r in res["rows"]] == ["Mẹo một", "Mẹo hai"]  # at most 2
    assert res["note"] == "Video chỉ có hai mẹo rõ"
    assert "THE SELLER'S REQUEST (follow it): chỉ giữ đoạn có mẹo" in seen["prompt"] and "15-45 seconds" not in seen["prompt"]
    assert "as the request below says" in seen["prompt"] and "never more than 2" in seen["prompt"]
    # a part starts in the pause before its first line (not at 0: the AI skipped the opening)
    assert 0 < res["rows"][0]["start"] < s.segments[1]["start"]


def test_no_speech_or_no_whisper_or_a_failing_ai_cuts_evenly(monkeypatch):
    s = _session()
    s.segments, s.heard = [], False
    res = asyncio.run(video_cut.suggest(s))
    assert res["by"] == "even" and "Whisper" in res["note"] and res["rows"]
    s.heard = True
    assert "không có lời nói" in asyncio.run(video_cut.suggest(s))["note"]

    async def broken(*a, **kw):
        raise LLMError("hết lượt")

    s2 = _session()
    monkeypatch.setattr(video_cut, "run_llm", broken)
    res = asyncio.run(video_cut.suggest(s2))
    assert res["by"] == "even" and "hết lượt" in res["note"]


def test_a_part_gets_the_lines_inside_it_moved_to_zero():
    s = _session(20.0, 4)  # lines 0.3-4.6, 5.3-9.6, 10.3-14.6, 15.3-19.6
    segs = video_cut.part_lines(s, 4.0, 15.0)
    assert [(g.start, g.end, g.text) for g in segs] == [(0.0, 0.6, "câu 1"), (1.3, 5.6, "câu 2"), (6.3, 10.6, "câu 3")]


@needs_ffmpeg
def test_a_video_is_cut_into_clips_and_projects_then_edited(client, tmp_path, monkeypatch):
    from flowboard import config
    from flowboard.services import media as media_service

    monkeypatch.setattr(media_service, "MEDIA_CACHE_DIR", tmp_path)
    monkeypatch.setattr(config, "STORAGE_DIR", tmp_path)
    src = _clip(tmp_path / "src.mp4", 10.0)
    with get_session() as db:
        db.add(Asset(kind="video", uuid_media_id="srcvid", local_path=str(src), mime="video/mp4"))
        db.commit()
    s = _session(10.0, 4)
    s.source_media_id, s.work = "srcvid", tmp_path / "cut" / s.id
    # the cut's "★ Mẫu chỉnh sửa": every part comes out square on a grid, rendered right after it is cut
    s.look = dub.normalize_look_preset({"layout": {"canvas": {"aspect": "1:1", "fit": "grid"}}, "style": "box_white"})
    video_cut.SESSIONS[s.id] = s
    jobs: list[str] = []
    try:
        video_cut.cut(s, [{"start": 0, "end": 5.0, "title": "Đầu"}, {"start": 5.0, "end": 10.0, "title": ""}])
        _wait(lambda: s.status != "cutting")
        assert s.status == "done", s.error
        parts = s.parts
        assert [p["index"] for p in parts] == [1, 2] and parts[1]["title"] == "Mẹo vặt nhà bếp — Phần 2/2"
        for p in parts:
            job = dub.JOBS[p["job_id"]]
            jobs.append(job.id)
            _wait(lambda: job.status in ("done", "error"))
            assert job.status == "done", job.error
            assert job.kind == "cut" and job.mode == "sub" and job.sub_lang == "none" and job.batch_id == s.run_id
            assert job.url is None and job.cut["index"] == p["index"]
            # the raw piece, and the part's video rendered in the look (square), the clip pointing at the latter
            info = probe_clip(Path(media_service.cached_path(p["media_id"])))
            assert abs(info.duration - 5.0) < 0.4 and info.has_audio
            assert job.layout["canvas"]["aspect"] == "1:1" and job.style == "box_white"
            assert job.media_id != p["media_id"] and job.outputs
            out = probe_clip(Path(media_service.cached_path(job.media_id)))
            assert out.width == out.height and out.has_audio and abs(out.duration - 5.0) < 0.4
            assert all(0 <= g.start < g.end <= 5.05 for g in job.segments) and job.segments
            with get_session() as db:
                b = db.get(Board, p["board_id"])
                qt = b.data["quicktool"]
                assert qt["template_id"] == "cut_part" and qt["cut"]["session_id"] == s.id and qt["dub"]["job_id"] == job.id
                nodes = {n.type: n for n in db.exec(dub.select(Node).where(Node.board_id == b.id)).all()}
                assert nodes["export"].data["mediaId"] == job.media_id
        assert [j.id for j in video_cut.part_jobs(run_id=s.run_id)] == jobs
        assert [p["edited"] for p in video_cut.public(s)["parts"]] == [True, True]
        # the dubbing list does not show the parts; the cut page's list does
        listed = [j["job_id"] for j in client.get("/api/dub/jobs?all=true&brief=true").json()]
        assert not set(jobs) & set(listed)
        assert [j["job_id"] for j in client.get(f"/api/cut/parts?run={s.run_id}").json()] == jobs

        # edit part 1: a 16:9 frame on a grid instead, no subtitles burned → a new video, the clip follows it
        first = dub.JOBS[jobs[0]]
        old_media = first.media_id
        r = client.post(f"/api/dub/jobs/{first.id}/render", json={
            "layout": {**first.layout, "canvas": {"aspect": "16:9", "fit": "grid"}}, "sub_lang": "none"})
        assert r.status_code == 200, r.text
        _wait(lambda: first.status in ("done", "error"))
        assert first.status == "done", first.error
        assert first.media_id != old_media and first.outputs
        info = probe_clip(Path(media_service.cached_path(first.media_id)))
        assert info.width > info.height and info.has_audio
        with get_session() as db:
            b = db.get(Board, first.board_id)
            assert b.data["quicktool"]["template_id"] == "cut_part"
            assert {n.type: n for n in db.exec(dub.select(Node).where(Node.board_id == b.id)).all()}["export"].data["mediaId"] == first.media_id
        # no subtitles burned when "none": the subtitle file is empty of dialogue
        assert "Dialogue" not in (first.work / "subs.ass").read_text(encoding="utf-8")

        # cut again: same projects and clips, new pieces rendered again in each part's own look (part 1 wide, part 2 square)
        boards = [p["board_id"] for p in parts]
        video_cut.cut(s, [{"start": 0, "end": 4.0, "title": "Đầu mới"}, {"start": 4.0, "end": 10.0, "title": "Sau"}])
        _wait(lambda: s.status != "cutting")
        assert s.status == "done", s.error
        assert [p["job_id"] for p in s.parts] == jobs and [p["board_id"] for p in s.parts] == boards
        for jid, wide in zip(jobs, (True, False)):
            j = dub.JOBS[jid]
            _wait(lambda: j.status in ("done", "error"))
            assert j.status == "done", j.error
            assert j.layout["canvas"]["aspect"] == ("16:9" if wide else "1:1") and j.outputs
            out = probe_clip(Path(media_service.cached_path(j.media_id)))
            assert (out.width > out.height) is wide and abs(out.duration - (4.0 if wide else 6.0)) < 0.4
        with get_session() as db:
            assert db.get(Board, boards[0]).name == "Đầu mới"
    finally:
        video_cut.SESSIONS.pop(s.id, None)
        for j in jobs:
            dub.JOBS.pop(j, None)


def test_typed_parts_are_checked_one_by_one():
    """"Tự cắt": start, end and a name are required, the second line is not."""
    rows = video_cut.manual_rows([{"start": 0, "end": 75.5, "title": "  Mở  đầu ", "subtitle": " cô gái  và chiếc xe "},
                                  {"start": "80", "end": "150", "title": "Đoạn hai"}])
    assert rows == [{"start": 0.0, "end": 75.5, "title": "Mở đầu", "subtitle": "cô gái và chiếc xe"},
                    {"start": 80.0, "end": 150.0, "title": "Đoạn hai"}]
    with pytest.raises(video_cut.CutError, match="ít nhất một đoạn"):
        video_cut.manual_rows([])
    with pytest.raises(video_cut.CutError) as e:
        video_cut.manual_rows([{"start": None, "end": 5, "title": "a"}, {"start": 9, "end": 4, "title": "b"},
                               {"start": 1, "end": 2.5, "title": "c"}, {"start": 1, "end": 9, "title": "  "},
                               {"start": -2, "end": 9, "title": "e"}])
    msg = str(e.value)
    for want in ("Đoạn 1: thiếu giờ", "Đoạn 2: giờ kết thúc phải sau", "Đoạn 3: ngắn hơn 3 giây", "Đoạn 4: thiếu tên", "Đoạn 5: giờ bắt đầu không được âm"):
        assert want in msg
    with pytest.raises(video_cut.CutError, match="Tối đa"):
        video_cut.manual_rows([{"start": i * 10, "end": i * 10 + 5, "title": "x"} for i in range(31)])


def test_typed_parts_skip_the_ai_and_are_cut_back_to_the_video(monkeypatch):
    monkeypatch.setattr(video_cut, "_pump", lambda: None)
    with pytest.raises(video_cut.CutError, match="mỗi lần một link"):
        video_cut.start(links=["https://youtu.be/a", "https://youtu.be/b"], media=[], how="manual",
                        rows=[{"start": 0, "end": 10, "title": "a"}])
    with pytest.raises(video_cut.CutError, match="thiếu tên"):
        video_cut.start(links=["https://youtu.be/a"], media=[], how="manual", rows=[{"start": 0, "end": 10, "title": ""}])
    _, (s,) = video_cut.start(links=["https://youtu.be/a"], media=[], how="manual",
                              rows=[{"start": 5, "end": 60, "title": "Một", "subtitle": "phụ"}, {"start": 100, "end": 200, "title": "Hai"}])
    try:
        assert s.how == "manual" and s.by == "manual" and [r["title"] for r in s.rows] == ["Một", "Hai"]
        # downloaded: the video is 120 s; the AI is never asked
        cut_with: list = []

        def prepared(x):
            x.duration_s, x.prepared, x.heard = 120.0, True, True

        async def no_ai(x):
            raise AssertionError("Tự cắt must not ask the AI")

        monkeypatch.setattr(video_cut, "_prepare", prepared)
        monkeypatch.setattr(video_cut, "suggest", no_ai)
        monkeypatch.setattr(video_cut, "_cut_all", lambda x, rows, base: cut_with.append(rows))
        video_cut._run(s)
        assert s.error is None and s.by == "manual"
        assert cut_with == [[{"start": 5.0, "end": 60.0, "title": "Một", "subtitle": "phụ"}, {"start": 100.0, "end": 120.0, "title": "Hai"}]]
        assert "Đoạn 2 kết thúc sau cuối video" in s.note
        # a part that starts after the video ends is an error, said plainly
        s.rows, s.status = [{"start": 130, "end": 140, "title": "Ba"}], "running"
        video_cut._run(s)
        assert s.status == "error" and "quá cuối video" in s.error
    finally:
        video_cut.SESSIONS.pop(s.id, None)


def test_typed_parts_are_cut_at_once_and_self_cut_hears_behind(monkeypatch):
    """Parts typed through the API are cut as soon as the video is down, never heard; "✂️ Tự cắt" downloads, waits for
    the seller's parts and hears the words in the background (the parts it cuts get their lines) — never blocking."""
    monkeypatch.setattr(video_cut, "_pump", lambda: None)

    def prepared(x):
        x.duration_s, x.prepared, x.heard = 120.0, True, False

    def no_whisper(*a, **k):
        raise AssertionError("must not run Whisper in the cutting thread")

    heard_later: list = []
    monkeypatch.setattr(video_cut, "_prepare", prepared)
    monkeypatch.setattr(video_cut, "_hear", no_whisper)
    monkeypatch.setattr(video_cut, "hear_later", lambda x: heard_later.append(x.id) or x)
    cut_with: list = []
    monkeypatch.setattr(video_cut, "_cut_all", lambda x, rows, base: cut_with.append(rows))
    _, (s,) = video_cut.start(links=["https://youtu.be/a"], media=[], how="manual", rows=[{"start": 0, "end": 73, "title": "Một"}])
    _, (q1, q2) = video_cut.start(links=["https://youtu.be/b", "https://youtu.be/c"], media=[], quick=True, how="ai", prompt="x")
    try:
        video_cut._run(s)
        assert s.error is None and len(cut_with) == 1 and heard_later == []
        for q in (q1, q2):
            assert q.quick and q.ask and q.how == "manual" and not q.rows
            video_cut._run(q)
            assert q.status == "review" and q.error is None and not q.rows and "nhập các đoạn" in q.phase
            assert video_cut.public(q)["quick"] is True
        assert heard_later == [q1.id, q2.id]
        assert len(cut_with) == 1  # nothing is cut before the seller's parts arrive
    finally:
        for x in (s, q1, q2):
            video_cut.SESSIONS.pop(x.id, None)


def test_parts_cut_while_hearing_get_their_lines_and_the_editor_waits_for_them(monkeypatch):
    """A part cut before the video was heard: the editor's "🎧 Nghe lời" follows the cut page's hearing instead of
    starting its own, and the part has its lines (rendering in its template or not) once that is done."""
    from flowboard.services import dub, video_edit

    s = _session(seconds=40.0, lines=4)
    s.heard, s.hear, s.hear_progress = False, "run", 37
    words = list(s.segments)
    s.segments = []
    jobs = []
    for i, (a, b, status) in enumerate([(0.0, 20.0, "done"), (20.0, 40.0, "rendering")], 1):
        job = dub.Job(id=f"cutpart{i}{s.id}"[:12], url=None, source_media_id="m", sub_lang="none")
        job.kind, job.mode, job.status = "cut", "sub", status
        job.cut = {"session_id": s.id, "index": i, "start": a, "end": b}
        dub.JOBS[job.id] = job
        jobs.append(job)
        s.parts.append({"index": i, "start": a, "end": b, "job_id": job.id})
    video_cut.SESSIONS[s.id] = s
    monkeypatch.setattr(dub, "persist", lambda job: None)
    monkeypatch.setattr(dub, "_save_board", lambda job: job.board_id)
    try:
        assert video_edit.hear_state(jobs[0].id) == {"state": "run", "progress": 37, "error": ""}
        assert video_edit.hear(jobs[0]) == {"state": "run", "progress": 37, "error": ""}  # no second Whisper
        assert jobs[0].id not in video_edit._HEAR
        s.segments, s.heard = words, True
        video_cut._lines_for_parts(s)
        s.hear = "done"
        assert jobs[0].segments and jobs[1].segments  # the one still rendering gets them too
        assert jobs[0].segments[0].start == 0.3 and jobs[1].segments[0].start == 0.3
        assert video_edit.hear_state(jobs[0].id)["state"] == "done"
        jobs[0].segments = []
        assert video_edit.hear_state(jobs[0].id)["state"] == "error"  # heard, but nothing said in that part
    finally:
        video_cut.SESSIONS.pop(s.id, None)
        for job in jobs:
            dub.JOBS.pop(job.id, None)


def test_the_ai_rewrites_the_sellers_parts_and_flags_what_it_made_up(monkeypatch):
    """"✨ AI viết lại": free words → the parts as said; "tới hết" = the video's end; a time or a title the seller never
    wrote is pointed out, a missing title stays missing."""
    seen = {}

    async def fake_llm(feature, prompt, **kw):
        seen["prompt"], seen["system"] = prompt, kw.get("system_prompt", "")
        return json.dumps({"parts": [
            {"start": 30, "end": "1:45", "title": "Mở hộp", "subtitle": ""},
            {"start": None, "end": 200, "title": "Review chất vải", "subtitle": "Mặc thử"},
            {"start": 200, "end": None, "title": "", "subtitle": ""},
        ], "problems": ["Không có giờ cho “đoạn nói về giá” nên bỏ qua."]})

    monkeypatch.setattr(video_cut, "run_llm", fake_llm)
    text = "đoạn 1 từ 0:30 tới 1:45 tên mở hộp; đoạn 2 tiếp theo tới 3 phút, review chất vải - mặc thử; đoạn 3 tới hết; đoạn nói về giá"
    out = asyncio.run(video_cut.format_list(text, 250.0))
    assert "4:10" in seen["prompt"] or "04:10" in seen["prompt"]
    assert "CONVERTER" in seen["system"]
    assert out["parts"] == [
        {"start": 30.0, "end": 105.0, "title": "Mở hộp", "subtitle": ""},
        {"start": 105.0, "end": 200.0, "title": "Review chất vải", "subtitle": "Mặc thử"},
        {"start": 200.0, "end": 250.0, "title": "", "subtitle": ""},
    ]
    notes = " ".join(out["notes"])
    assert "đoạn nói về giá" in notes
    assert "03:20" in notes  # 200 s: the seller said "3 phút" (180)
    assert "Đoạn 3 chưa có tiêu đề" in notes
    assert "Tiêu đề không thấy" not in notes  # "mở hộp" / "review chất vải - mặc thử" are the seller's words
    # the video's length not known yet: "to the end" stays open and is said so
    out = asyncio.run(video_cut.format_list(text, 0))
    assert out["parts"][2]["end"] is None and any("tới hết video" in n for n in out["notes"])
    with pytest.raises(video_cut.CutError):
        asyncio.run(video_cut.format_list("   ", 100))


def test_analyse_first_then_each_video_waits_for_its_parts(monkeypatch):
    """"🔍 Phân tích": several videos are downloaded + heard, each then waits (review, no rows) with its length known."""
    monkeypatch.setattr(video_cut, "_pump", lambda: None)
    _, made = video_cut.start(links=["https://youtu.be/a", "https://youtu.be/b"], media=[], analyze=True, how="prompt", prompt="")
    try:
        assert len(made) == 2 and all(s.ask and s.rows == [] for s in made)
        s = made[0]

        def prepared(x):
            x.duration_s, x.prepared, x.heard = 95.0, True, True
            x.segments = [{"start": 1.0, "end": 4.0, "text": "xin chào"}]

        async def no_ai(x):
            raise AssertionError("nothing is suggested until the seller asks")

        monkeypatch.setattr(video_cut, "_prepare", prepared)
        monkeypatch.setattr(video_cut, "suggest", no_ai)
        video_cut._run(s)
        assert s.status == "review" and s.rows == [] and s.error is None and "Đã tải xong" in s.phase
        assert video_cut.public(s, brief=True)["ask"] is True and made[1].status == "queued"
        # the seller types the parts: the card then says "tự cắt"
        monkeypatch.setattr(video_cut, "_source", lambda x: None)
        monkeypatch.setattr(video_cut, "_cut_all", lambda x, rows, base: None)
        video_cut.cut(s, [{"start": 0, "end": 30, "title": "A", "subtitle": "a"}, {"start": 40, "end": 200, "title": "B"}], how="manual")
        assert s.how == "manual" and s.by == "manual" and s.rows[1]["end"] == 95.0 and s.rows[0]["subtitle"] == "a"
    finally:
        for x in made:
            video_cut.SESSIONS.pop(x.id, None)


def test_a_saved_prompt_writes_the_titles_and_a_name_for_the_whole_video(monkeypatch):
    s = _session()
    s.how, s.prompt, s.title_lang = "prompt", video_cut.DEFAULT_PROMPT, "Tây Ban Nha"
    assert video_cut.clean_prompt(video_cut.DEFAULT_PROMPT) == video_cut.DEFAULT_PROMPT  # fits, lines kept
    seen = {}

    async def fake_llm(feature, prompt, **kw):
        seen["prompt"], seen["system"] = prompt, kw["system_prompt"]
        return ('{"name": "La  chica que nadie esperaba", "parts": [{"from": 2, "to": 5, "title": "Ella lo sabía todo"},'
                ' {"from": 7, "to": 10, "title": "El secreto del hombre"}], "note": ""}')

    monkeypatch.setattr(video_cut, "run_llm", fake_llm)
    res = asyncio.run(video_cut.suggest(s))
    assert res["name"] == "La chica que nadie esperaba"
    assert [r["title"] for r in res["rows"]] == ["Ella lo sabía todo", "El secreto del hombre"]
    assert "TITLE LANGUAGE: tiếng Tây Ban Nha" in seen["prompt"] and "70s < thời lượng < 150s" in seen["prompt"]
    assert "as the request below says" in seen["prompt"] and "END OF THE REQUEST" in seen["prompt"]
    assert "title_bottom_N" in seen["system"] and '"name"' in seen["system"]
    # the even split has no name
    s.how = "even"
    assert asyncio.run(video_cut.suggest(s))["name"] == ""


def test_cut_prompts_are_saved_with_the_account(client):
    first = client.get("/api/cut/prompts").json()
    assert len(first) == 1 and first[0]["id"] == "default" and "title_bottom_N" in first[0]["text"]  # the built-in one
    saved = client.put("/api/cut/prompts", json={"prompts": [
        {"id": "default", "name": "  Hook  TikTok ", "text": "Dòng 1\n\n\n\nDòng 2"},
        {"id": "default", "name": "", "text": "Chỉ giữ đoạn hài"}, {"name": "rỗng", "text": "   "}]}).json()
    assert [p["name"] for p in saved] == ["Hook TikTok", "Prompt 2"] and saved[0]["text"] == "Dòng 1\n\nDòng 2"
    assert saved[0]["id"] == "default" and saved[1]["id"] not in ("", "default")
    assert client.get("/api/cut/prompts").json() == saved
    assert client.put("/api/cut/prompts", json={"prompts": []}).json() == []
    assert client.get("/api/cut/prompts").json() == []  # deleting the built-in one sticks


def test_routes_check_what_they_get(client, monkeypatch):
    monkeypatch.setattr(video_cut, "_pump", lambda: None)
    r = client.post("/api/cut/sessions", json={"links": [], "media": []})
    assert r.status_code == 400 and "link" in r.json()["detail"]
    r = client.post("/api/cut/sessions", json={"links": ["https://youtu.be/abc"], "how": "prompt", "prompt": "  "})
    assert r.status_code == 400 and "yêu cầu" in r.json()["detail"]
    # a look preset that is gone is an error, not a silent raw cut
    r = client.post("/api/cut/sessions", json={"links": ["https://youtu.be/abc"], "look_preset_id": 9999})
    assert r.status_code == 404 and "mẫu" in r.json()["detail"].lower()
    look = client.post("/api/dub/decor/presets", json={"kind": "look", "name": "Dọc 9:16", "data": {
        "layout": {"canvas": {"aspect": "9:16", "fit": "grid"}}, "style": "box_yellow"}}).json()
    r = client.post("/api/cut/sessions", json={"links": ["xem nè https://youtu.be/abc nha", "https://youtu.be/def"],
                                              "how": "even", "min_s": 15, "max_s": 30, "look_preset_id": look["id"]})
    assert r.status_code == 201, r.text
    body = r.json()
    try:
        assert len(body["sessions"]) == 2 and {x["run_id"] for x in body["sessions"]} == {body["run_id"]}
        assert body["sessions"][0]["url"] == "https://youtu.be/abc" and body["sessions"][0]["status"] == "queued"
        assert all(x["look"]["layout"]["canvas"]["aspect"] == "9:16" for x in body["sessions"])
        assert client.get("/api/dub/decor/presets?kind=look").json()[0]["uses"] == 1
        listed = client.get("/api/cut/sessions").json()
        assert {x["id"] for x in body["sessions"]} <= {x["id"] for x in listed}
        sid = body["sessions"][0]["id"]
        assert client.post(f"/api/cut/sessions/{sid}/cut", json={"rows": [{"start": 0, "end": 10}]}).status_code == 400
        assert client.post(f"/api/cut/sessions/{sid}/stop").json()["status"] == "error"
        # a queued one is not deleted (stop it first)
        d = client.post("/api/cut/sessions/delete", json={"ids": [body["sessions"][1]["id"]]}).json()
        assert not d["deleted"] and "dừng" in d["skipped"][0]["reason"]
        client.post(f"/api/cut/sessions/{body['sessions'][1]['id']}/stop")
        d = client.post("/api/cut/sessions/delete", json={"ids": [x["id"] for x in body["sessions"]]}).json()
        assert sorted(d["deleted"]) == sorted(x["id"] for x in body["sessions"])
    finally:
        for x in body["sessions"]:
            video_cut.SESSIONS.pop(x["id"], None)
        client.delete(f"/api/dub/decor/presets/{look['id']}")


def test_the_cut_feature_unlocks_the_editor_routes_it_needs():
    from flowboard import plans

    assert plans.feature_for("POST", "/api/dub/jobs/0a1b2c3d4e5f/render") == ("dub", "cut")
    assert plans.feature_for("GET", "/api/dub/jobs/0a1b2c3d4e5f/filmstrip.jpg") == ("dub", "cut")
    assert plans.feature_for("POST", "/api/dub/background") == ("dub", "cut")
    assert plans.feature_for("POST", "/api/dub/jobs") == ("dub",)
    assert plans.feature_for("GET", "/api/cut/sessions") == ("cut",)
    assert "cut" in plans.FEATURE_KEYS


def test_the_assistant_cuts_videos():
    from flowboard.services import assistant

    out = assistant.parse_answer('{"reply": "ok", "actions": [{"tool": "cut_video", "args": {"urls": ["https://youtu.be/x"], '
                                 '"prompt": "mỗi đoạn một mẹo", "max_parts": 99}}]}')
    a = out["actions"][0]
    assert a["tool"] == "cut_video" and a["args"]["how"] == "prompt" and a["args"]["max_parts"] == 30
    assert a["args"]["min_s"] == 30 and a["args"]["max_s"] == 60
    q = assistant.parse_answer('{"reply": "ok", "actions": [{"tool": "cut_video", "args": {"urls": []}}]}')
    assert not q["actions"] and "link" in q["reply"]
    assert "Cắt" in assistant._plan_summary(out["actions"], {"channels": [], "products": []})[0]


def test_a_length_typed_in_minutes_cuts_exact_parts_and_the_last_takes_the_rest():
    """"Tuỳ chỉnh": 5 minutes a part on a 30:52 video = six parts of 5:00 and a last one of 0:52."""
    s = _session(seconds=1851.9, lines=0) if False else video_cut.Session(id="c0ffee0000c1", run_id="r", duration_s=1851.9, prepared=True)
    s.min_s, s.max_s = video_cut.normalize_lengths(300, 300)
    assert (s.min_s, s.max_s) == (300.0, 300.0)
    rows = video_cut.even_rows(s)
    assert [(r["start"], r["end"]) for r in rows] == [(i * 300.0, (i + 1) * 300.0) for i in range(6)] + [(1800.0, 1851.9)]
    # a tail too short to be a video joins the part before it; a cut moves to a pause near it
    s.duration_s = 601.0
    assert [(r["start"], r["end"]) for r in video_cut.even_rows(s)] == [(0.0, 300.0), (300.0, 601.0)]
    s.duration_s, s.segments = 700.0, [{"start": 290.0, "end": 298.6, "text": "a"}, {"start": 299.4, "end": 310.0, "text": "b"}]
    assert video_cut.even_rows(s)[0]["end"] == 299.0
    assert "about 300 seconds" in video_cut.ai_prompt(s)
    # the presets keep their old meaning
    assert video_cut.normalize_lengths(30, 60) == (30.0, 60.0) and video_cut.normalize_lengths(30, 31) == (30.0, 35.0)
