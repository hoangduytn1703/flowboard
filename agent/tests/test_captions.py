"""A YouTube video's own captions instead of hearing it (services/captions + video_cut)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from flowboard.services import captions, dub, video_cut, video_fetch


def _auto(*rows):
    """YouTube's own captions: [(start ms, dur ms, [(offset, text)…])…]"""
    ev = [{"tStartMs": 0, "dDurationMs": 99000, "id": 1}]
    for start, dur, words in rows:
        ev.append({"tStartMs": start, "dDurationMs": dur, "segs": [{"utf8": w, **({"tOffsetMs": o} if o else {})} for o, w in words]})
        ev.append({"tStartMs": start + dur - 10, "dDurationMs": 10, "aAppend": 1, "segs": [{"utf8": "\n"}]})
    return {"events": ev}


def test_youtubes_own_captions_become_sentences_without_the_marks():
    data = _auto((480, 5000, [(0, "How"), (300, " many"), (600, " fit?"), (2000, " All"), (2300, " of")]),
                 (3100, 4000, [(0, "them."), (900, " >> No."), (1500, " [music]")]),
                 (9000, 2000, [(0, "Bye")]))
    assert [(x["start"], x["text"]) for x in captions.lines(data)] == [(0.48, "How many fit?"), (2.48, "All of them."), (4.0, "No."), (9.0, "Bye")]
    out = captions.lines(data)
    assert all(a["end"] <= b["start"] and a["end"] > a["start"] for a, b in zip(out, out[1:]))


def test_speech_without_punctuation_is_still_cut_into_short_lines():
    words = [(i * 400, f" word{i}") for i in range(60)]
    out = captions.lines(_auto((0, 24000, words)))
    assert len(out) >= 4 and all(x["end"] - x["start"] <= 7.5 for x in out)
    zh = captions.lines(_auto((0, 30000, [(i * 300, "你") for i in range(90)])))
    assert len(zh) > 3 and " " not in zh[0]["text"]


def test_an_uploaders_blocks_are_kept_and_never_overlap():
    data = {"events": [{"tStartMs": 1000, "dDurationMs": 3000, "segs": [{"utf8": "First row\nsecond row"}]},
                       {"tStartMs": 3500, "dDurationMs": 2000, "segs": [{"utf8": "♪ la la ♪"}]}]}
    assert captions.lines(data) == [{"start": 1.0, "end": 3.5, "text": "First row second row"}, {"start": 3.5, "end": 5.5, "text": "la la"}]


def _f(url):
    return [{"ext": "vtt", "url": "no"}, {"ext": "json3", "url": url}]


def test_only_the_spoken_language_counts():
    auto = {"en": _f("auto-en"), "vi": _f("translated"), "en-orig": _f("orig")}
    assert captions.pick_track({"language": "en-US", "subtitles": {"vi": _f("vi")}, "automatic_captions": auto}) == ("en", "orig")
    assert captions.pick_track({"language": "en", "subtitles": {"en-GB": _f("own")}, "automatic_captions": auto}) == ("en", "own")
    assert captions.pick_track({"subtitles": {"ja": _f("ja")}, "automatic_captions": {}}) == ("ja", "ja")
    # subtitles in other languages only: which one is spoken is anyone's guess
    assert captions.pick_track({"subtitles": {"ja": _f("ja"), "vi": _f("vi")}, "automatic_captions": {}}) == ("", "")
    assert captions.pick_track({"language": "ko", "subtitles": {"live_chat": _f("x")}, "automatic_captions": {"vi": _f("t")}}) == ("", "")


def test_the_form_learns_whether_a_link_has_captions(client, monkeypatch):
    asked = []
    ok = '"playabilityStatus":{"status":"OK"},"lengthSeconds":"529",'

    class Res:
        def __init__(self, text, code=200):
            self.text, self.status_code = text, code

    pages = {"aaaaaaaaaaa": Res(ok + '"captionTracks":[{"languageCode":"vi","x":"]"},{"languageCode":"en-US","kind":"asr"}],"z":1'),
             "bbbbbbbbbbb": Res(ok), "ccccccccccc": Res("busy", 429)}

    def get(url, **kw):
        asked.append(url[-11:])
        return pages[url[-11:]]

    monkeypatch.setattr(captions, "_seen", {})
    monkeypatch.setattr(captions.httpx, "get", get)
    look = lambda url: client.get("/api/cut/captions", params={"url": url}).json()  # noqa: E731
    assert look("https://youtu.be/aaaaaaaaaaa?si=1") == {"known": True, "has": True, "language": "en", "duration_s": 529}
    assert look("https://www.youtube.com/watch?app=desktop&v=aaaaaaaaaaa")["has"] and asked == ["aaaaaaaaaaa"]  # asked once
    assert look("https://www.youtube.com/shorts/bbbbbbbbbbb") == {"known": True, "has": False, "language": "", "duration_s": 529}
    assert not look("https://m.youtube.com/watch?v=ccccccccccc")["known"] and not look("https://m.youtube.com/watch?v=ccccccccccc")["known"]
    assert asked[2:] == ["ccccccccccc"] * 2  # "did not say" is not kept
    assert not look("https://www.tiktok.com/@a/video/1")["known"] and len(asked) == 4


@pytest.fixture
def cutting(client, tmp_path, monkeypatch):
    monkeypatch.setattr(video_cut, "SESSIONS", {})
    monkeypatch.setattr(video_cut, "_DOWNLOADING", set())
    monkeypatch.setattr(video_cut, "_root", lambda: tmp_path / "cut")
    state = {"infos": [], "heard": [], "lines": [{"start": 0.0, "end": 4.0, "text": "from youtube"}, {"start": 40.0, "end": 44.0, "text": "later"}],
             "go": threading.Event()}

    def fetch(url, media_id, out_dir, *, info_path=None, **kw):
        state["infos"].append(info_path)
        if info_path is not None:
            info_path.write_text(json.dumps({"language": "en"}), encoding="utf-8")
        path = Path(out_dir) / f"{media_id}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"v")
        return path, "t"

    def runner(step, wav, out, *a, **kw):
        state["go"].wait(20)
        state["heard"].append(wav)
        Path(out).write_text('{"language": "en", "segments": [{"start": 0, "end": 5, "text": "from whisper"}]}', encoding="utf-8")

    class Info:
        duration, width, height, has_audio = 90.0, 1280, 720, True

    async def suggest(s):
        return {"rows": [{"start": 0, "end": 30, "title": s.segments[0]["text"]}], "by": "ai", "note": ""}

    monkeypatch.setattr(video_fetch, "fetch_video", fetch)
    monkeypatch.setattr(captions, "from_info", lambda p: {"language": "en", "segments": list(state["lines"])} if state["lines"] else None)
    monkeypatch.setattr(video_cut, "probe_clip", lambda p: Info)
    monkeypatch.setattr(video_cut, "suggest", suggest)
    monkeypatch.setattr(dub, "status", lambda: {"available": True})
    monkeypatch.setattr(dub, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(dub, "_extract_wav", lambda *a: None)
    monkeypatch.setattr(dub, "_runner", runner)
    yield state
    state["go"].set()


def _until(pred, seconds: float = 10.0) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


YT = "https://www.youtube.com/watch?v=aaaaaaaaaaa"


def test_a_captioned_video_is_not_heard_and_the_ai_picks_from_its_captions(client, cutting):
    r = client.post("/api/cut/sessions", json={"links": [YT], "how": "ai", "review": True}).json()
    s = video_cut.SESSIONS[r["sessions"][0]["id"]]
    _until(lambda: s.status == "review")
    assert s.rows[0]["title"] == "from youtube" and s.words == "captions" and s.heard and not cutting["heard"]
    assert not cutting["infos"][0].exists()  # the info (1 MB) is not kept
    assert client.get(f"/api/cut/sessions/{s.id}").json()["words"] == "captions"


@pytest.mark.parametrize("why", ["asked", "none", "tiktok"])
def test_it_is_heard_when_asked_or_without_captions(cutting, why):
    cutting["go"].set()
    if why == "none":
        cutting["lines"] = []
    url = "https://www.tiktok.com/@a/video/1" if why == "tiktok" else YT
    _, (s,) = video_cut.start(links=[url], media=[], how="ai", review=True, listen=[YT] if why == "asked" else [])
    _until(lambda: s.status == "review")
    assert s.rows[0]["title"] == "from whisper" and s.words == "" and len(cutting["heard"]) == 1
    assert (cutting["infos"][0] is None) == (why != "none")


def test_each_link_has_its_own_answer(client, cutting):
    cutting["go"].set()
    other = YT[:-1] + "b"
    r = client.post("/api/cut/sessions", json={"links": [YT, f"look at this {other}"], "listen": [other], "how": "ai", "review": True}).json()
    a, b = (video_cut.SESSIONS[x["id"]] for x in r["sessions"])
    _until(lambda: a.status == b.status == "review")
    assert (a.words, a.rows[0]["title"]) == ("captions", "from youtube") and (b.words, b.rows[0]["title"]) == ("", "from whisper")


def test_hearing_it_again_keeps_the_captions_in_use_until_it_is_done(client, cutting, monkeypatch):
    _, (s,) = video_cut.start(links=[YT], media=[], quick=True)
    _until(lambda: s.status == "review")
    jobs = {}
    for k, text in (("same", None), ("edited", "my own words")):
        lines = video_cut.part_lines(s, 0, 30)
        if text:
            lines[0].text = text
        jobs[k] = dub.Job(id=k, url=None, source_media_id="m", kind="cut", status="done", segments=lines)
    s.parts = [{"job_id": k, "start": 0, "end": 30} for k in jobs]
    monkeypatch.setattr(dub, "find_job", jobs.get)
    monkeypatch.setattr(dub, "persist", lambda j: None)

    assert client.post(f"/api/cut/sessions/{s.id}/hear", json={"on": True}).json()["hear"] == "done"  # nothing to do
    client.post(f"/api/cut/sessions/{s.id}/hear", json={"on": True, "again": True})
    _until(lambda: s.hear in ("wait", "run"))
    assert s.segments[0]["text"] == "from youtube"
    r = client.post(f"/api/cut/sessions/{s.id}/suggest", json={"how": "ai"})  # the AI does not wait
    assert r.status_code == 200 and r.json()["rows"][0]["title"] == "from youtube"
    cutting["go"].set()
    _until(lambda: s.hear == "done")
    assert s.words == "" and [x["text"] for x in s.segments] == ["from whisper"]
    assert jobs["same"].segments[0].text == "from whisper" and jobs["edited"].segments[0].text == "my own words"


def test_captions_that_cannot_be_read_mean_none(tmp_path, monkeypatch):
    p = tmp_path / "x.info.json"
    p.write_text(json.dumps({"language": "en", "automatic_captions": {"en-orig": _f("https://y/x")}}), encoding="utf-8")

    def refused(*a, **k):
        raise captions.httpx.ConnectError("no")

    monkeypatch.setattr(captions.httpx, "get", refused)
    assert captions.from_info(p) is None and captions.from_info(tmp_path / "missing") is None
