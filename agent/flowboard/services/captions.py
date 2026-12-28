"""A YouTube video's own captions, used instead of hearing it (Whisper): seconds instead of minutes on a machine
without a card (28/12). Only the captions in the language that is SPOKEN count — the uploader's, else the ones YouTube
wrote itself — never a translation. No captions, or YouTube refuses them: the caller hears the video as before.

* :func:`available` — "does this link have them?", one light page read, asked while the link sits in the form.
* :func:`from_info` — the lines themselves, from the info yt-dlp wrote while it downloaded the video (no second visit
  to YouTube's player, which is what gets a busy machine refused).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

TIMEOUT_S = 15
#: an answer is kept this long (the same link is looked at while typing, then again when the page is reopened)
KEEP_S = 3600
#: a line ends with its sentence, at a pause this long, or once it is this long
PAUSE_S = 1.0
LINE_MAX_S = 6.0
LINE_MAX_UNITS = 80
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept-Language": "en",
}
_seen: dict[str, tuple[float, dict[str, Any]]] = {}
_look_lock = threading.Lock()  # one page at a time: a burst of links is not a burst of visits


def is_youtube(url: Optional[str]) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def video_id(url: str) -> str:
    u = urlparse(url)
    if (u.hostname or "").lower() == "youtu.be":
        m = re.match(r"/([\w-]{11})", u.path)
    else:
        m = re.search(r"(?:^|&)v=([\w-]{11})", u.query) or re.match(r"/(?:shorts|embed|live)/([\w-]{11})", u.path)
    return m[1] if m else ""


def base_lang(code: Any) -> str:
    """"en-US" / "en-orig" → "en" (the codes Whisper uses)."""
    lang = str(code or "").split("-")[0].lower()
    return {"iw": "he", "in": "id", "ji": "yi"}.get(lang, lang)


# ── does this link have captions? ───────────────────────────────────────────

def _tracks(page: str) -> Optional[list[dict[str, Any]]]:
    """The caption tracks a watch page lists; [] = the video has none; None = the page does not say."""
    at = page.find('"captionTracks":')
    if at >= 0:
        try:
            found, _ = json.JSONDecoder().raw_decode(page[at + len('"captionTracks":'):])
            return [t for t in found if isinstance(t, dict)]
        except ValueError:
            return None
    return [] if '"playabilityStatus":{"status":"OK"' in page else None


def available(url: str) -> dict[str, Any]:
    """``{known, has, language, duration_s}`` for a link. ``known`` False = YouTube did not say (busy, private…)."""
    vid = video_id(url) if is_youtube(url) else ""
    unknown = {"known": False, "has": False, "language": "", "duration_s": 0}
    if not vid:
        return unknown
    with _look_lock:
        kept = _seen.get(vid)
        if kept and time.time() - kept[0] < KEEP_S:
            return kept[1]
        try:
            res = httpx.get(f"https://www.youtube.com/watch?v={vid}", headers=_HEADERS, follow_redirects=True, timeout=TIMEOUT_S)
            tracks = _tracks(res.text) if res.status_code == 200 else None
        except httpx.HTTPError as exc:
            logger.info("captions: could not look at %s: %s", vid, exc)
            return unknown
        if tracks is None:
            return unknown
        own = next((t for t in tracks if t.get("kind") == "asr"), None)
        # without YouTube's own track the spoken language is only sure when there is a single one
        spoken = own or (tracks[0] if len(tracks) == 1 else None)
        seconds = re.search(r'"lengthSeconds":"(\d+)"', res.text)
        out = {"known": True, "has": spoken is not None, "language": base_lang(spoken.get("languageCode")) if spoken else "",
               "duration_s": int(seconds[1]) if seconds else 0}
        if len(_seen) > 500:
            _seen.clear()
        _seen[vid] = (time.time(), out)
        return out


# ── the lines ───────────────────────────────────────────────────────────────

def pick_track(info: dict[str, Any]) -> tuple[str, str]:
    """``(language, url)`` of the captions in the spoken language, ("", "") when there are none."""
    manual, auto = info.get("subtitles") or {}, info.get("automatic_captions") or {}
    orig = next((k for k in auto if k.endswith("-orig")), "")
    lang = base_lang(info.get("language") or orig)
    if not lang and len(manual) == 1:
        lang = base_lang(next(iter(manual)))
    if not lang:
        return "", ""
    names = [(manual, k) for k in manual if base_lang(k) == lang]
    names += [(auto, k) for k in (orig, str(info.get("language") or ""), lang) if k and base_lang(k) == lang and k in auto]
    for tracks, key in names:
        url = next((str(f.get("url") or "") for f in tracks[key] or [] if f.get("ext") == "json3"), "")
        if url:
            return lang, url
    return "", ""


_NOISE = re.compile(r"\[[^\]]*\]|>>+|[♪♫]+")
_END = re.compile(r"[.?!…。！？]['\"”’)]*$")


def _units(text: str) -> int:
    return sum(2 if ord(c) > 0x2E7F else 1 for c in text)


def lines(data: dict[str, Any]) -> list[dict[str, Any]]:
    """YouTube's json3 → ``[{start, end, text}]``, about a sentence each. Its own captions give the time of every word;
    an uploader's give one block of text at a time (kept as it is)."""
    out: list[dict[str, Any]] = []
    words: list[tuple[float, float, str]] = []  # start, the latest it can end, the text with its leading space

    def flush() -> None:
        text = re.sub(r"\s+", " ", "".join(w for _, _, w in words)).strip()
        if text:
            out.append({"start": round(words[0][0], 3), "end": round(words[-1][1], 3), "text": text})
        words.clear()

    for e in data.get("events") or []:
        segs = e.get("segs")
        if not segs or e.get("aAppend"):
            continue
        t0 = float(e.get("tStartMs") or 0) / 1000
        t1 = t0 + float(e.get("dDurationMs") or 0) / 1000
        if not any("tOffsetMs" in s for s in segs):  # one block (or a single word: joined with its neighbours below)
            text = _NOISE.sub(" ", "".join(str(s.get("utf8") or "") for s in segs)).replace("\n", " ")
            if len(text.split()) > 1 or _units(text.strip()) > 12:
                flush()
                words.append((t0, t1, text))
                flush()
                continue
            segs = [{"utf8": " " + text}]
        elif words and not str(segs[0].get("utf8") or "").startswith(" ") and _units(words[-1][2][-1:]) == 1:
            segs = [{**segs[0], "utf8": " " + str(segs[0].get("utf8") or "")}, *segs[1:]]  # a new row, not the same word
        for s in segs:
            text = _NOISE.sub(" ", str(s.get("utf8") or "")).replace("\n", " ")
            if not text.strip():
                continue
            at = t0 + float(s.get("tOffsetMs") or 0) / 1000
            if words:
                words[-1] = (words[-1][0], min(words[-1][1], max(at, words[-1][0] + 0.05)), words[-1][2])
                size = _units("".join(w for _, _, w in words))
                if at - words[-1][0] > PAUSE_S or _END.search(words[-1][2].strip()) or at - words[0][0] > LINE_MAX_S or size > LINE_MAX_UNITS:
                    flush()
            words.append((at, min(t1, at + PAUSE_S) if t1 > at else at + PAUSE_S, text))
    flush()
    # rows of an uploader's captions may overlap a little: a line never runs into the next one
    out.sort(key=lambda x: x["start"])
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], b["start"])
    return [x for x in out if x["end"] > x["start"]]


def from_info(path: Path) -> Optional[dict[str, Any]]:
    """``{language, segments}`` for the video whose yt-dlp info is at ``path``; None = hear it instead."""
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        lang, url = pick_track(info)
        if not url:
            return None
        res = httpx.get(url, headers=_HEADERS, follow_redirects=True, timeout=TIMEOUT_S)
        res.raise_for_status()
        found = lines(res.json())
    except (OSError, ValueError, httpx.HTTPError) as exc:
        logger.info("captions: none for %s, it will be heard: %s", path.name, exc)
        return None
    return {"language": lang, "segments": found} if found else None
