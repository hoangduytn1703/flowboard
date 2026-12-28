"""28/12: what made "link → parts → edit → export → save" slow without a dub: downloads one after another, Whisper
fighting the exports for the processor, every file sent to a full bucket, finished videos hashed, parts encoded twice."""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from flowboard.services import dub, dub_split, file_store, video_cut, video_fetch, zip_save

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="needs ffmpeg")


def _until(pred, seconds: float = 20.0) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


@pytest.fixture
def cutting(client, tmp_path, monkeypatch):
    """Sessions of their own; a download / a hearing goes on until the test lets it."""
    monkeypatch.setattr(video_cut, "SESSIONS", {})
    monkeypatch.setattr(video_cut, "_DOWNLOADING", set())
    monkeypatch.setattr(video_cut, "_root", lambda: tmp_path / "cut")
    state = {"loading": set(), "hearing": set(), "most_hearing": 0, "gates": {}, "hear": threading.Event(), "fail": set()}
    lock = threading.Lock()

    def fetch(url, media_id, out_dir, **kw):
        with lock:
            state["loading"].add(url)
            gate = state["gates"].setdefault(url, threading.Event())
        gate.wait(20)
        with lock:
            state["loading"].discard(url)
        if url in state["fail"]:
            raise video_fetch.FetchError("Sign in to confirm you're not a bot")
        path = Path(out_dir) / f"{media_id}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"v")
        return path, url[-6:]

    def hear(s, *, progress, stop, behind=False):
        with lock:
            state["hearing"].add(s.url)
            state["most_hearing"] = max(state["most_hearing"], len(state["hearing"]))
        state["hear"].wait(20)
        with lock:
            state["hearing"].discard(s.url)
        s.heard = True

    class Info:
        duration, width, height, has_audio = 90.0, 1280, 720, True

    async def suggest(s):
        return {"rows": [{"start": 0, "end": 30, "title": "a"}], "by": "ai", "note": ""}

    monkeypatch.setattr(video_fetch, "fetch_video", fetch)
    monkeypatch.setattr(video_cut, "probe_clip", lambda p: Info)
    monkeypatch.setattr(video_cut, "_hear", hear)
    monkeypatch.setattr(video_cut, "hear_later", lambda s: s)
    monkeypatch.setattr(video_cut, "suggest", suggest)
    state["open"] = lambda *urls: [state["gates"].setdefault(u, threading.Event()).set() for u in urls]
    yield state
    state["hear"].set()
    for g in state["gates"].values():
        g.set()


def test_a_few_links_download_side_by_side_three_a_site(cutting):
    yt = [f"https://www.youtube.com/watch?v=aaaaaaaaa{i}" for i in range(5)]
    tk = [f"https://www.tiktok.com/@a/video/{i}" for i in range(4)]
    _, made = video_cut.start(links=yt + tk, media=[], quick=True)
    _until(lambda: len(cutting["loading"]) == 6)
    time.sleep(0.2)
    assert cutting["loading"] == {*yt[:3], *tk[:3]}
    assert made[3].status == "queued" and made[3].phase.startswith("Chờ đến lượt")
    cutting["fail"].add(yt[0])
    cutting["open"](yt[0])  # one that fails leaves its place too
    _until(lambda: yt[3] in cutting["loading"] and made[0].status == "error")
    assert yt[4] not in cutting["loading"] and tk[3] not in cutting["loading"]
    cutting["open"](*yt, *tk)
    _until(lambda: all(s.status == "review" for s in made[1:]))
    assert not video_cut._DOWNLOADING and all(s.prepared for s in made[1:])


def test_the_words_are_still_heard_one_video_at_a_time(cutting):
    links = [f"https://www.tiktok.com/@b/video/{i}" for i in range(3)]
    _, made = video_cut.start(links=links, media=[], how="ai", review=True)
    _until(lambda: len(cutting["loading"]) == 3)
    cutting["open"](*links)
    _until(lambda: len(cutting["hearing"]) == 1 and sum(s.status == "queued" and s.prepared for s in made) == 2)
    assert all("Đã tải xong" in s.phase for s in made if s.status == "queued")
    cutting["hear"].set()
    _until(lambda: all(s.status == "review" for s in made))
    assert cutting["most_hearing"] == 1


def test_hearing_behind_the_page_lets_the_exports_go_first(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(dub, "status", lambda: {"available": True})
    monkeypatch.setattr(dub, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(dub, "_extract_wav", lambda *a: None)

    def runner(step, wav, out, *a, **kw):
        seen.append(kw["low_priority"])
        Path(out).write_text('{"language": "vi", "segments": []}', encoding="utf-8")

    class Info:
        duration, has_audio = 9.0, True

    monkeypatch.setattr(dub, "_runner", runner)
    monkeypatch.setattr(video_cut, "_source", lambda s: tmp_path / "v.mp4")
    monkeypatch.setattr(video_cut, "probe_clip", lambda p: Info)
    monkeypatch.setattr(video_cut, "persist", lambda s: None)
    s = video_cut.Session(id="h1", run_id="r", prepared=True)
    s.work = tmp_path / "w"
    monkeypatch.setattr(video_cut, "SESSIONS", {"h1": s})
    video_cut._hear_bg(s)
    s.heard = False
    video_cut._hear(s, progress=lambda p: None, stop=lambda: False)  # the seller waits for this one
    assert seen == [True, False] and s.hear == "done"


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    from flowboard import config

    monkeypatch.setattr(config, "STORAGE_DIR", tmp_path)
    sent: list[str] = []
    state = {"full": True, "sent": sent}

    class Client:
        def put_object(self, Bucket, Key, Body):
            sent.append(Key)
            if state["full"]:
                raise RuntimeError("Cannot upload files, storage cap exceeded.")

    monkeypatch.setattr(file_store, "client", lambda: Client())
    monkeypatch.setattr(file_store, "enabled", lambda: True)
    monkeypatch.setattr(file_store, "_bucket", lambda: "b")
    monkeypatch.setattr(file_store, "key_for", lambda p: "u/media/" + Path(p).name)
    file_store.reset()
    yield state
    file_store.reset()


def _file(tmp_path: Path, name: str) -> Path:
    p = tmp_path / "media" / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(b"x")
    return p


def test_a_full_bucket_is_asked_once_and_gets_the_files_after_the_reset(bucket, tmp_path, monkeypatch):
    files = [_file(tmp_path, f"{i}.mp4") for i in range(4)]
    for f in files[:3]:
        file_store.queue_upload(f)
    file_store.wait_idle()
    assert bucket["sent"] == ["u/media/0.mp4"] and file_store.status()["uploads_paused"]
    bucket["full"] = False
    monkeypatch.setattr(file_store, "_uploads_paused_until", time.time() - 1)
    file_store.queue_upload(files[3])
    file_store.wait_idle()
    assert sorted(bucket["sent"][1:]) == [f"u/media/{i}.mp4" for i in range(4)]


def test_the_long_source_of_a_cut_stays_on_this_machine(bucket, tmp_path):
    bucket["full"] = False
    source, part = _file(tmp_path, "source.mp4"), _file(tmp_path, "part.mp4")
    file_store.keep_local(source)
    file_store.keep_local(_file(tmp_path, "second.mp4"))
    for f in (source, part):
        file_store.queue_upload(f)
    file_store.wait_idle()
    assert bucket["sent"] == ["u/media/part.mp4"]  # (also after a restart: the list is a file)
    source.unlink()
    file_store.keep_local(part)
    assert file_store._local_only() == {"second.mp4", "part.mp4"}


@needs_ffmpeg
def test_a_part_never_exported_is_encoded_when_it_is_saved(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=9", "-f", "lavfi", "-i",
                    "sine=frequency=330:duration=9", "-c:v", "libx264", "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(src)], check=True)
    piece, exact = tmp_path / "piece.mp4", tmp_path / "exact.mp4"
    assert dub_split._cut_copy(FFMPEG, src, 3.7, 7.7, piece, "flowboard-cut:abc")
    dub_split._cut(FFMPEG, src, 3.7, 7.7, exact, "flowboard-cut:abc")
    assert dub_split.is_copied(piece) and not dub_split.is_copied(exact) and dub_split.outgoing(exact) == exact

    job = zip_save.ZipJob(id="z", ids=[], media=[], target="", page="", owner="")
    (_, _, out), (_, _, same) = zip_save._finished(job, [(1, "a.mp4", piece), (2, "b.mp4", exact)])
    assert same == exact and out != piece and not dub_split.is_copied(out)

    def shown(path: Path) -> list[bytes]:
        # -ignore_editlist: what a player that does not know edit lists shows
        raw = subprocess.run([FFMPEG, "-v", "error", "-ignore_editlist", "1", "-i", str(path), "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                             capture_output=True, check=True).stdout
        return [raw[i:i + 320 * 180] for i in range(0, len(raw), 320 * 180)]

    def far(a: bytes, b: bytes) -> float:
        return sum(abs(x - y) for x, y in zip(a[::7], b[::7])) / len(a[::7])

    a, b = shown(out), shown(exact)
    assert len(a) == len(b) == 120 and len(shown(piece)) > 130  # the piece itself has the lead-in
    assert all(far(a[i], b[i]) < 5 for i in (0, 60, 119))
    made = out.stat().st_mtime_ns
    assert dub_split.outgoing(piece) == out and out.stat().st_mtime_ns == made  # saved twice, encoded once


def test_an_export_is_not_hashed(tmp_path, monkeypatch):
    monkeypatch.setattr(dub, "file_sha256", lambda p: pytest.fail("read the whole video again"))
    f = tmp_path / "v.mp4"
    f.write_bytes(b"abc")
    job = dub.Job(id="j", url=None, source_media_id="m")
    dub._record_output(job, f, "out")
    assert job.outputs[0]["media_id"] == "out" and job.outputs[0]["size"] == 3
