"""Tool profiles: which tools exist at all on this server.

Three layers narrow access, in this order:

1. ``server.tool_profile`` — this module. Server-wide ceiling, applied once at
   start-up by removing tools from the server registry.
2. Feature flags (``features.write_*``) plus the token profile (r/h/f) — decide
   whether a tool that exists may actually run.
3. The per-token tool list in hosted mode — narrows further, never widens.

Layer 1 exists because a tool that is visible but always refuses is worse than a
tool that is absent: the model spends context on it and keeps trying. Same three
profile names as elabrmcp, so both servers describe themselves the same way.
"""
from __future__ import annotations

from typing import Any

# ── Tool classes ─────────────────────────────────────────────────────────────
# Read-only: never touches eLabFTW state.
READ_TOOLS: tuple[str, ...] = (
    "get_connection_info",
    "get_current_user_capabilities",
    "refresh_team_caps",
    "resolve_entity_by_query",
    "get_experiment",
    "list_experiments",
    "summarize_period_context",
    "get_item",
    "list_items",
    "get_experiment_template",
    "list_experiment_templates",
    "get_item_type",
    "list_item_types",
    "list_experiment_categories",
    "list_experiment_statuses",
    "list_item_categories",
    "list_item_statuses",
    "list_steps",
    "get_entity_links",
    "expand_links_network",
    "review_experiment",
    "suggest_tags",
    "suggest_metadata",
    "list_comments",
    "list_uploads",
    "list_revisions",
    "list_step_groups",
    "list_upload_groups",
    "list_reactions",
)

# Hybrid writes: annotations only — a comment, tags, metadata values. Reversible
# and clearly attributable, which is why they are the "h" profile.
HYBRID_WRITE_TOOLS: tuple[str, ...] = (
    "apply_tag_suggestions",
    "add_ai_review_comment",
    "update_entity_metadata",
    "add_comment",
    "update_comment",
    "delete_comment",
)

# Full writes: create, overwrite, delete, relink.
FULL_WRITE_TOOLS: tuple[str, ...] = (
    "create_experiment",
    "create_item",
    "create_experiment_from_template",
    "update_experiment_body",
    "update_item_body",
    "update_entity_fields",
    "upload_image_from_content",
    "add_step",
    "update_step",
    "toggle_step",
    "delete_step",
    "ensure_link",
    "ensure_link_by_query",
    "bulk_ensure_links",
    "delete_link",
    "bulk_delete_links",
    "restore_revision",
    "create_step_group",
    "update_step_group",
    "reorder_step_groups",
    "delete_step_group",
    "create_upload_group",
    "update_upload_group",
    "reorder_upload_groups",
    "delete_upload_group",
)

ALL_TOOLS: tuple[str, ...] = READ_TOOLS + HYBRID_WRITE_TOOLS + FULL_WRITE_TOOLS

# ── Profiles ────────────────────────────────────────────────────────────────

# The 16 tools an agent needs to orient itself and read records. Everything
# else has to be asked for by name.
READONLY_MINIMAL: tuple[str, ...] = (
    "get_connection_info",
    "get_current_user_capabilities",
    "resolve_entity_by_query",
    "get_experiment",
    "list_experiments",
    "get_item",
    "list_items",
    "get_experiment_template",
    "list_experiment_templates",
    "get_item_type",
    "list_item_types",
    "list_experiment_categories",
    "list_experiment_statuses",
    "list_item_categories",
    "list_item_statuses",
    "list_steps",
)

# Everything read-only, including the graph and the AI readers.
READONLY_EXPANDED: tuple[str, ...] = READ_TOOLS

# Reads plus the writes that the feature flags allow.
HYBRID: tuple[str, ...] = ALL_TOOLS

TOOL_PROFILES: dict[str, tuple[str, ...]] = {
    "readonly-minimal": READONLY_MINIMAL,
    "readonly-expanded": READONLY_EXPANDED,
    "hybrid": HYBRID,
}

PROFILE_NAMES: tuple[str, ...] = tuple(TOOL_PROFILES)

# Profiles that must never be able to write, whatever the feature flags say.
READONLY_PROFILES = ("readonly-minimal", "readonly-expanded")

# Features a minimal server does not offer at all.
MINIMAL_DISABLED_FEATURES = (
    "write_enabled",
    "ai_review",
    "tag_suggestions",
    "metadata_suggestions",
    "low_level_tools",
)


class ProfileError(ValueError):
    """The configured profile name is not one of the three."""


def normalize_profile(value: Any, *, write_enabled: bool | None = None) -> str:
    """Resolve a configured profile name, deriving the default from write mode.

    An unset profile keeps the behaviour of an existing deployment: read-only
    mode gets the full read set, write mode gets everything. Same rule as
    elabrmcp, so a config file can move between the two servers unchanged.
    """
    if value is None or not str(value).strip():
        return "hybrid" if write_enabled else "readonly-expanded"
    profile = str(value).strip().lower()
    if profile not in TOOL_PROFILES:
        raise ProfileError(
            f"server.tool_profile must be one of: {', '.join(PROFILE_NAMES)} "
            f"(got {profile!r})"
        )
    return profile


def tools_for_profile(profile: str) -> tuple[str, ...]:
    try:
        return TOOL_PROFILES[profile]
    except KeyError as exc:
        raise ProfileError(
            f"server.tool_profile must be one of: {', '.join(PROFILE_NAMES)} "
            f"(got {profile!r})"
        ) from exc


def apply_profile_to_features(config: Any, profile: str) -> None:
    """A read-only profile wins over the feature flags, never the other way round."""
    if profile not in READONLY_PROFILES:
        return
    config.features.write_enabled = False
    if profile == "readonly-minimal":
        for name in MINIMAL_DISABLED_FEATURES[1:]:
            setattr(config.features, name, False)


def _registered_tools(server: Any) -> list[str]:
    """Tool names currently registered, sync so this can run at import time.

    ``MCPServer.list_tools`` is a coroutine; the manager behind it is not.
    """
    manager = getattr(server, "_tool_manager", None)
    if manager is not None:
        return [tool.name for tool in manager.list_tools()]
    return [tool.name for tool in getattr(server, "_tools", [])]


def apply_tool_profile(server: Any, profile: str) -> list[str]:
    """Remove every tool the profile does not contain; return the removed names.

    Runs once at start-up. Irreversible by design: a tool removed here cannot be
    switched back on per token.
    """
    keep = set(tools_for_profile(profile))
    removed = []
    for name in _registered_tools(server):
        if name not in keep:
            server.remove_tool(name)
            removed.append(name)
    return sorted(removed)
