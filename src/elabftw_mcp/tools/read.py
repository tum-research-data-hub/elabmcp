"""Read tools: listing, fetching, team catalogues, connection/capability info.

Faithful port of the read half of elabrmcp (Marvin Luepke's R implementation):
same parameter names, same validation, same response envelopes.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from ..client import parse_id
from ..errors import ElabFTWError
from ..instance import mcp
from ..responses import (
    as_json, build_list_response, comment_summary, compact_entity, compact_list, format_body,
    html_to_text, normalize_fields, normalize_tags, step_summary, truncate_chars, upload_summary,
)
from ..validation import (
    BodyFormat, OrderField, SortDirection, clamp_limit, normalize_ids_to_csv, normalize_offset,
    normalize_order, normalize_query, normalize_scope, normalize_sort, normalize_state,
    parse_datetime_bound, parse_row_datetime, validate_string_array,
)
from ._common import client, resolve_team_id, safe_fetch, team_caps

LIST_FILTER_DOC = (
    "Search or list {plural}. Returns a structured response with paging metadata, applied filters, "
    "and result records. The first response may be only a SUBSET of all matching entries — check "
    "paging.returned_count vs paging.limit; if they are equal, call again with a higher offset to get "
    "the next page. ROUTING RULE: when you already have concrete IDs or values from prior tool outputs "
    "(category IDs, user IDs, status IDs), you MUST use the dedicated filter arguments — do NOT put "
    "those values into q. Always safe to call; never writes anything."
)
Q_DOC = ("Free-text content search only (title, body, elabid). Do NOT use for known category IDs, "
         "user IDs, status IDs, or tag values — use the dedicated filter arguments for those.")
LIMIT_DOC = "Maximum number of results to return per page (default 25, max 100)."
OFFSET_DOC = ("Pagination offset: number of results to skip (default 0). Increase by returned_count "
              "to get the next page.")
STATE_DOC = ("Comma-separated lifecycle state filter. Allowed values: '1' (normal), '2' (archived), "
             "'3' (deleted). Example: '2,3'.")
ORDER_DOC = ("Sort field. Allowed values: cat, comment, customid, date, id, lastchange, rating, "
             "status, title, user. Example: 'lastchange'.")
SORT_DOC = "Sort direction. Allowed values: 'asc' (ascending) or 'desc' (descending). Example: 'desc'."
TAGS_DOC = "Use for exact tag filtering when tag names are known. Example: tags = ['PCR', '2026']."


MAX_SCAN_ROWS = 1000


def _excerpt_limit(value: Any) -> int | None:
    if value is None:
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return min(n, 20000) if n > 0 else None


def _row_dt(row: dict[str, Any], *keys: str):
    for key in keys:
        dt = parse_row_datetime(row.get(key))
        if dt is not None:
            return dt
    return None


def _matches_period(row: dict[str, Any], date_from_dt, date_to_dt, modified_since_dt) -> bool:
    if date_from_dt is not None or date_to_dt is not None:
        dt = _row_dt(row, "date", "created_at")
        if dt is None:
            return False
        if date_from_dt is not None and dt < date_from_dt:
            return False
        if date_to_dt is not None and dt > date_to_dt:
            return False
    if modified_since_dt is not None:
        dt = _row_dt(row, "modified_at", "lastchange")
        if dt is None or dt < modified_since_dt:
            return False
    return True


async def _list_entities(entity_type: str, *, q=None, extended=None, limit=25, offset=0,
                         category_ids=None, status_ids=None, owner_ids=None, tags=None,
                         scope=None, state=None, order=None, sort=None,
                         extra_fields=None, compound=None, full=None,
                         compact: bool = True, fields=None,
                         date_from: Optional[str] = None, date_to: Optional[str] = None,
                         modified_since: Optional[str] = None,
                         body_excerpt_chars: Optional[int] = None) -> str:
    api = client()
    params = {
        "q": normalize_query(q),
        "extended": normalize_query(extended),
        "limit": clamp_limit(limit),
        "offset": normalize_offset(offset),
        "category": normalize_ids_to_csv(category_ids),
        "status": normalize_ids_to_csv(status_ids),
        "owner": normalize_ids_to_csv(owner_ids),
        "tags[]": validate_string_array(tags),
        "scope": normalize_scope(scope),
        "state": normalize_state(state),
        "order": normalize_order(order),
        "sort": normalize_sort(sort),
        "extra_fields[]": validate_string_array(extra_fields),
        "compound": normalize_query(compound),
        "full": normalize_query(full),
    }
    excerpt_limit = _excerpt_limit(body_excerpt_chars)
    if excerpt_limit:
        # The list API omits the body unless full=1; only turn it on when an
        # excerpt was actually requested.
        params["full"] = 1
    date_from_dt = parse_datetime_bound(date_from, "date_from")
    date_to_dt = parse_datetime_bound(date_to, "date_to", end_of_day=True)
    modified_since_dt = parse_datetime_bound(modified_since, "modified_since")
    if date_from_dt and date_to_dt and date_from_dt > date_to_dt:
        raise ElabFTWError("'date_from' must not be later than 'date_to'.")
    date_filtering = any(x is not None for x in (date_from_dt, date_to_dt, modified_since_dt))
    if date_filtering:
        # eLabFTW's list API has no date-range parameters; scan pages here and
        # filter on the rows' own timestamps (bounded to avoid runaway scans).
        matched: list[dict[str, Any]] = []
        scanned = 0
        scan_offset = 0
        target = params["offset"] + params["limit"] + 1
        page_limit = 100
        while len(matched) < target and scanned < MAX_SCAN_ROWS:
            page_params = dict(params)
            page_params["limit"] = page_limit
            page_params["offset"] = scan_offset
            page = await api.list_json(entity_type, params=page_params)
            if not isinstance(page, list) or not page:
                break
            scanned += len(page)
            for row in page:
                if isinstance(row, dict) and _matches_period(row, date_from_dt, date_to_dt,
                                                             modified_since_dt):
                    matched.append(row)
            if len(page) < page_limit:
                break
            scan_offset += len(page)
        rows = matched[params["offset"]: params["offset"] + params["limit"]]
    else:
        raw = await api.list_json(entity_type, params=params)
        rows = [r for r in (raw if isinstance(raw, list) else [])]

    filters = {
        "q": normalize_query(q), "category_ids": category_ids or [], "status_ids": status_ids or [],
        "owner_ids": owner_ids or [], "tags": tags or [], "scope": scope, "state": state,
        "order": order, "sort": sort,
    }
    if extended:
        filters["extended"] = extended
    if extra_fields:
        filters["extra_fields"] = validate_string_array(extra_fields)
    if compound:
        filters["compound"] = compound
    if full:
        filters["full"] = full
    if date_from is not None and str(date_from).strip():
        filters["date_from"] = date_from
    if date_to is not None and str(date_to).strip():
        filters["date_to"] = date_to
    if modified_since is not None and str(modified_since).strip():
        filters["modified_since"] = modified_since

    if excerpt_limit:
        filters["body_excerpt_chars"] = excerpt_limit
        enriched: list[Any] = []
        for row in rows:
            if not isinstance(row, dict):
                enriched.append(row)
                continue
            raw_body = row.get("body") if isinstance(row.get("body"), str) else row.get("body_html")
            if not isinstance(raw_body, str) and row.get("id") is not None:
                # Last resort for instances that ignore full=1: fetch the body.
                try:
                    entity = await api.get_json(f"{entity_type}/{parse_id(row['id'], 'id')}")
                    if isinstance(entity, dict):
                        raw_body = entity.get("body") or entity.get("body_html")
                except Exception:  # noqa: BLE001 - a missing body must not fail the list
                    raw_body = None
            copy = dict(row)
            if isinstance(raw_body, str):
                plain = " ".join(html_to_text(raw_body).split())
                copy["body_excerpt"] = truncate_chars(plain, excerpt_limit)
            enriched.append(copy)
        rows = enriched

    projection = normalize_fields(fields)
    if projection:
        if excerpt_limit and "body_excerpt" not in projection:
            projection.append("body_excerpt")
        filters["fields"] = projection
    elif not compact:
        filters["compact"] = False
    return as_json(build_list_response(rows, limit=params["limit"], offset=params["offset"],
                                       filters=filters, profile=(compact, projection)))


ENTITY_LEAN_DROP = (
    "body_html", "tags_decoded", "tags_id",
    "canread_base", "canread_is_immutable", "canwrite_base", "canwrite_is_immutable",
    "category_color", "category_color_fg", "status_color",
)
ENTITY_NESTED_COLLECTIONS = ("uploads", "comments", "steps", "links", "revisions")


async def _get_entity(entity_type: str, entity_id: Any, *, include_comments: bool = False,
                     include_uploads: bool = False, include_links: bool = False,
                     include_steps: bool = False,
                     include_revisions: bool = False,
                     include_changelog: bool = False,
                     body_format: Optional[BodyFormat] = None,
                     max_body_chars: Optional[int] = None) -> dict[str, Any]:
    """One entity plus exactly the related collections the caller asked for.

    Enrichment is opt-in: fetching an entity used to cost six API requests even
    when the caller only wanted the record. Revisions matter on signed or
    timestamped entries, where the history is the evidence. The record is lean:
    changelog entries are summarized as ``changelog_count`` unless
    ``include_changelog`` is true, nested copies of collections are dropped, and
    ``body_format``/``max_body_chars`` control how the body is returned.
    """
    api = client()
    eid = parse_id(entity_id, "id")
    entity = await api.get_json(f"{entity_type}/{eid}")
    if isinstance(entity, dict):
        entity = dict(entity)
        for field in ENTITY_LEAN_DROP + ENTITY_NESTED_COLLECTIONS:
            entity.pop(field, None)
        if "tags" in entity:
            entity["tags"] = normalize_tags(entity["tags"])
        if "changelog" in entity:
            changelog = entity.get("changelog")
            entity["changelog_count"] = len(changelog) if isinstance(changelog, list) else 0
            if not include_changelog:
                entity.pop("changelog", None)
        if isinstance(entity.get("body"), str):
            entity["body"] = format_body(entity["body"], body_format, max_body_chars)
    key = {"experiments": "experiment", "items": "item",
           "experiments_templates": "experiment_template", "items_types": "item_type"}.get(
        entity_type, entity_type.rstrip("s"))
    payload: dict[str, Any] = {key: entity}
    if include_comments:
        comments = await safe_fetch(api.list_json(f"{entity_type}/{eid}/comments"))
        payload["comments"] = [comment_summary(c) for c in comments] if isinstance(comments, list) else comments
    if include_uploads:
        uploads = await safe_fetch(api.list_json(f"{entity_type}/{eid}/uploads"))
        payload["uploads"] = [upload_summary(u) for u in uploads] if isinstance(uploads, list) else uploads
    if include_steps:
        steps = await safe_fetch(api.list_json(f"{entity_type}/{eid}/steps"))
        payload["steps"] = [step_summary(s) for s in steps] if isinstance(steps, list) else steps
    if include_links:
        outgoing = await safe_fetch(api.list_json(f"{entity_type}/{eid}/experiments_links"))
        incoming = await safe_fetch(api.list_json(f"{entity_type}/{eid}/items_links"))
        payload["links"] = {
            "experiments_links": [compact_entity(l) for l in outgoing] if isinstance(outgoing, list) else outgoing,
            "items_links": [compact_entity(l) for l in incoming] if isinstance(incoming, list) else incoming,
        }
    if include_revisions:
        revisions = await safe_fetch(api.list_json(f"{entity_type}/{eid}/revisions"))
        payload["revisions"] = revisions
    return payload


@mcp.tool()
async def list_experiments(q: Optional[str] = None, limit: int = 25, offset: int = 0,
                           category_ids: Optional[list[int]] = None,
                           status_ids: Optional[list[int]] = None,
                           owner_ids: Optional[list[int]] = None, tags: Optional[list[str]] = None,
                           scope: Optional[str] = None, state: Optional[str] = None,
                           order: Optional[OrderField] = None, sort: Optional[SortDirection] = None,
                           extra_fields: Optional[list[str]] = None,
                           compact: bool = True, fields: Optional[list[str]] = None,
                           date_from: Optional[str] = None, date_to: Optional[str] = None,
                           modified_since: Optional[str] = None,
                           body_excerpt_chars: Optional[int] = None) -> str:
    """Search or list elabFTW experiments. Returns a structured response with paging metadata,
    applied filters, and compact result summaries by default; pass fields=[...] to project, or
    compact=false for whole rows. Check paging.returned_count vs paging.limit to detect
    further pages. Use the dedicated filter arguments for known category/user/status IDs or tags
    instead of putting them into q; extra_fields filters by custom-field keys. date_from/date_to
    filter on the experiment date and modified_since on modified_at (ISO 8601 dates); because the
    API has no date parameters this scans pages client-side. body_excerpt_chars adds a plain-text
    body excerpt to each result. Always safe to call; never writes anything."""
    return await _list_entities("experiments", q=q, limit=limit, offset=offset,
                                category_ids=category_ids, status_ids=status_ids,
                                owner_ids=owner_ids, tags=tags, scope=scope, state=state,
                                order=order, sort=sort, extra_fields=extra_fields,
                                compact=compact, fields=fields, date_from=date_from,
                                date_to=date_to, modified_since=modified_since,
                                body_excerpt_chars=body_excerpt_chars)


@mcp.tool()
async def list_items(q: Optional[str] = None, limit: int = 25, offset: int = 0,
                     category_ids: Optional[list[int]] = None,
                     status_ids: Optional[list[int]] = None,
                     owner_ids: Optional[list[int]] = None, tags: Optional[list[str]] = None,
                     scope: Optional[str] = None, state: Optional[str] = None,
                     order: Optional[OrderField] = None, sort: Optional[SortDirection] = None,
                     extra_fields: Optional[list[str]] = None,
                     compact: bool = True, fields: Optional[list[str]] = None,
                     date_from: Optional[str] = None, date_to: Optional[str] = None,
                     modified_since: Optional[str] = None,
                     body_excerpt_chars: Optional[int] = None) -> str:
    """Search or list elabFTW database items (resources). Returns a structured response with paging
    metadata, applied filters, and compact result summaries by default; pass fields=[...] to
    project, or compact=false for whole rows. Check paging.returned_count vs paging.limit to
    detect further pages. Use the dedicated filter arguments for known IDs or tags instead of q;
    extra_fields filters by custom-field keys. date_from/date_to/modified_since and
    body_excerpt_chars work as in list_experiments. Always safe to call; never writes anything."""
    return await _list_entities("items", q=q, limit=limit, offset=offset, category_ids=category_ids,
                                status_ids=status_ids, owner_ids=owner_ids, tags=tags, scope=scope,
                                state=state, order=order, sort=sort, extra_fields=extra_fields,
                                compact=compact, fields=fields, date_from=date_from,
                                date_to=date_to, modified_since=modified_since,
                                body_excerpt_chars=body_excerpt_chars)


async def _list_templates(entity_type: str, *, limit=25, offset=0, q=None, tags=None,
                          state=None, order=None, sort=None) -> str:
    api = client()
    params = {
        "limit": clamp_limit(limit),
        "offset": normalize_offset(offset),
        "q": normalize_query(q),
        "tags[]": validate_string_array(tags),
        "state": normalize_state(state),
        "order": normalize_order(order),
        "sort": normalize_sort(sort),
    }
    raw = await api.list_json(entity_type, params=params)
    filters = {"q": normalize_query(q), "tags": tags or [], "state": state, "order": order, "sort": sort}
    return as_json(build_list_response(compact_list(raw), limit=params["limit"],
                                       offset=params["offset"], filters=filters))


@mcp.tool()
async def list_experiment_templates(limit: int = 25, offset: int = 0, q: Optional[str] = None,
                                    tags: Optional[list[str]] = None, state: Optional[str] = None,
                                    order: Optional[OrderField] = None,
                                    sort: Optional[SortDirection] = None) -> str:
    """List elabFTW experiment templates (/experiments_templates). Returns a structured response with
    paging metadata and result records. Templates are reusable pre-filled starting points for new
    experiments and are DIFFERENT from item types (use list_item_types for those). Use
    get_experiment_template for a single template and create_experiment_from_template to use one.
    Always safe to call; never writes anything."""
    return await _list_templates("experiments_templates", limit=limit, offset=offset, q=q, tags=tags,
                                 state=state, order=order, sort=sort)


@mcp.tool()
async def list_item_types(limit: int = 25, offset: int = 0, q: Optional[str] = None,
                          tags: Optional[list[str]] = None, state: Optional[str] = None,
                          order: Optional[OrderField] = None,
                          sort: Optional[SortDirection] = None) -> str:
    """List elabFTW item types (/items_types), also called resource categories. They define the
    category structure and default content for database items and are DIFFERENT from experiment
    templates (use list_experiment_templates). Use get_item_type for a single one. Always safe to
    call; never writes anything."""
    return await _list_templates("items_types", limit=limit, offset=offset, q=q, tags=tags,
                                 state=state, order=order, sort=sort)


@mcp.tool()
async def get_experiment(id: int, include_comments: bool = False, include_uploads: bool = False,
                         include_links: bool = False, include_steps: bool = False,
                         include_revisions: bool = False, include_changelog: bool = False,
                         body_format: Optional[BodyFormat] = None,
                         max_body_chars: Optional[int] = None) -> str:
    """Fetch a single elabFTW experiment by its numeric ID. Returns the lean experiment record
    (body, metadata and tags; repeated changelog entries become changelog_count unless
    include_changelog=true). Set include_comments / include_uploads / include_links /
    include_steps / include_revisions to true for related collections — each costs an extra API
    request. body_format selects html (as stored), text or markdown; max_body_chars truncates the
    body with an explicit marker. Always safe to call; never writes anything."""
    return as_json(await _get_entity("experiments", id, include_comments=include_comments,
                                     include_uploads=include_uploads, include_links=include_links,
                                     include_steps=include_steps,
                                     include_revisions=include_revisions,
                                     include_changelog=include_changelog,
                                     body_format=body_format, max_body_chars=max_body_chars))


@mcp.tool()
async def get_item(id: int, include_comments: bool = False, include_uploads: bool = False,
                   include_links: bool = False, include_steps: bool = False,
                   include_revisions: bool = False, include_changelog: bool = False,
                   body_format: Optional[BodyFormat] = None,
                   max_body_chars: Optional[int] = None) -> str:
    """Fetch a single elabFTW database item (resource) by its numeric ID. Returns the lean item
    record (body, metadata and tags; changelog summarized unless include_changelog=true).
    Set include_comments / include_uploads / include_links / include_steps /
    include_revisions to true for related collections — each costs an extra API request.
    body_format selects html (as stored), text or markdown; max_body_chars truncates the body
    with an explicit marker. Always safe to call; never writes anything."""
    return as_json(await _get_entity("items", id, include_comments=include_comments,
                                     include_uploads=include_uploads, include_links=include_links,
                                     include_steps=include_steps,
                                     include_revisions=include_revisions,
                                     include_changelog=include_changelog,
                                     body_format=body_format, max_body_chars=max_body_chars))


@mcp.tool()
async def summarize_period_context(date_from: Optional[str] = None, date_to: Optional[str] = None,
                                   limit: int = 50, max_chars_per_entry: int = 1500) -> str:
    """One-call digest of experiments in a period: for each entry returns id, title, date, author,
    status, category, tags and a plain-text body excerpt (default 1500 characters, capped per
    entry). Use this instead of paging list_experiments and calling get_experiment for every
    entry. date_from/date_to are ISO 8601 dates and are filtered client-side. Check paging from
    list_experiments (or lower limit) if you need every entry of a large period. Always safe to
    call; never writes anything."""
    try:
        chars = int(max_chars_per_entry)
    except (TypeError, ValueError):
        chars = 1500
    chars = max(100, min(chars, 8000))
    listing = json.loads(await _list_entities(
        "experiments", limit=limit, offset=0, order="date", sort="desc",
        fields=["id", "title", "date", "fullname", "status_title", "category_title", "tags"],
        date_from=date_from, date_to=date_to, body_excerpt_chars=chars))
    rows = listing.get("results") or []
    entries: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        entries.append({
            "id": row.get("id"),
            "title": row.get("title"),
            "date": row.get("date"),
            "author": row.get("fullname"),
            "status": row.get("status_title"),
            "category": row.get("category_title"),
            "tags": row.get("tags") or [],
            "text_excerpt": row.get("body_excerpt") or "",
        })
    return as_json({
        "period": {"date_from": date_from, "date_to": date_to},
        "count": len(entries),
        "paging": listing.get("paging"),
        "entries": entries,
        "note": f"Entry bodies are plain-text and truncated to {chars} characters; "
                "call get_experiment(id) for the complete body and metadata.",
    })


@mcp.tool()
async def get_experiment_template(id: int, include_steps: bool = False,
                                  include_revisions: bool = False) -> str:
    """Fetch a single elabFTW experiment template by its numeric ID. Returns the full template record
    including body, metadata and, with include_steps, the steps a new experiment would inherit. Use
    list_experiment_templates to discover templates and create_experiment_from_template to create an
    experiment from one. Always safe to call; never writes anything."""
    return as_json(await _get_entity("experiments_templates", id, include_steps=include_steps,
                                     include_revisions=include_revisions))


@mcp.tool()
async def get_item_type(id: int, include_steps: bool = False,
                        include_revisions: bool = False) -> str:
    """Fetch a single elabFTW item type by its numeric ID. Returns the full item type record including
    body, metadata and, with include_steps, its default steps. Use list_item_types to discover item
    types. Always safe to call; never writes anything."""
    return as_json(await _get_entity("items_types", id, include_steps=include_steps,
                                     include_revisions=include_revisions))


async def _team_catalogue(endpoint: str, team_id: Any) -> str:
    api = client()
    resolved = await resolve_team_id(api, team_id)
    items = await api.list_json(f"teams/{resolved}/{endpoint}")
    return as_json({"team_id": resolved, "count": len(items), "results": items})


@mcp.tool()
async def list_experiment_categories(team_id: str = "current") -> str:
    """List all experiment categories for the active elabFTW team. Specify team_id='current'
    (default) or a numeric team ID. Returns id, title, color and is_default per category — use those
    ids when filtering list_experiments by category. Always safe to call; never writes anything."""
    return await _team_catalogue("experiments_categories", team_id)


@mcp.tool()
async def list_experiment_statuses(team_id: str = "current") -> str:
    """List all experiment statuses for the active eLabFTW team. Specify team_id='current' (default)
    or a numeric team ID. Read-only."""
    return await _team_catalogue("experiments_status", team_id)


@mcp.tool()
async def list_item_categories(team_id: str = "current") -> str:
    """List all item categories (resource categories) for the active eLabFTW team. Specify
    team_id='current' (default) or a numeric team ID. Use the returned ids when filtering list_items
    by category. Always safe to call; never writes anything."""
    return await _team_catalogue("resources_categories", team_id)


@mcp.tool()
async def list_item_statuses(team_id: str = "current") -> str:
    """List all item statuses (resource statuses) for the active eLabFTW team. Specify
    team_id='current' (default) or a numeric team ID. Read-only."""
    return await _team_catalogue("items_status", team_id)


@mcp.tool()
async def get_connection_info() -> str:
    """Return connection and session details for the active server: eLabFTW base URL, authenticated
    user, active team, effective server mode (read-only vs write-enabled), enabled tool groups, and a
    category catalogue (experiments and items) for the active team. Always safe to call; never writes
    anything."""
    from ..config import get_config
    from ..policy import current_profile, effective_flags

    api = client()
    config = get_config()
    me = await safe_fetch(api.get_json("users/me", cacheable=True))
    team_id = (me or {}).get("team") if isinstance(me, dict) else None
    categories: dict[str, Any] = {}
    for label, endpoint in (("experiments", "experiments_categories"), ("items", "resources_categories")):
        if team_id:
            categories[label] = await safe_fetch(api.list_json(f"teams/{team_id}/{endpoint}"))
        else:
            categories[label] = {"unavailable": "no active team"}
    flags = effective_flags()
    enabled_groups = sorted(k[len("write_"):] for k, v in flags.items() if v)
    return as_json({
        "base_url": api.base_url,
        "user": {
            "userid": (me or {}).get("userid") if isinstance(me, dict) else None,
            "fullname": (me or {}).get("fullname") if isinstance(me, dict) else None,
            "team": team_id,
        } if isinstance(me, dict) else me,
        "server_mode": "write_enabled" if flags.get("write_create") or flags.get("write_update") else "readonly",
        "write_profile": current_profile(),
        "enabled_write_groups": enabled_groups,
        "ai_features": {
            "review": config.features.ai_review,
            "tag_suggestions": config.features.tag_suggestions,
            "metadata_suggestions": config.features.metadata_suggestions,
            "ai_available": config.ai_available,
        },
        "scope_context": "team-scoped results (elabFTW API default)",
        "categories": categories,
    })


@mcp.tool()
async def get_current_user_capabilities() -> str:
    """Return a sanitized subset of the current user's capabilities and team roles. Calls /users/me
    and returns only the fields relevant for capability detection: userid, fullname, current team id,
    team memberships (id, name, is_admin, is_owner, is_archived), is_sysadmin,
    can_manage_compounds and can_manage_inventory_locations. Sensitive fields (email, API keys,
    signatures, preferences) are deliberately omitted."""
    api = client()
    me = await api.get_json("users/me", cacheable=True)
    caps = await team_caps(api)
    if not isinstance(me, dict):
        return as_json({"unavailable": "unexpected /users/me response"})
    teams = [
        {k: t.get(k) for k in ("id", "name", "is_admin", "is_owner", "is_archived")}
        for t in (me.get("teams") or []) if isinstance(t, dict)
    ]
    return as_json({
        "userid": me.get("userid"),
        "fullname": me.get("fullname"),
        "current_team": me.get("team"),
        "teams": teams,
        "is_sysadmin": me.get("is_sysadmin"),
        "can_manage_compounds": int(caps.get("can_manage_compounds") or 0),
        "can_manage_inventory_locations": int(caps.get("can_manage_inventory_locations") or 0),
        "team_caps": caps,
    })


@mcp.tool()
async def refresh_team_caps() -> str:
    """Refresh and return the cached team capability flags for the current session. Fetches the
    team record, sanitizes the capability fields used for policy checks, updates the cache and
    returns the sanitized team_caps object. Does not write to eLabFTW resources."""
    api = client()
    caps = await team_caps(api, refresh=True)
    return as_json({"team_caps": caps})
