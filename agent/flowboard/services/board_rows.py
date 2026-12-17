"""Clips for the lists (library, "Hôm nay", calendar…), read light.

``Board.data.quicktool.dub`` holds a dubbed / cut clip's whole saved project (every line, the layout) so it can be reopened
on another machine, and a video node its full narration. No list shows any of that, yet every list read it: 15 MB for
1375 clips, again on every refresh (17/12 — see db/read_cache).

- the heavy parts (:data:`HEAVY`) never leave the database;
- on Postgres only the clips that changed are read: each refresh asks for ``id, xmin`` (the row's version, ~25 bytes a
  row) and fetches the rows whose version moved. SQLite sits on this machine's disk and is simply read.

A page sends a clip's ``quicktool`` back when it saves a step: :func:`keep_heavy` puts back what the lists left out.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from sqlalchemy import JSON, cast, func, literal_column, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import select

from flowboard.db import get_session
from flowboard.db.models import Asset, Board, Node
from flowboard.db.session import current_engine

logger = logging.getLogger(__name__)

#: ``quicktool.dub`` keys the lists never get.
HEAVY = ("snapshot", "layout")
#: more changed rows than this: read them all instead of listing their ids
ALL_AT_ONCE = 400

_LOCK = threading.RLock()
#: the open account's rows: engine, board id → (version, row), node id → (version, row), media id → path
_kept: dict[str, Any] = {"engine": None, "boards": {}, "nodes": {}, "paths": {}}


def light_data(postgres: bool) -> Any:
    """``Board.data`` without the heavy keys, as a column expression."""
    if postgres:
        expr: Any = cast(Board.data, JSONB)
        for key in HEAVY:
            expr = expr.op("#-")(literal_column("'{quicktool,dub,%s}'" % key))
        return type_coerce(expr, JSONB)
    return type_coerce(func.json_remove(Board.data, *[f"$.quicktool.dub.{k}" for k in HEAVY]), JSON)


def strip(data: Optional[dict]) -> dict:
    """The same in Python (a database that could not do it)."""
    qt = (data or {}).get("quicktool")
    dub = qt.get("dub") if isinstance(qt, dict) else None
    if not isinstance(dub, dict) or not any(k in dub for k in HEAVY):
        return data or {}
    return {**(data or {}), "quicktool": {**qt, "dub": {k: v for k, v in dub.items() if k not in HEAVY}}}


def keep_heavy(old: Any, new: Any) -> Any:
    """``new`` (a ``quicktool`` a page sent back) with the heavy keys of ``old`` it never had. The same project only."""
    was, now = (old or {}).get("dub") if isinstance(old, dict) else None, (new or {}).get("dub") if isinstance(new, dict) else None
    if not isinstance(was, dict) or not isinstance(now, dict) or was.get("job_id") != now.get("job_id"):
        return new
    missing = {k: was[k] for k in HEAVY if k in was and k not in now}
    return {**new, "dub": {**now, **missing}} if missing else new


def _board_query(postgres: bool) -> Any:
    return select(Board.id, Board.name, light_data(postgres), Board.created_at)


def _node_query() -> Any:
    return select(Node.id, Node.board_id, Node.type, Node.status, Node.data["mediaId"].as_string())  # type: ignore[index]


def _sync(s: Any, kept: dict[int, tuple[str, tuple]], model: Any, query: Any) -> None:
    """Bring ``kept`` (row id → (version, row)) up to date: only rows whose ``xmin`` moved are read."""
    now = {int(i): str(v) for i, v in s.exec(select(model.id, literal_column("xmin::text"))).all()}
    for gone in kept.keys() - now.keys():
        del kept[gone]
    changed = [i for i, v in now.items() if i not in kept or kept[i][0] != v]
    if not changed:
        return
    if len(changed) < ALL_AT_ONCE:
        query = query.where(model.id.in_(changed))
    for row in s.exec(query).all():
        if row[0] in now:
            kept[row[0]] = (now[row[0]], tuple(row))


def _read() -> tuple[list[tuple], list[tuple]]:
    eng = current_engine()
    if eng.dialect.name != "postgresql":
        with get_session() as s:
            return ([tuple(r) for r in s.exec(_board_query(False).order_by(Board.id)).all()],
                    [tuple(r) for r in s.exec(_node_query().order_by(Node.id)).all()])
    with _LOCK:
        if _kept["engine"] is not eng:
            _kept.update(engine=eng, boards={}, nodes={}, paths={})
        with get_session() as s:
            _sync(s, _kept["boards"], Board, _board_query(True))
            _sync(s, _kept["nodes"], Node, _node_query())
        return ([_kept["boards"][i][1] for i in sorted(_kept["boards"])], [_kept["nodes"][i][1] for i in sorted(_kept["nodes"])])


def rows() -> tuple[list[Board], dict[int, list[tuple[str, str, Optional[str]]]]]:
    """Every clip (light, oldest first) and board id → its nodes as ``(type, status, media id)``. The boards are loose
    copies to read from: nothing written on them is saved."""
    try:
        boards, nodes = _read()
    except Exception:  # noqa: BLE001 — e.g. a text Postgres' jsonb refuses (\\u0000): the list must still show
        logger.warning("board_rows: light read failed — reading the clips whole", exc_info=True)
        with get_session() as s:
            boards = [(b.id, b.name, strip(b.data), b.created_at) for b in s.exec(select(Board).order_by(Board.id)).all()]
            nodes = [(i, b, t, st, (d or {}).get("mediaId")) for i, b, t, st, d in
                     s.exec(select(Node.id, Node.board_id, Node.type, Node.status, Node.data).order_by(Node.id)).all()]
    by_board: dict[int, list[tuple[str, str, Optional[str]]]] = {}
    for _id, bid, kind, status, media in nodes:
        by_board.setdefault(bid, []).append((kind, status, media))
    return [Board(id=i, name=n, data=d or {}, created_at=at) for i, n, d, at in boards], by_board


def asset_paths(media_ids: set[str]) -> dict[str, Optional[str]]:
    """media id → its file's path, for the ids that have an Asset. A path never changes once set, so a known one is not
    asked for again (Postgres)."""
    eng = current_engine()
    known: dict[str, Optional[str]] = {}
    if eng.dialect.name == "postgresql":
        with _LOCK:
            if _kept["engine"] is eng:
                known = {m: p for m in media_ids if (p := _kept["paths"].get(m))}
    ask = media_ids - known.keys()
    if ask:
        with get_session() as s:
            found = {m: p for m, p in s.exec(select(Asset.uuid_media_id, Asset.local_path).where(Asset.uuid_media_id.in_(ask))).all()}
        with _LOCK:
            if _kept["engine"] is eng:
                _kept["paths"].update({m: p for m, p in found.items() if p})
        known.update(found)
    return known
