"""Media cache + fetch service.

Run 6 wires Google Flow's GCS signed URLs (received through the extension's
TRPC fetch monkey-patch) into a local on-disk cache so the frontend can
render real images via `<img src="/media/:id">`.

GCS signed URLs are self-contained (signature + expiry in the query string)
— we don't need to proxy through the extension; a plain httpx GET works.
"""
from __future__ import annotations

import time

import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

import httpx
from sqlmodel import select

from flowboard.config import STORAGE_DIR
from flowboard.db import get_session
from flowboard.db.models import Asset

logger = logging.getLogger(__name__)

MEDIA_CACHE_DIR = STORAGE_DIR / "media"
MEDIA_CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Media id is a hex-with-dashes UUID in the GCS path.
_MEDIA_ID_RE = re.compile(r"^[0-9a-fA-F-]{1,64}$")

# Allowed URL prefixes. Google Flow serves user-generated media from its
# `flow-content.google` CDN (signed with short-TTL query params). The response
# from `batchGenerateImages` includes the signed URL at
# `data.media[].image.generatedImage.fifeUrl`.
_ALLOWED_URL_PREFIXES: tuple[str, ...] = (
    "https://flow-content.google/",
)


def _url_allowed(url: str) -> bool:
    return isinstance(url, str) and any(url.startswith(p) for p in _ALLOWED_URL_PREFIXES)

_EXT_BY_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    # Background-music uploads (routes/export_extras.py) are served back for
    # the step-5 player.
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/wav": ".wav",
}


def is_valid_media_id(media_id: str) -> bool:
    return bool(_MEDIA_ID_RE.fullmatch(media_id or ""))


def normalize_media_id(raw: str) -> str:
    """Accept either ``media/<uuid>`` or the bare uuid."""
    if raw.startswith("media/"):
        return raw.split("/", 1)[1]
    return raw


def _cache_glob(media_id: str) -> Optional[Path]:
    """Return the cached file for this media_id if one exists (any extension)."""
    if not is_valid_media_id(media_id):
        return None
    for p in MEDIA_CACHE_DIR.glob(f"{media_id}.*"):
        if p.is_file():
            return p
    return None


#: media id → monotonic time until which a failed remote fetch is not
#: retried by GET /media (the local cache / Asset row is still checked first).
MISS_TTL_S = 300.0
_recent_misses: dict[str, float] = {}


def recently_missed(media_id: str) -> bool:
    return _recent_misses.get(media_id, 0.0) > time.monotonic()


def remember_miss(media_id: str) -> None:
    now = time.monotonic()
    _recent_misses[media_id] = now + MISS_TTL_S
    if len(_recent_misses) > 2000:  # keep it bounded
        for k in [k for k, t in _recent_misses.items() if t <= now]:
            _recent_misses.pop(k, None)


def forget_miss(media_id: str) -> None:
    _recent_misses.pop(media_id, None)


_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def write_atomic(path: Path, data: bytes) -> None:
    """Write through a ``.part`` file and swap it in, so nobody (the bucket upload, a page being served) ever
    reads half a file."""
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def image_ok(source: Path | bytes) -> bool:
    """False for a picture that does not decode to the end (a file cut short — the bucket once got such copies,
    see ``file_store.repair_images``). Anything that is not a picture counts as fine."""
    from io import BytesIO

    from PIL import Image

    if isinstance(source, Path):
        if source.suffix.lower() not in _IMAGE_SUFFIXES:
            return True
        try:
            data = source.read_bytes()
        except OSError:
            return False
    else:
        data = source
    if not (data[:2] == b"\xff\xd8" or data[:4] == b"\x89PNG" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")):
        return True  # not a JPEG / PNG / WEBP we can judge
    try:
        with Image.open(BytesIO(data)) as im:
            im.load()
        return True
    except Exception:  # noqa: BLE001 — truncated, or not a picture at all
        return False


def local_file(media_id: str) -> Optional[Path]:
    """The file of this media id when it is on THIS machine — never fetched from the bucket. For lists and pages
    that only need to know where a file is: a whole cloud download there froze them (9/12: the cut page spun
    forever after the videos were deleted from the data folder — loading the jobs pulled every source back)."""
    found = _cache_glob(media_id)
    if found is not None:
        return found
    if not is_valid_media_id(media_id):
        return None
    with get_session() as s:
        row = s.exec(select(Asset).where(Asset.uuid_media_id == media_id)).first()
        local = row.local_path if row is not None else None
    if local and Path(local).is_file():
        return Path(local)
    return None


def cached_path(media_id: str) -> Optional[Path]:
    found = _cache_glob(media_id)
    if found is not None:
        return found
    # Locally made media (joined / voiced / smoothed exports) is registered
    # under a made-up id with a file named after the job, not the id, so the
    # glob misses it; the Asset row still knows where the bytes are.
    with get_session() as s:
        row = s.exec(select(Asset).where(Asset.uuid_media_id == media_id)).first()
        local = row.local_path if row is not None else None
    if local:
        p = Path(local)
        if p.is_file():
            return p
        # Made on the other machine: fetch it from the account's bucket.
        from flowboard.services import file_store
        return file_store.ensure_local(local)
    return None


def ingest_urls(urls: list[dict[str, Any]]) -> int:
    """Upsert Asset rows keyed by uuid_media_id. Returns count touched."""
    touched = 0
    with get_session() as s:
        for entry in urls or []:
            if isinstance(entry, dict) and entry.get("media_id"):
                forget_miss(str(entry["media_id"]))  # a fresh URL: worth fetching again
            if not isinstance(entry, dict):
                continue
            media_id = entry.get("media_id") or entry.get("mediaId")
            url = entry.get("url")
            kind = entry.get("mediaType") or entry.get("kind") or "image"
            if not isinstance(media_id, str) or not is_valid_media_id(media_id):
                continue
            if not _url_allowed(url):
                logger.warning(
                    "media: skip non-allowed url for %s: %r", media_id, (url or "")[:80]
                )
                continue
            row = s.exec(
                select(Asset).where(Asset.uuid_media_id == media_id)
            ).first()
            if row is None:
                row = Asset(uuid_media_id=media_id, url=url, kind=kind)
            else:
                row.url = url
                if not row.kind:
                    row.kind = kind
            s.add(row)
            touched += 1
        s.commit()
    if touched:
        logger.info("media: ingested %d url(s)", touched)
    return touched


def ingest_inline_bytes(
    media_id: str, data: bytes, *, kind: str = "video", mime: str = "video/mp4"
) -> bool:
    """Cache pre-fetched media bytes and mark the Asset as locally available.

    Used by workflow-mode video poll (Low Priority models) where Flow returns
    base64-encoded MP4 inline on ``/v1/media/<id>`` instead of a signed GCS
    URL. The bytes never traverse ``fetch_and_cache`` so we plant them here
    and the existing ``/media/<id>`` route serves them like any other asset.
    """
    if not is_valid_media_id(media_id) or not data:
        return False
    ext = _EXT_BY_MIME.get(mime, ".mp4")
    path = MEDIA_CACHE_DIR / f"{media_id}{ext}"
    try:
        write_atomic(path, data)
    except OSError as exc:
        logger.error("failed to write inline cache %s: %s", path, exc)
        return False
    # Clean before the row update queues the bucket upload (see fetch_and_cache).
    from flowboard.services import watermark
    watermark.clean_if_generated(path, kind, mime)
    _warm_video_stamp(path, kind, mime)
    with get_session() as s:
        row = s.exec(
            select(Asset).where(Asset.uuid_media_id == media_id)
        ).first()
        if row is None:
            row = Asset(uuid_media_id=media_id, url=None, kind=kind)
        row.local_path = str(path)
        row.mime = mime
        if not row.kind:
            row.kind = kind
        s.add(row)
        s.commit()
    logger.info("media: ingested %d inline bytes for %s", len(data), media_id)
    return True


def _warm_video_stamp(path: Path, kind: Optional[str], mime: Optional[str]) -> None:
    """A Flow clip just landed: its ✦ stamp is taken out in the background (a copy in ``media/clean/``), so the
    export uses it without waiting — services/video_watermark. The original file stays as Flow made it."""
    if kind != "video" and not (mime or "").startswith("video/"):
        return
    try:
        from flowboard.services import video_watermark

        video_watermark.prewarm(path, MEDIA_CACHE_DIR / "clean")
    except Exception as exc:  # noqa: BLE001 — never in the way of caching the clip
        logger.warning("stamp warm-up not started for %s: %s", path.name, exc)


async def fetch_and_cache(media_id: str) -> Optional[tuple[bytes, str, Path]]:
    """If the Asset has a URL and no cached file, fetch bytes, cache, return.

    Returns ``(bytes, mime, path)`` on success, ``None`` if there is no URL,
    the URL is no longer valid, or the fetch fails.
    """
    if not is_valid_media_id(media_id):
        return None

    with get_session() as s:
        row = s.exec(
            select(Asset).where(Asset.uuid_media_id == media_id)
        ).first()
        if row is None or not row.url:
            return None
        url = row.url
        kind = row.kind

    if not _url_allowed(url):
        logger.warning("refusing to fetch non-allowed URL: %s", url[:60])
        return None

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url)
    except Exception as exc:  # noqa: BLE001
        logger.warning("GCS fetch failed for %s: %s", media_id, exc)
        return None

    if resp.status_code != 200:
        logger.warning("GCS fetch %s returned %d", media_id, resp.status_code)
        return None

    mime = resp.headers.get("content-type", "application/octet-stream").split(";")[0].strip()
    # Whitelist served mime — block any injected content-type that isn't image/video
    # from being cached and served back to the browser.
    if not (mime.startswith("image/") or mime.startswith("video/")):
        logger.warning("refusing non-media mime from GCS: %s (media_id=%s)", mime, media_id)
        return None
    if mime.startswith("image/") and not image_ok(resp.content):
        logger.warning("GCS fetch %s gave a picture cut short (%d bytes) — not cached", media_id, len(resp.content))
        return None
    ext = _EXT_BY_MIME.get(mime, ".bin")
    path = MEDIA_CACHE_DIR / f"{media_id}{ext}"
    try:
        write_atomic(path, resp.content)
    except OSError as exc:
        logger.error("failed to write cache %s: %s", path, exc)
        return None

    # A freshly generated image: take Flow's sparkle off before anyone sees it — and BEFORE the Asset row
    # learns the path: that update queues the bucket upload, which once read the old size and the new bytes
    # and stored pictures cut short (30/10).
    content = resp.content
    from flowboard.services import watermark
    if watermark.clean_if_generated(path, kind, mime):
        content = path.read_bytes()
    _warm_video_stamp(path, kind, mime)

    with get_session() as s:
        row = s.exec(
            select(Asset).where(Asset.uuid_media_id == media_id)
        ).first()
        if row is not None:
            row.local_path = str(path)
            row.mime = mime
            s.add(row)
            s.commit()

    return content, mime, path


def status(media_id: str) -> dict:
    """Read-only status for polling from the frontend."""
    if not is_valid_media_id(media_id):
        return {"available": False, "has_url": False, "reason": "invalid_id"}
    cached = _cache_glob(media_id)
    if cached is not None:
        mime = _mime_from_ext(cached.suffix)
        return {"available": True, "has_url": True, "mime": mime}
    with get_session() as s:
        row = s.exec(
            select(Asset).where(Asset.uuid_media_id == media_id)
        ).first()
        if row is None:
            return {"available": False, "has_url": False, "reason": "unknown_media"}
        if row.url:
            return {"available": False, "has_url": True, "reason": "not_cached_yet"}
        return {"available": False, "has_url": False, "reason": "no_url_yet"}


def _mime_from_ext(ext: str) -> str:
    for mime, e in _EXT_BY_MIME.items():
        if e == ext:
            return mime
    return "application/octet-stream"
