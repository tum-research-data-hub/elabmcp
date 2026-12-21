"""Collection tools added for eLabFTW 6.1: comments, revisions, uploads and the
named step/attachment groups.

Read tools are safe; writes honour the same feature flags as the rest of the
server (comments -> write_comments, groups/revisions -> write_steps /
write_update). Covered API surface:

* ``/{entity_type}/{id}/comments`` (GET, POST, PATCH, DELETE)
* ``/{entity_type}/{id}/revisions`` (GET) and ``/revisions/{subid}`` (PATCH replace)
* ``/{entity_type}/{id}/uploads`` (GET)
* ``/{entity_type}/{id}/step_groups`` (GET, POST, PATCH reorder) and
  ``/step_groups/{subid}`` (PATCH rename, DELETE)
* ``/{entity_type}/{id}/upload_groups`` (GET, POST, PATCH reorder) and
  ``/upload_groups/{subid}`` (PATCH rename, DELETE)
* ``/{entity_type}/{id}/reactions`` (GET)
"""
from __future__ import annotations

from typing import Any, Optional

from ..client import normalize_entity_type, parse_id
from ..errors import ElabFTWError
from ..instance import mcp
from ..policy import require
from ..responses import as_json, comment_summary, upload_summary
from ._common import client

GROUP_FIELDS = ("id", "title", "ordering", "created_at", "modified_at")


def _entity(entity_type: str) -> str:
    return normalize_entity_type(entity_type)


def _payload(entity_type: str, entity_id: int, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"entity_type": entity_type, "entity_id": entity_id}
    payload.update(extra)
    return payload


def _group_summary(group: Any) -> Any:
    if not isinstance(group, dict):
        return group
    return {k: v for k, v in group.items() if k in GROUP_FIELDS}


# ── Read tools ──────────────────────────────────────────────────────────────

@mcp.tool()
async def list_comments(entity_type: str, id: int) -> str:
    """List all comments of an eLabFTW experiment, item, experiment template or item type.
    Returns entity_type, entity_id, count and a comments array (id, comment, userid, fullname,
    created_at, modified_at). Always safe to call; never writes anything."""
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    raw = await api.list_json(f"{etype}/{eid}/comments")
    rows = [comment_summary(c) for c in raw]
    return as_json(_payload(etype, eid, count=len(rows), results=rows))


@mcp.tool()
async def list_uploads(entity_type: str, id: int) -> str:
    """List the file attachments of an eLabFTW experiment, item or item type without fetching the
    whole record. Returns entity_type, entity_id, count and an uploads array (id, real_name,
    filesize, comment, created_at, state, type). Read-only."""
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    raw = await api.list_json(f"{etype}/{eid}/uploads")
    rows = [upload_summary(u) for u in raw]
    return as_json(_payload(etype, eid, count=len(rows), results=rows))


@mcp.tool()
async def list_revisions(entity_type: str, id: int) -> str:
    """List the stored body revisions of an eLabFTW experiment, item, template or item type.
    Revisions are the evidence trail on signed or timestamped entries. Returns entity_type,
    entity_id, count and a revisions array. Read-only — use restore_revision to restore one."""
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    raw = await api.list_json(f"{etype}/{eid}/revisions")
    return as_json(_payload(etype, eid, count=len(raw), results=raw))


@mcp.tool()
async def list_step_groups(entity_type: str, id: int) -> str:
    """List the named step groups (6.1) of an eLabFTW experiment, item, template or item type.
    Returns entity_type, entity_id, count and a step_groups array (id, title, ordering).
    Read-only."""
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    raw = await api.list_json(f"{etype}/{eid}/step_groups")
    rows = [_group_summary(g) for g in raw]
    return as_json(_payload(etype, eid, count=len(rows), results=rows))


@mcp.tool()
async def list_upload_groups(entity_type: str, id: int) -> str:
    """List the named attachment groups (6.1) of an eLabFTW experiment or item. Returns
    entity_type, entity_id, count and an upload_groups array (id, title, ordering). Read-only."""
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    raw = await api.list_json(f"{etype}/{eid}/upload_groups")
    rows = [_group_summary(g) for g in raw]
    return as_json(_payload(etype, eid, count=len(rows), results=rows))


@mcp.tool()
async def list_reactions(entity_type: str, id: int, history_of: Optional[int] = None) -> str:
    """List the chemical reactions (6.1) attached to an eLabFTW experiment or item. Pass
    history_of=<reaction id> to read an immutable revision snapshot instead of the current list.
    Returns entity_type, entity_id, count and a reactions array. Read-only."""
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    params = {"history_of": parse_id(history_of, "history_of")} if history_of is not None else None
    raw = await api.list_json(f"{etype}/{eid}/reactions", params=params)
    return as_json(_payload(etype, eid, count=len(raw), results=raw))


# ── Comment writes ─────────────────────────────────────────────────────────

@mcp.tool()
async def add_comment(entity_type: str, id: int, comment: str) -> str:
    """Add a plain comment to an eLabFTW experiment, item, template or item type.
    WRITE OPERATION — requires the comment write scope. Returns the new comment_id."""
    require("write_comments")
    if not comment or not str(comment).strip():
        raise ElabFTWError("'comment' must be a non-empty string.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    new_id, _ = await api.create(f"{etype}/{eid}/comments", {"comment": comment})
    return as_json(_payload(etype, eid, comment_id=new_id, status="created"))


@mcp.tool()
async def update_comment(entity_type: str, id: int, comment_id: int, comment: str) -> str:
    """Modify the text of an existing comment on an eLabFTW entry. WRITE OPERATION — requires the
    comment write scope. Returns status='updated'."""
    require("write_comments")
    if not comment or not str(comment).strip():
        raise ElabFTWError("'comment' must be a non-empty string.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    cid = parse_id(comment_id, "comment_id")
    await api.patch(f"{etype}/{eid}/comments/{cid}", {"comment": comment})
    return as_json(_payload(etype, eid, comment_id=cid, status="updated"))


@mcp.tool()
async def delete_comment(entity_type: str, id: int, comment_id: int) -> str:
    """Delete a comment from an eLabFTW entry. WRITE OPERATION — requires the comment write scope."""
    require("write_comments")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    cid = parse_id(comment_id, "comment_id")
    await api.delete(f"{etype}/{eid}/comments/{cid}")
    return as_json(_payload(etype, eid, comment_id=cid, status="deleted"))


# ── Revision restore ───────────────────────────────────────────────────────

@mcp.tool()
async def restore_revision(entity_type: str, id: int, revision_id: int) -> str:
    """Restore (replace) the current body of an eLabFTW entry with the content of one stored
    revision. WRITE OPERATION — requires the update write scope. Use list_revisions first to get
    the revision id. Returns status='restored'."""
    require("write_update")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    rid = parse_id(revision_id, "revision_id")
    await api.patch(f"{etype}/{eid}/revisions/{rid}", {"action": "replace"})
    return as_json(_payload(etype, eid, revision_id=rid, status="restored"))


# ── Named step groups ─────────────────────────────────────────────────────

@mcp.tool()
async def create_step_group(entity_type: str, id: int, title: str) -> str:
    """Create a named step group on an eLabFTW entry. WRITE OPERATION — requires the step write
    scope. Returns the new group id."""
    require("write_steps")
    if not title or not str(title).strip():
        raise ElabFTWError("'title' must be a non-empty string.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    new_id, created = await api.create(f"{etype}/{eid}/step_groups", {"title": title})
    if new_id is None and isinstance(created, dict):
        new_id = created.get("id")
    return as_json(_payload(etype, eid, group_id=new_id, title=title, status="created"))


@mcp.tool()
async def update_step_group(entity_type: str, id: int, group_id: int, title: str) -> str:
    """Rename a named step group on an eLabFTW entry. WRITE OPERATION — requires the step write
    scope."""
    require("write_steps")
    if not title or not str(title).strip():
        raise ElabFTWError("'title' must be a non-empty string.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    gid = parse_id(group_id, "group_id")
    await api.patch(f"{etype}/{eid}/step_groups/{gid}", {"title": title})
    return as_json(_payload(etype, eid, group_id=gid, title=title, status="updated"))


@mcp.tool()
async def reorder_step_groups(entity_type: str, id: int, ordering: list[int]) -> str:
    """Reorder the named step groups of an eLabFTW entry. WRITE OPERATION — requires the step
    write scope. ``ordering`` is the list of group ids in the desired display order."""
    require("write_steps")
    group_ids = [parse_id(g, "ordering") for g in (ordering or [])]
    if not group_ids:
        raise ElabFTWError("'ordering' must contain at least one step group id.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    await api.patch(f"{etype}/{eid}/step_groups", {"ordering": group_ids})
    return as_json(_payload(etype, eid, ordering=group_ids, status="reordered"))


@mcp.tool()
async def delete_step_group(entity_type: str, id: int, group_id: int) -> str:
    """Delete a named step group from an eLabFTW entry (its steps stay on the entry).
    WRITE OPERATION — requires the step write scope."""
    require("write_steps")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    gid = parse_id(group_id, "group_id")
    await api.delete(f"{etype}/{eid}/step_groups/{gid}")
    return as_json(_payload(etype, eid, group_id=gid, status="deleted"))


# ── Named attachment groups ───────────────────────────────────────────────

@mcp.tool()
async def create_upload_group(entity_type: str, id: int, title: str) -> str:
    """Create a named attachment group on an eLabFTW entry. WRITE OPERATION — requires the update
    write scope. Returns the new group id."""
    require("write_update")
    if not title or not str(title).strip():
        raise ElabFTWError("'title' must be a non-empty string.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    new_id, created = await api.create(f"{etype}/{eid}/upload_groups", {"title": title})
    if new_id is None and isinstance(created, dict):
        new_id = created.get("id")
    return as_json(_payload(etype, eid, group_id=new_id, title=title, status="created"))


@mcp.tool()
async def update_upload_group(entity_type: str, id: int, group_id: int, title: str) -> str:
    """Rename a named attachment group on an eLabFTW entry. WRITE OPERATION — requires the update
    write scope."""
    require("write_update")
    if not title or not str(title).strip():
        raise ElabFTWError("'title' must be a non-empty string.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    gid = parse_id(group_id, "group_id")
    await api.patch(f"{etype}/{eid}/upload_groups/{gid}", {"title": title})
    return as_json(_payload(etype, eid, group_id=gid, title=title, status="updated"))


@mcp.tool()
async def reorder_upload_groups(entity_type: str, id: int, ordering: list[int]) -> str:
    """Reorder the named attachment groups of an eLabFTW entry. WRITE OPERATION — requires the
    update write scope. ``ordering`` is the list of group ids in the desired display order."""
    require("write_update")
    group_ids = [parse_id(g, "ordering") for g in (ordering or [])]
    if not group_ids:
        raise ElabFTWError("'ordering' must contain at least one attachment group id.")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    await api.patch(f"{etype}/{eid}/upload_groups", {"ordering": group_ids})
    return as_json(_payload(etype, eid, ordering=group_ids, status="reordered"))


@mcp.tool()
async def delete_upload_group(entity_type: str, id: int, group_id: int) -> str:
    """Delete a named attachment group from an eLabFTW entry (its uploads stay on the entry).
    WRITE OPERATION — requires the update write scope."""
    require("write_update")
    api = client()
    etype = _entity(entity_type)
    eid = parse_id(id)
    gid = parse_id(group_id, "group_id")
    await api.delete(f"{etype}/{eid}/upload_groups/{gid}")
    return as_json(_payload(etype, eid, group_id=gid, status="deleted"))
