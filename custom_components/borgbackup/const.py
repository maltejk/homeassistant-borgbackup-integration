"""BorgBackup integration constants."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from homeassistant.util.hass_dict import HassKey

DOMAIN: Final = "borgbackup"

# --- Add-on connection ---
CONF_HOST = "host"
CONF_PORT = "port"
CONF_API_KEY = "api_key"

# --- Add-on defaults ---
ADDON_SLUG: Final = "borgbackup"
DEFAULT_PORT: Final = 8774

# --- Borg archive naming ---
# All HA-managed archives are prefixed with this string so they can be
# distinguished from other archives the user may have in the same repo.
ARCHIVE_PREFIX: Final = "ha-"

# --- Listing cache ---
LISTING_CACHE_SECONDS: Final = 300

# --- Upload/download timeouts ---
# aiohttp's default ClientTimeout(total=300) kills a large backup transfer
# mid-stream: the add-on doesn't respond until the whole tar is written to
# borg (upload) or extracted (download), which for multi-GB backups or an
# SSH-remote repo easily exceeds 5 minutes. `total=None` removes the overall
# deadline for every call that runs borg (list/delete/break-lock too: the
# add-on's own `borg_timeout` option may exceed 300s for slow borg servers);
# sock_connect/sock_read still bound how long a genuinely stuck connection
# can hang.
TRANSFER_SOCK_CONNECT_TIMEOUT: Final = 30
TRANSFER_SOCK_READ_TIMEOUT: Final = 3600

# --- Add-on borg error codes ---
# Returned by the add-on as `{"error": <code>, "message", "detail"}` in the
# body of a failed request (add-on 2.2.0+). Must match the add-on's
# `_ERROR_MESSAGES`. Each code is also a repair-issue and exception
# translation key in strings.json.
BORG_ERROR_REPO_LOCKED: Final = "repo_locked"
BORG_ERROR_CODES: Final = frozenset(
    {
        BORG_ERROR_REPO_LOCKED,
        "connection_failed",
        "ssh_auth_failed",
        "host_key_changed",
        "passphrase_incorrect",
        "timeout",
        "unknown",
    }
)
# Codes the user can fix from the repair issue itself (via a fix flow).
FIXABLE_BORG_ERRORS: Final = frozenset({BORG_ERROR_REPO_LOCKED})

# Max characters of borg output shown in a repair issue.
ISSUE_DETAIL_MAX_CHARS: Final = 500

# Repair-issue `data` keys: the config entry the issue belongs to, and the
# borg output (fix flows only get `data`, not the issue's placeholders).
ISSUE_DATA_ENTRY_ID: Final = "entry_id"
ISSUE_DATA_DETAIL: Final = "detail"


def borg_issue_id(entry_id: str) -> str:
    """Return the repair-issue ID used for a config entry's borg errors.

    One issue per entry: a new error replaces the previous one instead of
    piling up a stale issue per error code.
    """
    return f"borg_error_{entry_id}"


# --- Internal HA keys ---
AGENT_LISTENER_KEY: HassKey[list[Callable[[], None]]] = HassKey(
    f"{DOMAIN}.agent_listeners"
)
