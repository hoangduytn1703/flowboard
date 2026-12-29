"""Is there room to work? A full disk used to show up as whatever failed first ("Cannot write video metadata to JSON file…",
"500 Internal Server Error" — 29/12): it is looked at before a download, and said as what it is."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

#: A download (≤ 720p, its picture and sound side by side before they are joined) is not started with less than this.
MIN_FREE = 500 * 1024 ** 2
#: With this little left, a write that failed failed for want of room.
OUT_OF_ROOM = 50 * 1024 ** 2


def problem(folder: Path, need: int = MIN_FREE) -> Optional[str]:
    """What to tell the seller when the disk of ``folder`` has less than ``need`` bytes free; None = there is room."""
    probe = Path(folder)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return None  # it cannot be asked: let the work itself find out
    if free >= need:
        return None
    drive = probe.resolve().drive
    return (f"ổ đĩa {drive + ' ' if drive else ''}đã đầy (chỉ còn {free / 1024 ** 2:.0f} MB). Xoá bớt video cũ ở Clip của tôi "
            "hoặc dọn ổ đĩa rồi bấm làm lại.")


def why(error: str, folder: Path) -> str:
    """``error`` of a job that failed, or that the disk is full when it is: ffmpeg only says "Error writing trailer"."""
    full = None if error.startswith("Đã dừng") else problem(folder, OUT_OF_ROOM)
    return full[0].upper() + full[1:] if full else error
