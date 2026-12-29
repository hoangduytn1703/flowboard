"""A full disk is said as what it is, before and during a download (29/12) — services/disk."""
import subprocess
from collections import namedtuple

import pytest

from flowboard.routes import reference_video
from flowboard.services import disk, video_cut, video_fetch

URL = "https://www.youtube.com/watch?v=u9seupIX-Ng"
Usage = namedtuple("Usage", "total used free")


def free(monkeypatch, *mb):
    left = list(mb)
    monkeypatch.setattr(disk.shutil, "disk_usage", lambda _p: Usage(10 ** 12, 0, (left.pop(0) if len(left) > 1 else left[0]) * 1024 ** 2))


def test_a_cut_is_not_started_without_room(client, monkeypatch):
    free(monkeypatch, 3)
    r = client.post("/api/cut/sessions", json={"links": [URL], "how": "manual", "quick": True})
    assert r.status_code == 400 and "đã đầy (chỉ còn 3 MB)" in r.json()["detail"]
    assert not [s for s in video_cut.sessions() if s.url == URL]


def test_a_download_is_not_started_without_room(tmp_path, monkeypatch):
    free(monkeypatch, 3)
    monkeypatch.setattr(video_fetch, "_fetch_once", lambda *a, **k: pytest.fail("downloaded"))
    with pytest.raises(video_fetch.FetchError, match="đã đầy"):
        video_fetch.fetch_video(URL, "m1", tmp_path)


def test_a_disk_that_fills_up_on_the_way_is_not_tried_again(tmp_path, monkeypatch):
    free(monkeypatch, 900, 1)
    tries = []

    def broken(*_a, **_k):
        tries.append(1)
        (tmp_path / "m2.f136.mp4.part").write_bytes(b"x")
        raise video_fetch.FetchError("yt-dlp: ERROR: unable to write data: [Errno 28] No space left on device")

    monkeypatch.setattr(video_fetch, "_fetch_once", broken)
    with pytest.raises(video_fetch.FetchError, match="đã đầy"):
        video_fetch.fetch_video(URL, "m2", tmp_path)
    assert len(tries) == 1 and not list(tmp_path.glob("m2.*"))


def test_captions_that_cannot_be_written_do_not_cost_the_video(tmp_path, monkeypatch):
    from flowboard.services import media, ytdlp

    monkeypatch.setattr(ytdlp, "ensure", lambda: "yt-dlp")
    monkeypatch.setattr(media, "MEDIA_CACHE_DIR", tmp_path)
    seen = []

    def run(cmd, **_k):
        seen.append("--write-info-json" in cmd)
        if seen[-1]:
            return subprocess.CompletedProcess(cmd, 1, b"", b"ERROR: Cannot write video metadata to JSON file E:\\x\\youtube.info.json")
        (tmp_path / "m3.mp4").write_bytes(b"video")
        return subprocess.CompletedProcess(cmd, 0, "title::Tên".encode(), b"")

    monkeypatch.setattr(subprocess, "run", run)
    path, title, err = reference_video._run_ytdlp(URL, "m3", 60, info_path=tmp_path / "youtube.info.json")
    assert seen == [True, False] and path == tmp_path / "m3.mp4" and title == "Tên" and not err


def test_a_failed_job_says_the_disk_is_full_but_a_stopped_one_was_stopped(tmp_path, monkeypatch):
    free(monkeypatch, 1)
    assert "đã đầy" in disk.why("ffmpeg: Error writing trailer", tmp_path)
    assert disk.why("Đã dừng theo yêu cầu", tmp_path) == "Đã dừng theo yêu cầu"
    free(monkeypatch, 9000)
    assert disk.why("ffmpeg: Invalid data", tmp_path) == "ffmpeg: Invalid data"
