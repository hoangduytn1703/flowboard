"""Second subtitle engine for the dubbing tool: Remotion (React → Chrome →
mp4), run through ``frontend/remotion/render.mjs``.

The ffmpeg/ASS engine in :mod:`flowboard.services.dub` is untouched; a job
with ``engine == "remotion"`` gets the video + dubbed audio muxed by ffmpeg
without subtitles (``nosub.mp4``) and this module draws the subtitles and
the blur band on top. Same ``layout`` (x, y, scale, blur) as the ASS engine,
so the CapCut-style positioner drives both; the browser shows the very same
component through ``<Player>``, so what you see is what gets rendered.

Needs: ``node`` on PATH and the Remotion packages installed in ``frontend/``
(``npm install`` there — they are in package.json), or — the installed app —
the "Gói Remotion" add-on (``services/remotion_addon``: its own Node + packages
+ browser in ``<DFlowData>/addons/remotion``). Chrome Headless Shell is
downloaded by Remotion itself on the first render (~150 MB).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from flowboard.config import ROOT

logger = logging.getLogger(__name__)

FRONTEND = ROOT / "frontend"
SCRIPT = FRONTEND / "remotion" / "render.mjs"
#: keys the composition understands (`frontend/src/remotion/DubSubtitles.tsx` DUB_REMOTION_STYLES)
STYLES: dict[str, str] = {
    "rm_box": "Hộp vàng bo góc, font Việt, emoji màu",
    "rm_karaoke": "Bật sáng từng từ (kiểu TikTok)",
    "rm_outline": "Chữ trắng viền đen, font Việt",
}
DEFAULT_STYLE = "rm_box"
FPS = 30
#: the first render also downloads Chrome and builds the webpack bundle
RENDER_TIMEOUT_S = 120 * 60  # a 30-minute video draws at roughly 1-2x real time on CPU


class RemotionError(RuntimeError):
    pass


def node_path() -> Optional[str]:
    return os.getenv("FLOWBOARD_NODE") or shutil.which("node")


def _repo_ready() -> bool:
    return (FRONTEND / "node_modules" / "@remotion" / "renderer" / "package.json").is_file() and SCRIPT.is_file()


def runtime() -> Optional[tuple[str, Path]]:
    """``(node, project dir)`` render.mjs runs with: the repo's ``frontend/`` when it has the Remotion packages (a
    checkout), otherwise the "Gói Remotion" add-on (``services/remotion_addon`` — the installed app)."""
    node = node_path()
    if node and _repo_ready():
        return node, FRONTEND
    from flowboard.services import remotion_addon

    return remotion_addon.runtime()


def available() -> tuple[bool, str]:
    """(usable, reason when not)."""
    if runtime() is not None:
        return True, ""
    from flowboard.services import remotion_addon

    if remotion_addon.kit_dir() is not None and remotion_addon.status()["supported"]:
        return False, "Máy này chưa cài gói Remotion — bấm “Cài gói Remotion” (trang Lồng tiếng hoặc Cài đặt → 🖥 Máy này)."
    if node_path() is None:
        return False, "Không thấy Node.js trên PATH (cần Node 20+)."
    return False, "Chưa cài gói Remotion — chạy `npm install` trong thư mục frontend."


def _cue(c: tuple) -> dict[str, Any]:
    out: dict[str, Any] = {"start": round(float(c[0]), 3), "end": round(float(c[1]), 3), "text": c[2]}
    if len(c) > 3 and c[3]:
        out["look"] = dict(c[3])  # this line's own x / y / scale / w
    return out


def build_spec(*, src: Path, out: Path, cues: list[tuple], layout: dict[str, Any], style: str,
               width: int, height: int, duration_s: float, fps: int = FPS, concurrency: Optional[Any] = None,
               highlights: Optional[dict[str, Any]] = None, sfx: Optional[list[tuple[float, float]]] = None,
               src_size: Optional[tuple[int, int]] = None) -> dict[str, Any]:
    """``highlights`` = {words, zoom, y, points: [{at, words}]} (the key moments, None = off);
    ``sfx`` = [(at, seconds)] — the files go in ``spec["sfx_files"]`` in the same order (render.mjs serves them);
    ``src_size`` = the source video's size (where a whole video sits in the output format)."""
    if style not in STYLES:
        style = DEFAULT_STYLE
    return {
        "composition": "DubSubtitles",
        "src": str(src),
        "out": str(out),
        "concurrency": concurrency,
        "props": {
            "width": int(width), "height": int(height), "fps": int(fps), "durationS": float(duration_s),
            "cues": [_cue(c) for c in cues if c[2].strip()],
            "layout": {"x": layout.get("x", 0.5), "y": layout.get("y", 0.8), "scale": layout.get("scale", 1.0), "w": layout.get("w"),
                       "blur": layout.get("blur") or None, "frame": layout.get("frame") or None,
                       "mascot": layout.get("mascot") or None,
                       # several blur boxes + the output format (width / height above are already the format's)
                       "blurs": list(layout.get("blurs") or ([layout["blur"]] if layout.get("blur") else [])),
                       "canvas": layout.get("canvas") or None,
                       # "🔤 Chữ" (only the layers that are drawn) + brightness / contrast / saturation of the video
                       "texts": [x for x in (layout.get("texts") or []) if x.get("on") and str(x.get("text") or "").strip()],
                       "adjust": layout.get("adjust") or None,
                       # the video itself wider / taller (never the text, the subtitles or the sticker)
                       "stretch": layout.get("stretch") or None},
            "style": style,
            "muted": False,
            "highlights": highlights,
            "sfx": [{"at": round(float(a), 3), "dur": round(float(d), 3)} for a, d in (sfx or [])],
            **({"srcWidth": int(src_size[0]), "srcHeight": int(src_size[1])} if src_size else {}),
        },
    }


def render(spec: dict[str, Any], *, progress: Optional[Callable[[float, str], None]] = None,
           stop: Optional[Callable[[], bool]] = None, timeout_s: int = RENDER_TIMEOUT_S) -> Path:
    """Run the render script; ``progress(fraction, phase)`` as it goes. Returns the output path."""
    ok, reason = available()
    if not ok:
        raise RemotionError(reason)
    out = Path(spec["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    spec_path = out.with_suffix(".remotion.json")
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    node, project = runtime() or (node_path() or "node", FRONTEND)
    if project != FRONTEND:
        from flowboard.services import remotion_addon

        remotion_addon.sync_sources()  # an app update may bring new subtitle styles
        env = remotion_addon.child_env()
        script = project / "remotion" / "render.mjs"
    else:
        env = dict(os.environ)
        script = SCRIPT
    env.setdefault("REMOTION_DISABLE_TELEMETRY", "1")
    cmd = [node, str(script), str(spec_path)]
    proc = subprocess.Popen(cmd, cwd=str(project), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
    tail: list[str] = []
    phase = "render"
    error: Optional[str] = None

    def drain_err() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                tail.append(line)
                del tail[:-25]

    threading.Thread(target=drain_err, daemon=True).start()
    assert proc.stdout is not None
    timer = threading.Timer(timeout_s, proc.kill)
    timer.start()
    try:
        for raw in proc.stdout:
            line = raw.strip()
            if stop is not None and stop():
                proc.kill()
                raise RemotionError("Đã dừng theo yêu cầu")
            if line.startswith("PHASE "):
                phase = line[6:]
                if progress:
                    progress(0.0, phase)
            elif line.startswith("PROGRESS "):
                try:
                    frac = float(line.split()[1])
                except (IndexError, ValueError):
                    continue
                if progress:
                    progress(frac, "render")
            elif line.startswith("BROWSER ") or line.startswith("BUNDLE "):
                if progress:
                    progress(0.0, line.lower())
            elif line.startswith("ERROR "):
                error = line[6:]
        proc.wait()
    finally:
        timer.cancel()
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        detail = error or " | ".join(tail[-6:]) or f"exit {proc.returncode}"
        raise RemotionError(f"Remotion render lỗi: {detail}")
    return out
