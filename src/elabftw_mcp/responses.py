"""Response shaping shared by the tools (parity with elabrmcp's envelopes)."""
from __future__ import annotations

import html as html_lib
import json
import re
from typing import Any

MAX_TEXT = 60000
STRING_LIMIT = 2000  # long strings are shortened before we ever truncate the envelope


def max_response_chars() -> int:
    """Configured global output cap (characters); env/config can override it."""
    try:
        from .config import get_config

        return max(1000, int(get_config().server.max_response_chars))
    except (ImportError, AttributeError, TypeError, ValueError):
        return MAX_TEXT


def html_to_text(value: Any) -> str:
    """Plain text from an eLabFTW HTML body: tags stripped, images marked, blocks kept."""
    if value is None:
        return ""
    text = str(value)
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?is)<img[^>]*>", " [image] ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</t[dh]>", " ", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|table|blockquote|ul|ol)>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "- ", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = html_lib.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def html_to_markdown(value: Any) -> str:
    """Light HTML-to-markdown conversion: headings, lists, links, emphasis, paragraphs."""
    if value is None:
        return ""
    text = str(value)
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?is)<img[^>]*>", " [image] ", text)
    text = re.sub(r"(?is)<a[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"[\2](\1)", text)
    for level in range(1, 7):
        text = re.sub(rf"(?i)<h{level}[^>]*>(.*?)</h{level}>",
                      lambda m, n=level: "\n" + "#" * n + " " + re.sub(r"<[^>]+>", "", m.group(1)).strip() + "\n",
                      text)
    text = re.sub(r"(?i)<strong[^>]*>(.*?)</strong>|<b[^>]*>(.*?)</b>",
                  lambda m: "**" + (m.group(1) or m.group(2) or "") + "**", text)
    text = re.sub(r"(?i)<em[^>]*>(.*?)</em>|<i[^>]*>(.*?)</i>",
                  lambda m: "*" + (m.group(1) or m.group(2) or "") + "*", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", text)
    text = re.sub(r"(?i)</t[dh]>", " | ", text)
    text = re.sub(r"(?i)</(p|div|tr|h[1-6]|table|blockquote|ul|ol)>", "\n\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def truncate_chars(text: str, max_chars: int | None) -> str:
    """Truncate with an explicit marker; None or <= 0 leaves the text untouched."""
    if max_chars is None:
        return text
    try:
        limit = int(max_chars)
    except (TypeError, ValueError):
        return text
    if limit <= 0 or len(text) <= limit:
        return text
    return f"{text[:limit]}… [truncated: {len(text)} chars total]"


def format_body(body: Any, body_format: str | None = None, max_chars: int | None = None) -> Any:
    """Return the body in the requested format (html/text/markdown) and size."""
    if body is None:
        return body
    text = str(body)
    fmt = (body_format or "").strip().lower()
    if fmt == "text":
        text = html_to_text(text)
    elif fmt == "markdown":
        text = html_to_markdown(text)
    elif fmt in ("", "html"):
        pass
    else:
        # Unknown values are rejected by the tool signature; be safe here.
        text = html_to_text(text)
    return truncate_chars(text, max_chars)


def _shorten_strings(value: Any, limit: int = STRING_LIMIT) -> Any:
    """Recursively shorten oversized string values so the JSON stays valid."""
    if isinstance(value, str):
        if len(value) <= limit:
            return value
        return f"{value[:limit]}… [+{len(value) - limit} chars]"
    if isinstance(value, dict):
        return {key: _shorten_strings(item, limit) for key, item in value.items()}
    if isinstance(value, list):
        return [_shorten_strings(item, limit) for item in value]
    return value


def as_json(payload: Any, *, indent: int = 2) -> str:
    """Render a tool result as JSON text (what the model reads).

    The result is *always* valid JSON: oversized payloads get their long string
    fields shortened first, and only if that is not enough the envelope is cut —
    which would break parsing, so it is reported explicitly instead.
    """
    limit = max_response_chars()
    text = json.dumps(payload, indent=indent, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    shortened = json.dumps(_shorten_strings(payload), indent=indent, ensure_ascii=False, default=str)
    if len(shortened) <= limit:
        return shortened
    return json.dumps({
        "truncated": True,
        "original_characters": len(text),
        "note": "Response truncated; narrow the query, use offset/limit, fields=[...] or "
                "fetch the entity by id.",
        "preview": shortened[: limit // 2],
    }, indent=indent, ensure_ascii=False)


def build_list_response(results: list[Any], *, limit: int, offset: int,
                        filters: dict[str, Any] | None = None,
                        profile: tuple[bool, list[str] | None] | None = None) -> dict[str, Any]:
    """Same envelope as elabrmcp: paging + filters_applied + results.

    ``profile`` is ``(compact, fields)`` — applied here so every list tool
    projects its rows the same way.
    """
    compact, fields = profile if profile else (False, None)
    projected = [project_row(row, fields, compact=compact) for row in results]
    count = len(projected)
    return {
        "paging": {
            "limit": limit,
            "offset": offset,
            "returned_count": count,
            "has_more_note": (
                "The elabFTW API does not return total counts. If returned_count equals "
                f"limit ({limit}), there may be additional results — call again with "
                f"offset = {offset + count}."
            ),
        },
        "filters_applied": filters or {},
        "results": projected,
    }


def normalize_tags(value: Any) -> Any:
    """eLabFTW returns tags either as a list or as a "a|b|c" string — always expose a list."""
    if value is None:
        return []
    if isinstance(value, str):
        return [t for t in (part.strip() for part in value.split("|")) if t]
    if isinstance(value, list):
        out: list[Any] = []
        for item in value:
            if isinstance(item, dict) and "tag" in item:
                out.append(item["tag"])
            elif isinstance(item, str):
                out.append(item)
            else:
                out.append(item)
        return out
    return value


def match_tags(requested: list[str], stored: Any) -> list[str]:
    """Which requested tags the server stored — eLabFTW canonicalises casing ("tga" -> "TGA")."""
    have = {str(tag).casefold(): tag for tag in normalize_tags(stored)}
    return [have[str(tag).casefold()] for tag in requested if str(tag).casefold() in have]


ENTITY_CORE_FIELDS = (
    "id", "title", "date", "category", "category_title", "status", "status_title",
    "tags", "canread", "canwrite", "rating", "custom_id", "state", "created_at",
)

# Fields that are derived duplicates and are dropped from every response; everything
# else is passed through, because the reference implementation returns whole rows and
# a trimmed projection would silently hide fields a client may rely on.
ENTITY_DROP_FIELDS = ("body_html",)


def compact_entity(entity: dict[str, Any], *, drop_body: bool = False) -> dict[str, Any]:
    """Pass a row through (minus derived duplicates), tags normalised to a list."""
    if not isinstance(entity, dict):
        return {"value": entity}
    out = {k: v for k, v in entity.items() if k not in ENTITY_DROP_FIELDS}
    if drop_body:
        out.pop("body", None)
    if "tags" in out:
        out["tags"] = normalize_tags(out["tags"])
    if "metadata" not in out and out.get("extra_fields"):
        out["metadata"] = out["extra_fields"]
    return out


def compact_list(items: list[Any]) -> list[Any]:
    return [compact_entity(i, drop_body=True) if isinstance(i, dict) else i for i in items]


# The row fields a caller needs to read a list result: identity, ownership, status,
# timestamps and the caller's own permissions. Derived from what GET /experiments
# actually returns on 6.1.1.
#
# Dropped on purpose, because each one is a derivative or a UI detail:
#   canread_base / canread_is_immutable  — derive from canread
#   canwrite_base / canwrite_is_immutable — derive from canwrite
#   category_color / category_color_fg / status_color — web UI only
#   tags_decoded / tags_id                — derive from tags
#   orcid, timestampedby, recent_comment, next_step, last_signed_*  — rarely needed
COMPACT_SUMMARY_FIELDS = (
    "id", "title", "custom_id", "date", "created_at", "modified_at", "lastchange",
    "category", "category_title", "status", "status_title",
    "team", "team_name", "userid", "fullname", "firstname", "lastname",
    "rating", "state", "locked", "is_pinned", "timestamped", "signature_count",
    "has_write_access", "canread", "canwrite", "tags", "body_excerpt",
)


def normalize_fields(fields: Any) -> list[str] | None:
    """Validate a caller-supplied field projection; None means 'no projection'."""
    if fields is None:
        return None
    if isinstance(fields, str):
        fields = [part for part in fields.split(",")]
    if not isinstance(fields, (list, tuple, set)):
        raise ValueError("'fields' must be a list of field names")
    cleaned = [str(f).strip() for f in fields if f is not None and str(f).strip()]
    return list(dict.fromkeys(cleaned)) or None


def project_row(row: Any, fields: list[str] | None, *, compact: bool) -> Any:
    """Compact summary (default) or the requested fields of a single row.

    A projection that matches nothing degrades to the id, so a typo in 'fields'
    cannot silently produce an empty list of results that look like no hits.
    """
    if not isinstance(row, dict):
        return row
    if fields:
        present = [name for name in fields if name in row]
        if not present:
            return {"id": row.get("id")}
        return {name: row[name] for name in present}
    if not compact:
        return row
    return {name: row[name] for name in COMPACT_SUMMARY_FIELDS if name in row}


def step_summary(step: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(step, dict):
        return {"value": step}
    return {k: v for k, v in step.items() if k in ("id", "body", "finished", "finished_time", "deadline",
                                                   "deadline_notif", "ordering", "created_at", "immutable")}


def steps_markdown(steps: list[dict[str, Any]]) -> str:
    lines = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        mark = "x" if step.get("finished") else " "
        body = str(step.get("body", "")).splitlines()[0][:160]
        deadline = f" (deadline {step['deadline']})" if step.get("deadline") else ""
        lines.append(f"- [{mark}] {body}{deadline}")
    return "\n".join(lines) or "(no steps)"


def upload_summary(upload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(upload, dict):
        return {"value": upload}
    return {k: v for k, v in upload.items()
            if k in ("id", "real_name", "long_name", "comment", "filesize", "created_at", "state", "type")}


def comment_summary(comment: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(comment, dict):
        return {"value": comment}
    return {k: v for k, v in comment.items()
            if k in ("id", "comment", "created_at", "modified_at", "userid", "fullname")}
