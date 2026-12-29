"""What the screen says when the agent fails in a way nobody planned for (29/12: "500 Internal Server Error" told nobody
anything). The person gets the likely reason in Vietnamese and a short code; the whole story (what was asked, the error,
where in the code) is kept under that code for the toast's "📋 Copy lỗi" button — and in agent.log, as before.
"""
from __future__ import annotations

import errno
import logging
import platform
import re
import sqlite3
import threading
import time
import traceback
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

import httpx
from sqlalchemy import exc as sa_exc

from flowboard import __version__

logger = logging.getLogger(__name__)

#: reports kept for the copy button (in memory; agent.log has them all)
KEEP = 50
_kept: "OrderedDict[str, str]" = OrderedDict()
_lock = threading.Lock()

_SECRETS = (
    (re.compile(r"(\w+://)[^\s/@]+@"), r"\1***@"),                      # user:password@host
    (re.compile(r"(https?://[^\s?'\"<>]+)\?[^\s'\"<>]*"), r"\1?***"),    # signed links, ?key=…
    (re.compile(r"(?i)\b(bearer|oauth)\s+[\w.\-]+"), r"\1 ***"),
    (re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key)(['\"]?\s*[=:]\s*['\"]?)[^\s'\",)}]+"), r"\1\2***"),
    (re.compile(r"\b(?:sk-|AIza|EAA|npg_)[\w\-]{8,}"), "***"),
)


def redact(text: str) -> str:
    """The report is made to be sent to somebody: no passwords, keys, signed links, and not the seller's own data."""
    text = re.split(r"\n?\[(?:SQL|parameters): ", text, maxsplit=1)[0]  # SQLAlchemy prints the row being written
    for pattern, new in _SECRETS:
        text = pattern.sub(new, text)
    return text.replace(str(Path.home()), "~").strip()


def _chain(exc: BaseException) -> list[BaseException]:
    out: list[BaseException] = []
    cur: Optional[BaseException] = exc
    while cur is not None and cur not in out and len(out) < 8:
        out.append(cur)
        cur = cur.__cause__ or cur.__context__
    return out


def reason(exc: BaseException) -> str:
    """The likely reason and what to do about it; "" when it is none of the usual ones."""
    for e in _chain(exc):
        text = str(e).lower()
        code = getattr(e, "errno", None)
        win = getattr(e, "winerror", None)
        if code == errno.ENOSPC or win in (39, 112) or "disk is full" in text or "no space left" in text:
            return "Ổ đĩa máy này đã đầy. Xoá bớt video cũ rồi thử lại."
        if isinstance(e, MemoryError) or "can't start new thread" in text or win in (8, 1455):
            return "Máy đang hết bộ nhớ. Tắt bớt ứng dụng, hoặc thoát DFlow rồi mở lại."
        if isinstance(e, (sqlite3.OperationalError, sa_exc.OperationalError)) and "locked" in text:
            return "Dữ liệu trên máy đang bận. Chờ vài giây rồi thử lại."
        if isinstance(e, sa_exc.TimeoutError):
            return "Máy chủ dữ liệu trả lời quá chậm. Chờ vài giây rồi thử lại."
        if isinstance(e, PermissionError):
            return "Windows không cho DFlow ghi file (phần mềm khác đang mở file, hoặc diệt virus chặn). Đóng bớt rồi thử lại."
        if isinstance(e, (httpx.TransportError, ConnectionError, TimeoutError, sa_exc.InterfaceError)):
            return "Mất kết nối giữa chừng. Kiểm tra mạng rồi thử lại."
    return ""


def _frames(exc: BaseException) -> list[str]:
    """Our own functions on the way to the error, outermost first ("services/video_cut.py:455 start")."""
    out = []
    for f in traceback.extract_tb(exc.__traceback__):
        path = f.filename.replace("\\", "/")
        if "/flowboard/" in path and "/site-packages/" not in path:
            out.append(f"{path.rsplit('/flowboard/', 1)[1]}:{f.lineno} {f.name}")
    return out


def record(exc: BaseException, method: str, path: str) -> dict[str, Any]:
    """Keep the report of ``exc`` and return the answer for the page: ``{detail, code, error_id}``."""
    error_id = uuid.uuid4().hex[:6].upper()
    why = reason(exc)
    causes = " ← ".join(f"{type(e).__name__}: {redact(str(e))[:400]}" for e in _chain(exc))
    where = [x for e in reversed(_chain(exc)) for x in _frames(e)]
    text = "\n".join([
        f"DFlow {__version__} · mã lỗi {error_id} · {time.strftime('%d/%m/%Y %H:%M:%S')} · {platform.system()} {platform.release()}",
        f"Việc: {method} {path}",
        f"Lỗi: {causes}",
        "Ở: " + (" → ".join(dict.fromkeys(where[-8:])) or "?"),
    ])
    with _lock:
        _kept[error_id] = text
        while len(_kept) > KEEP:
            _kept.popitem(last=False)
    logger.error("error %s on %s %s: %s", error_id, method, path, causes)
    said = why or "DFlow gặp lỗi chưa rõ lý do. Thử lại; vẫn bị thì bấm “Copy lỗi” gửi người quản lý DFlow."
    return {"detail": f"{said} (mã lỗi {error_id})", "code": "internal", "error_id": error_id}


def get(error_id: str) -> Optional[str]:
    with _lock:
        return _kept.get(error_id.upper())
