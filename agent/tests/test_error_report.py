"""An error nobody planned for says why on screen, with a code whose whole report can be copied (services/error_report)."""
import errno

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeout

from flowboard.main import app
from flowboard.services import error_report, video_cut

BODY = {"links": ["https://www.youtube.com/watch?v=u9seupIX-Ng"], "how": "manual", "quick": True}


@pytest.fixture
def loose(client):
    """The answer a browser gets (the test client otherwise raises the error itself)."""
    return TestClient(app, raise_server_exceptions=False)


def test_a_failed_start_says_why_and_its_code_gives_the_report(loose, monkeypatch):
    def full(**_kw):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(video_cut, "start", full)
    r = loose.post("/api/cut/sessions", json=BODY)
    said = r.json()
    assert r.status_code == 500 and said["code"] == "internal"
    assert "Ổ đĩa máy này đã đầy" in said["detail"] and f"(mã lỗi {said['error_id']})" in said["detail"]
    report = loose.get(f"/api/app/errors/{said['error_id']}").json()["report"]
    assert "POST /api/cut/sessions" in report and "OSError" in report and "routes/cut.py" in report
    assert loose.get("/api/app/errors/ABCDEF").status_code == 404


def test_an_unknown_error_still_gets_a_code(loose, monkeypatch):
    monkeypatch.setattr(video_cut, "start", lambda **_kw: {}["x"])
    r = loose.post("/api/cut/sessions", json=BODY)
    assert "chưa rõ lý do" in r.json()["detail"] and error_report.get(r.json()["error_id"])


@pytest.mark.parametrize("exc, words", [
    (httpx.ConnectError("x"), "Mất kết nối"), (PoolTimeout("QueuePool limit"), "quá chậm"), (PermissionError(13, "x"), "Windows"),
    (RuntimeError("can't start new thread"), "bộ nhớ"), (ValueError("x"), "")])
def test_the_usual_reasons(exc, words):
    assert words in error_report.reason(exc) and bool(words) == bool(error_report.reason(exc))


def test_a_wrapped_error_is_read_down_to_its_cause():
    try:
        try:
            raise ConnectionResetError("gone")
        except ConnectionResetError as inner:
            raise RuntimeError("could not start") from inner
    except RuntimeError as outer:
        assert "Mất kết nối" in error_report.reason(outer)


def test_the_report_carries_no_secrets():
    text = error_report.redact("postgresql://u_ban:s3cret@host/db https://b2.example/x.mp4?X-Amz-Signature=abc token=EAAabcdefghijk "
                               "password: hunter2\n[SQL: INSERT INTO post VALUES (1)]\n[parameters: {'body': 'riêng tư'}]")
    assert not any(x in text for x in ("s3cret", "X-Amz", "EAAabc", "hunter2", "riêng tư")) and "b2.example/x.mp4" in text
