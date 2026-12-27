"""Exports that only draw the picture again run side by side; one asked again while it waits or runs takes the
newest settings; the parts of a cut video are cut several at once (27/12)."""
import threading
import time

import pytest

from flowboard.services import dub, dub_split


def _part(tmp_path, jid: str, at: float, **kw) -> dub.Job:
    src = tmp_path / f"{jid}.mp4"
    src.write_bytes(b"x")
    job = dub.Job(id=jid, url=None, source_media_id=jid, status="queued", kind="cut", mode="sub", sub_lang="none",
                  started_at=at, work=tmp_path / jid, **kw)
    job.src_path = src
    job._render_only = True
    return job


@pytest.fixture
def queue(monkeypatch):
    jobs: dict[str, dub.Job] = {}
    started: list[tuple[str, bool]] = []
    monkeypatch.setattr(dub, "JOBS", jobs)
    monkeypatch.setattr(dub, "FEEDER", None)
    monkeypatch.setattr(dub, "render_parallel", lambda: 3)
    monkeypatch.setattr(dub, "_launch", lambda job, render: started.append((job.id, render)))
    return jobs, started


def test_quick_exports_run_side_by_side_and_a_full_job_one_at_a_time(queue, tmp_path):
    jobs, started = queue
    for i in range(5):
        jobs[f"q{i}"] = _part(tmp_path, f"q{i}", 100 + i)
    full_a = dub.Job(id="fa", url="https://x.y/a", source_media_id=None, status="queued", started_at=90, work=tmp_path / "fa")
    full_b = dub.Job(id="fb", url="https://x.y/b", source_media_id=None, status="queued", started_at=200, work=tmp_path / "fb")
    jobs["fa"], jobs["fb"] = full_a, full_b
    dub._pump()
    # the oldest full job (Whisper / the voice: one at a time) and three exports next to it
    assert started == [("fa", False), ("q0", True), ("q1", True), ("q2", True)]
    assert full_a.status == "running" and [jobs[f"q{i}"].status for i in range(5)] == ["rendering"] * 3 + ["queued"] * 2
    assert jobs["q3"].phase == "Chờ đến lượt" and "1 video trước" in jobs["q4"].phase and "2 video trước" in full_b.phase
    dub._pump()
    assert len(started) == 4  # nothing more fits
    jobs["q0"].status = "done"  # one export ends: the next takes its place, the second full job still waits
    jobs["q0"]._quick = False
    dub._pump()
    assert started[-1] == ("q3", True) and full_b.status == "queued"
    full_a.status = "done"
    dub._pump()
    assert started[-1] == ("fb", False)


def test_a_dub_that_must_read_its_voice_again_is_not_a_quick_export(tmp_path):
    job = _part(tmp_path, "v1", 1)
    assert dub._quick_export(job) is True
    job.engine = "remotion"
    assert dub._quick_export(job) is False  # Remotion draws with a browser: the careful lane
    job.engine, job.mode, job.kind = "ass", "dub", ""
    job.segments = [dub.Segment(0, 1, "a", "A")]
    assert dub._quick_export(job) is False  # no voice.wav yet: the voice is read first
    job._render_only = False
    job.mode = "sub"
    assert dub._quick_export(job) is False  # a first full run


def test_an_export_asked_again_while_it_waits_or_runs_takes_what_was_asked_last(queue, tmp_path, monkeypatch):
    jobs, started = queue
    monkeypatch.setattr(dub, "render_parallel", lambda: 1)
    a, b = _part(tmp_path, "a", 1), _part(tmp_path, "b", 2)
    jobs["a"], jobs["b"] = a, b
    dub._pump()
    assert a.status == "rendering" and b.status == "queued"
    # waiting: changed where it waits, still one turn in the queue
    look = {"y": 0.5, "canvas": {"aspect": "9:16", "fit": "black"}}
    dub.render_job(b, lines=None, voice=None, style=None, keep_bgm=None, name=None, layout=look)
    assert b.status == "queued" and b.layout["canvas"]["aspect"] == "9:16" and started == [("a", True)]
    # being exported: told to stop, and exported again with the new look once that run has ended
    before = a.started_at
    dub.render_job(a, lines=None, voice=None, style=None, keep_bgm=None, name=None, layout=look)
    assert a.status == "rendering" and a.stop is True and a._again["layout"] == look and a.started_at >= before
    assert a.layout.get("canvas") is None  # nothing changes under the encoder that is still running

    def stopped(job):
        raise dub.DubError(dub.STOPPED)

    monkeypatch.setattr(dub, "_render", stopped)
    dub._run_job(a, True)  # the stopped run ends → back in the queue with the new look, no error left on it
    assert a.error is None and a.stop is False and a._again is None and a.layout["canvas"]["aspect"] == "9:16"
    assert a.status in ("queued", "rendering") and b.status in ("queued", "rendering")
    assert [x for x, _ in started[1:]] == ["b"]  # b was first in line; a waits behind it again


def test_the_parts_of_a_video_are_cut_side_by_side_and_taken_in_order(monkeypatch, tmp_path):
    from flowboard.services import media as media_service

    monkeypatch.setattr(media_service, "MEDIA_CACHE_DIR", tmp_path)
    monkeypatch.setattr(dub, "render_parallel", lambda: 3)
    live, peak, lock = [0], [0], threading.Lock()

    def fake_cut(ffmpeg, src, start, end, dst, tag, stop=None):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        try:
            for _ in range(20):
                if stop is not None and stop():
                    raise dub_split.SplitError("Đã dừng theo yêu cầu")
                time.sleep(0.01)
            if start == 99:
                raise dub_split.SplitError("ffmpeg cắt lỗi: hỏng")
            dst.write_bytes(b"part")
        finally:
            with lock:
                live[0] -= 1

    monkeypatch.setattr(dub_split, "_cut", fake_cut)
    rows = [{"start": float(i * 10), "end": float(i * 10 + 9)} for i in range(5)]
    cuts = dub_split.PartCuts("ffmpeg", tmp_path / "src.mp4", rows, "tag")
    taken = [cuts.wait(k) for k in range(5)]
    cuts.close(False)
    assert peak[0] == 3 and [p.is_file() for _, p in taken] == [True] * 5 and len({m for m, _ in taken}) == 5

    # one part fails: its error comes out at its turn, the cuts still running are stopped, files nobody took go
    rows = [{"start": 0.0, "end": 9.0}, {"start": 99.0, "end": 108.0}] + [{"start": float(i * 10), "end": float(i * 10 + 9)} for i in range(2, 8)]
    cuts = dub_split.PartCuts("ffmpeg", tmp_path / "src.mp4", rows, "tag")
    first = cuts.wait(0)
    with pytest.raises(dub_split.SplitError):
        cuts.wait(1)
    cuts.close(True)
    time.sleep(0.5)  # remove_soon deletes shortly after
    assert first[1].is_file() and not any(p.is_file() for p in cuts.paths[1:])


def test_the_card_takes_its_slots_and_the_processor_the_encodes_beyond(monkeypatch):
    from flowboard.services import video_export as ve

    monkeypatch.setattr(ve, "_nvenc_available", lambda ffmpeg: True)
    monkeypatch.delenv("FLOWBOARD_NVENC_SLOTS", raising=False)
    assert ve.card_slots() == 6  # a batch's three exports + three cuts all stay on the card
    monkeypatch.setenv("FLOWBOARD_NVENC_SLOTS", "2")
    monkeypatch.setattr(ve, "_card_busy", 0)
    with ve.tool_encoder("ffmpeg") as a, ve.tool_encoder("ffmpeg") as b, ve.tool_encoder("ffmpeg") as c:
        assert ve.is_nvenc(a) and ve.is_nvenc(b) and c == ve.CPU_ENCODE_ARGS  # past the slots: the processor
    assert ve._card_busy == 0
    with ve.tool_encoder("ffmpeg") as a:
        assert ve.is_nvenc(a)  # a slot given back is taken again
    monkeypatch.setattr(ve, "_nvenc_available", lambda ffmpeg: False)
    with ve.tool_encoder("ffmpeg") as a:
        assert a == ve.CPU_ENCODE_ARGS and ve._card_busy == 0  # no card: the processor, nothing counted


def _frames(ffmpeg, src, graph, at, size, extra=()):
    """(frame count, the frame at ``at`` seconds as rgb24 bytes) of ``src`` through ``graph`` → [v]."""
    import subprocess

    out = subprocess.run([ffmpeg, "-v", "error", "-i", str(src), *extra, "-filter_complex", graph, "-map", "[v]", "-f", "framecrc", "-"],
                         capture_output=True, timeout=120)
    assert out.returncode == 0, out.stderr.decode("utf-8", "replace")[-400:]
    count = sum(1 for line in out.stdout.decode().splitlines() if line and not line.startswith("#"))
    shot = subprocess.run([ffmpeg, "-v", "error", "-i", str(src), *extra, "-filter_complex", graph + f";[v]trim=start={at},setpts=PTS-STARTPTS[o]",
                           "-map", "[o]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=120)
    assert shot.returncode == 0 and len(shot.stdout) == size[0] * size[1] * 3, shot.stderr.decode("utf-8", "replace")[-400:]
    return count, shot.stdout


def test_a_background_that_never_changes_is_drawn_once_and_looks_the_same(tmp_path):
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg not installed")
    src = tmp_path / "src.mp4"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-pix_fmt", "yuv420p", str(src)], check=True)
    pic = tmp_path / "bg.png"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x2255aa:s=400x300", "-frames:v", "1", str(pic)], check=True)

    def close(a: bytes, b: bytes) -> bool:
        return max(abs(x - y) for x, y in zip(a[::7], b[::7])) <= 6  # the same picture (colour conversion aside)

    # the grid: painted on every frame before, drawn once and repeated now — same frames, same count
    canvas = dub.normalize_canvas({"aspect": "9:16", "fit": "grid"})
    w, h = dub.canvas_size(320, 180, {"canvas": canvas})
    slow = dub.canvas_filter(canvas, 320, 180, w, h, "[0:v]", "[v]")
    fast = dub.canvas_filter(canvas, 320, 180, w, h, "[0:v]", "[v]", fps="30")
    assert "drawbox" in slow and "drawbox" not in fast and "loop=loop=-1" in fast
    (n1, f1), (n2, f2) = _frames(ffmpeg, src, slow, 1.0, (w, h)), _frames(ffmpeg, src, fast, 1.0, (w, h))
    assert n1 == n2 == 60 and close(f1, f2)

    # an uploaded picture: scaled once instead of on every frame
    canvas = dub.normalize_canvas({"aspect": "9:16", "fit": "image", "media_id": "x"})
    extra = ("-loop", "1", "-i", str(pic))
    slow = dub.canvas_filter(canvas, 320, 180, w, h, "[0:v]", "[v]", bg_index=1)
    fast = dub.canvas_filter(canvas, 320, 180, w, h, "[0:v]", "[v]", bg_index=1, fps="30", bg_still=True)
    assert "[cv_base]" in slow and "[cv_base]" not in fast
    (n1, f1), (n2, f2) = _frames(ffmpeg, src, slow, 1.0, (w, h), extra), _frames(ffmpeg, src, fast, 1.0, (w, h), extra)
    assert n1 == n2 == 60 and close(f1, f2)
    # a background video still moves: it keeps the old way
    assert dub.canvas_filter(canvas, 320, 180, w, h, "[0:v]", "[v]", bg_index=1, fps="30", bg_still=False) == slow


def test_a_piece_cut_by_stream_copy_is_the_same_frames_as_the_exact_cut(tmp_path):
    """The raw piece under a template is copied, not encoded: ffmpeg must read the same pictures from it as from
    the exact cut (the edit list hides the lead-in from the key frame before), with sound from the same moment."""
    import shutil
    import subprocess

    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if ffmpeg is None or ffprobe is None:
        pytest.skip("ffmpeg not installed")
    src = tmp_path / "src.mp4"  # h264 with B-frames, a key frame every 2 s, aac
    subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=12", "-f", "lavfi", "-i",
                    "sine=frequency=330:duration=12", "-c:v", "libx264", "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(src)], check=True)
    assert dub_split.copy_ready(src)
    start, end = 3.7, 9.7  # neither on a key frame
    copy, exact = tmp_path / "copy.mp4", tmp_path / "exact.mp4"
    assert dub_split._cut_copy(ffmpeg, src, start, end, copy, "tag") is True
    subprocess.run([ffmpeg, "-y", "-v", "error", "-ss", f"{start}", "-i", str(src), "-t", f"{end - start}", "-c:v", "libx264",
                    "-crf", "8", "-pix_fmt", "yuv420p", "-c:a", "aac", str(exact)], check=True)

    def frame(path, n):
        out = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "gray", "-"], capture_output=True, timeout=60)
        assert out.returncode == 0 and len(out.stdout) == 320 * 180, out.stderr.decode("utf-8", "replace")[-300:]
        return out.stdout

    def far(a: bytes, b: bytes) -> float:
        return sum(abs(x - y) for x, y in zip(a[::5], b[::5])) / len(a[::5])

    def count(path):
        out = subprocess.run([ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                              "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
        return int(out.stdout.strip().split(",")[0])

    n_copy, n_exact = count(copy), count(exact)
    # it starts on the same frame; the B-frames' order leaves a few frames past the end (the export stops at the
    # part's own length, see dub._piece_length)
    assert n_exact == 180 and 0 <= n_copy - n_exact <= 8
    want = frame(exact, 30)
    same = far(frame(copy, 30), want)
    assert same < 4 and far(frame(copy, 31), want) > 2 * max(same, 1)  # frame for frame — one frame off is another picture
    job = dub.Job(id="p", url=None, source_media_id="m", kind="cut", cut={"start": start, "end": end})
    assert dub._piece_length(job, 6.167) == ["-t", "6.000"] and dub._piece_length(job, 6.0) == []
    assert dub._piece_length(dub.Job(id="e", url=None, source_media_id="m", kind="cut", cut={"origin": "edit"}), 6.1) == []
    times = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type,start_time", "-of", "csv=p=0", str(copy)],
                           capture_output=True, text=True, timeout=60).stdout.split()
    assert len(times) == 2 and all(abs(float(t.split(",")[1])) < 0.06 for t in times)  # picture and sound start together
    info = __import__("flowboard.services.video_export", fromlist=["probe_clip"]).probe_clip(copy)
    assert info is not None and abs(info.duration - 6.0) < 0.2 and info.has_audio

    # not h264 / turned off → the exact way is kept
    other = tmp_path / "vp9.webm"
    assert dub_split.copy_ready(other) is False
    import os
    os.environ["FLOWBOARD_CUT_COPY"] = "0"
    try:
        assert dub_split.copy_ready(src) is False
    finally:
        del os.environ["FLOWBOARD_CUT_COPY"]
