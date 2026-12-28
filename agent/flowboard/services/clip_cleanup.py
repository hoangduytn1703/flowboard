"""Deleting a clip takes everything that belongs to it (9/12, the seller: "xoá thì phải hiểu là xoá hết những gì liên quan").

Before, ``DELETE /api/boards/{id}`` dropped only the rows: the dub / cut project (``media/dub/<job>/``), the part in its
cut session (``media/cut/<id>/session.json``), the entry of "🎞 Chỉnh sửa video", the video files on this machine and
their cloud copies all stayed. The lists then kept showing ghosts of deleted clips, the files kept the disk full, and the
cloud copies came back the moment a list touched them (loading the jobs fetched every missing source — the cut page spun).

Now :func:`collect` notes, while the board still exists, what it points at; :func:`purge_later` removes it on one
background worker once the rows are gone:

- the clip's own project — its dub / cut / edit job (work folder) and its part in a cut session (the session goes too
  once its last part is deleted), its entry in the edit list;
- every media file the clip refers to (exports, scenes, the source video, the project's outputs) on this machine and in
  the cloud bucket — UNLESS anything left still refers to it: another clip, a product, a saved model / template, a post,
  a downloaded channel video, another dub / cut project. A shared source (two parts cut from one video, a product photo
  on every clip) stays until the last user of it goes.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sqlmodel import select

from flowboard.db import get_session
from flowboard.db.models import Asset, Board, Node
from flowboard.services import media as media_service

logger = logging.getLogger(__name__)


@dataclass
class Leftovers:
    board_id: int
    #: the media dir of the account that deleted the clip (the worker skips the work if another account is open by then)
    media_dir: Path
    media_ids: set[str] = field(default_factory=set)
    #: Asset rows bound to the clip's nodes — ``delete_board`` removes the rows, the files are ours to remove
    node_files: dict[str, str] = field(default_factory=dict)
    job_ids: set[str] = field(default_factory=set)


def _is_media_key(key: str) -> bool:
    k = key.lower()
    return "media" in k or k in ("capcutprev",)


def _media_ids_in(value: Any, out: set[str], under_media_key: bool = False) -> None:
    """Every string under a key that names media (``mediaId``, ``media_id``, ``mediaIds``, ``bgmMediaId``,
    ``source_media_id``, ``outputs[].media_id``…) anywhere in a JSON value."""
    if isinstance(value, dict):
        for k, v in value.items():
            _media_ids_in(v, out, _is_media_key(str(k)))
    elif isinstance(value, list):
        for v in value:
            _media_ids_in(v, out, under_media_key)
    elif isinstance(value, str) and under_media_key:
        mid = media_service.normalize_media_id(value)
        if len(mid) >= 8 and media_service.is_valid_media_id(mid):
            out.add(mid)


def collect(board: Board, nodes: list[Node], assets: list[Asset]) -> Leftovers:
    """What this clip points at — read before its rows are deleted."""
    info = Leftovers(board_id=int(board.id or 0), media_dir=media_service.MEDIA_CACHE_DIR)
    data = board.data or {}
    _media_ids_in(data, info.media_ids)
    for n in nodes:
        _media_ids_in(n.data or {}, info.media_ids)
    for a in assets:
        if a.uuid_media_id:
            info.media_ids.add(a.uuid_media_id)
            if a.local_path:
                info.node_files[a.uuid_media_id] = str(a.local_path)
    qt = data.get("quicktool") or {}
    for part in (qt.get("dub"), qt.get("cut"), qt.get("dub_part")):
        if isinstance(part, dict) and part.get("job_id"):
            info.job_ids.add(str(part["job_id"]))
    # the projects that made this clip (dub, cut part, edited import) — also the ones whose snapshot is gone
    from flowboard.services import dub

    dub.load_jobs()
    for job in list(dub.JOBS.values()):
        if job.board_id == info.board_id:
            info.job_ids.add(job.id)
    for jid in info.job_ids:
        job = dub.JOBS.get(jid)
        if job is None:
            continue
        for mid in [job.media_id, job.source_media_id, *[o.get("media_id") for o in job.outputs]]:
            if isinstance(mid, str) and mid:
                info.media_ids.add(mid)
    return info


# ── the worker ────────────────────────────────────────────────────────────────

_QUEUE: "queue.Queue[Leftovers]" = queue.Queue()
_WORKER: Optional[threading.Thread] = None
_WORKER_LOCK = threading.Lock()


def purge_later(info: Leftovers) -> None:
    """One clean-up after another (two clips sharing a source: the second one sees the first already gone)."""
    global _WORKER
    _QUEUE.put(info)
    with _WORKER_LOCK:
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_work, name="clip-cleanup", daemon=True)
            _WORKER.start()


def _work() -> None:
    while True:
        try:
            info = _QUEUE.get(timeout=30)
        except queue.Empty:
            return
        try:
            purge(info)
        except Exception:  # noqa: BLE001 — a clean-up is best effort; the clip itself is deleted already
            logger.exception("clip_cleanup: board %s", info.board_id)
        finally:
            _QUEUE.task_done()


def _drop_projects(info: Leftovers) -> None:
    from flowboard.services import dub, video_cut, video_edit

    jobs = sorted(info.job_ids)
    if jobs:
        deleted, skipped = dub.delete_jobs(jobs)
        for s in skipped:
            logger.info("clip_cleanup: kept job %s: %s", s.get("job_id"), s.get("reason"))
        left = [i for i in video_edit._ids() if i not in set(jobs)]
        if len(left) != len(video_edit._ids()):
            video_edit._save_ids(left)
    video_cut.load_sessions()
    for s in list(video_cut.SESSIONS.values()):
        if not video_cut._mine(s) or not s.parts:
            continue
        keep = [p for p in s.parts if str(p.get("job_id") or "") not in info.job_ids
                and p.get("board_id") != info.board_id]
        if len(keep) == len(s.parts):
            continue
        if keep or s.status in video_cut.BUSY:
            s.parts = keep
            video_cut.persist(s)
        else:  # its last part is gone: the card goes too (its source video follows below, unless used elsewhere)
            if s.source_media_id:
                info.media_ids.add(s.source_media_id)
            video_cut.delete([s.id])


def _still_used() -> str:
    """Everything left that may point at a media id, as one text to search in (ids are unique uuids)."""
    from flowboard.db import models as m
    from flowboard.services import dub, video_cut

    parts: list[str] = []
    tables = [getattr(m, n) for n in ("Board", "Node", "Product", "Reference", "Post", "GrabVideo", "DecorPreset",
                                      "Swipe", "AssistantMessage") if hasattr(m, n)]
    with get_session() as s:
        for table in tables:
            try:
                for row in s.exec(select(table)).all():
                    parts.append(json.dumps(row.model_dump(), default=str, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001 — a table this account has not got: nothing in it uses anything
                logger.debug("clip_cleanup: skipped %s: %s", table.__name__, exc)
    dub.load_jobs()
    for job in list(dub.JOBS.values()):
        parts.append(" ".join(str(x) for x in (job.media_id, job.source_media_id, *[o.get("media_id") for o in job.outputs])
                              if x))
        parts.append(json.dumps(job.layout, default=str))  # backgrounds, stickers, frames
    video_cut.load_sessions()
    for sess in list(video_cut.SESSIONS.values()):
        parts.append(json.dumps({"src": sess.source_media_id, "parts": sess.parts, "look": sess.look}, default=str))
    return "\n".join(parts)


def _remove_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        from flowboard.services.proc import remove_soon

        remove_soon(path)  # a player still had it open: goes a moment later


def _drop_media(info: Leftovers) -> int:
    from flowboard.services import file_store, poster

    if not info.media_ids:
        return 0
    used = _still_used()
    gone = [mid for mid in sorted(info.media_ids) if mid not in used]
    keys: list[str] = []
    files: list[Path] = []
    with get_session() as s:
        for mid in gone:
            for a in s.exec(select(Asset).where(Asset.uuid_media_id == mid)).all():
                if a.local_path:
                    files.append(Path(a.local_path))
                s.delete(a)
            if mid in info.node_files:
                files.append(Path(info.node_files[mid]))
        s.commit()
    root = info.media_dir
    for mid in gone:
        media_service.forget_miss(mid)
        files.extend(p for p in root.glob(f"{mid}.*") if p.is_file())
        for sub in ("clean", "smooth60", "out"):
            files.extend(p for p in (root / sub).glob(f"{mid}*") if p.is_file())
        try:
            files.append(poster.poster_file(mid))
        except Exception:  # noqa: BLE001 — no poster helper / no poster
            pass
    for f in dict.fromkeys(files):
        key = file_store.key_for(f) if file_store.enabled() else None
        if key:
            keys.append(key)
        if f.exists():
            _remove_file(f)
    if keys and file_store.enabled():
        c = file_store.client()
        for key in dict.fromkeys(keys):
            try:
                c.delete_object(Bucket=file_store._bucket(), Key=key)
                file_store._remote_keys.discard(key)
            except Exception as exc:  # noqa: BLE001 — not in the bucket / offline: the file on this machine is gone anyway
                logger.info("clip_cleanup: could not delete %s from the bucket: %s", key, exc)
    return len(gone)


def purge(info: Leftovers) -> None:
    if media_service.MEDIA_CACHE_DIR != info.media_dir:
        logger.info("clip_cleanup: board %s — another account is open now, left as is", info.board_id)
        return
    _drop_projects(info)
    n = _drop_media(info)
    logger.info("clip_cleanup: board %s — %d project(s), %d media file(s) removed", info.board_id, len(info.job_ids), n)
