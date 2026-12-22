"""Write-scope policy: what the current token/profile is allowed to do."""
from __future__ import annotations

from .config import get_config
from .credentials import hosted_mode, write_profile_var
from .errors import WriteNotAllowed

FLAG_LABELS = {
    "write_comments": "adding comments",
    "write_tags": "changing tags",
    "write_metadata": "changing metadata",
    "write_links": "creating or removing links",
    "write_create": "creating entities",
    "write_update": "updating entities",
    "write_steps": "changing steps",
}


def _unset_profile() -> str | None:
    """What an unset write profile means: read-only in hosted mode, the host
    flags in stdio mode (stdio relies on the unset profile today)."""
    return "r" if hosted_mode() else None


def effective_flags() -> dict[str, bool]:
    config = get_config()
    profile = write_profile_var.get()
    if profile is None:
        profile = _unset_profile()
    flags = config.effective_write_flags(profile)
    if not config.features.write_enabled:
        return {k: False for k in flags}
    return flags


def current_profile() -> str:
    return write_profile_var.get() or ("r" if hosted_mode() else "f")


def is_allowed(flag: str) -> bool:
    return bool(effective_flags().get(flag, False))


def require(flag: str) -> None:
    """Raise a readable error when the current scope forbids this operation."""
    if is_allowed(flag):
        return
    action = FLAG_LABELS.get(flag, flag)
    profile = current_profile()
    raise WriteNotAllowed(
        f"Not permitted: this token/host is not allowed to perform {action} "
        f"(effective write scope profile '{profile}'). Ask for a token with a wider scope."
    )
