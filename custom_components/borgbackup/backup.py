"""BorgBackup backup-agent implementation."""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from time import monotonic
from typing import Any

from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupAgentError,
    BackupNotFound,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from . import (
    AddonAuthError,
    AddonBorgError,
    AddonConnectionError,
    AddonError,
    AddonNotFoundError,
    BorgAddonClient,
    BorgEntry,
)
from .const import (
    AGENT_LISTENER_KEY,
    ARCHIVE_PREFIX,
    DOMAIN,
    FIXABLE_BORG_ERRORS,
    ISSUE_DATA_DETAIL,
    ISSUE_DATA_ENTRY_ID,
    ISSUE_DETAIL_MAX_CHARS,
    LISTING_CACHE_SECONDS,
    borg_issue_id,
)

_LOG = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Error-handling decorator
# ---------------------------------------------------------------------------


def _wrap_addon_errors[T](
    fn: Callable[..., Coroutine[Any, Any, T]],
) -> Callable[..., Coroutine[Any, Any, T]]:
    """Translate AddonError subclasses into BackupAgentError / BackupNotFound.

    A classified borg failure (`AddonBorgError`) is additionally raised as a
    repair issue on the agent's config entry, so the user sees what went
    wrong in Settings → Repairs and can act on it.
    """

    @functools.wraps(fn)
    async def _inner(*a: Any, **kw: Any) -> T:
        try:
            return await fn(*a, **kw)
        except AddonBorgError as exc:
            if a and isinstance(a[0], BorgBackupAgent):
                a[0]._report_borg_error(exc)
            raise BackupAgentError(
                translation_domain=DOMAIN,
                translation_key=exc.code,
            ) from exc
        except AddonNotFoundError as exc:
            raise BackupNotFound(str(exc)) from exc
        except AddonAuthError as exc:
            raise BackupAgentError(
                translation_domain=DOMAIN,
                translation_key="invalid_api_key",
            ) from exc
        except AddonConnectionError as exc:
            raise BackupAgentError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
            ) from exc
        except AddonError as exc:
            raise BackupAgentError(
                translation_domain=DOMAIN,
                translation_key="addon_error",
            ) from exc

    return _inner  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Module-level helpers (registered in backup.py, called from __init__.py)
# ---------------------------------------------------------------------------


async def async_get_backup_agents(hass: HomeAssistant) -> list[BackupAgent]:
    """Return one agent per loaded config entry."""
    entries: list[BorgEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    return [BorgBackupAgent(hass, e) for e in entries]


@callback
def async_register_backup_agents_listener(
    hass: HomeAssistant,
    *,
    listener: Callable[[], None],
    **kwargs: Any,
) -> Callable[[], None]:
    """Subscribe to agent add/remove notifications; returns an unsubscribe handle."""
    listeners = hass.data.setdefault(AGENT_LISTENER_KEY, [])
    listeners.append(listener)

    @callback
    def _unsubscribe() -> None:
        listeners.remove(listener)
        if not listeners:
            del hass.data[AGENT_LISTENER_KEY]

    return _unsubscribe


# ---------------------------------------------------------------------------
# Backup agent
# ---------------------------------------------------------------------------


class BorgBackupAgent(BackupAgent):
    """Stores Home Assistant backups via the BorgBackup add-on."""

    domain = DOMAIN

    def __init__(self, hass: HomeAssistant, entry: BorgEntry) -> None:
        super().__init__()
        self._hass = hass
        self._client: BorgAddonClient = entry.runtime_data
        self._entry = entry
        self.name = entry.title
        self.unique_id = entry.entry_id
        self._listing: dict[str, AgentBackup] = {}
        self._listing_valid_until: float = 0.0

    # -- public BackupAgent interface ----------------------------------------

    @_wrap_addon_errors
    async def async_download_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> AsyncIterator[bytes]:
        """Stream a backup archive from the Borg repository via the add-on."""
        await self._resolve(backup_id)  # raises BackupNotFound if missing
        stream = await self._client.download_backup(backup_id)
        self._clear_borg_issue()

        # `_wrap_addon_errors` only covers this coroutine's own execution, not
        # the caller's later iteration of the stream it returns — translate
        # an AddonError raised mid-stream (e.g. the connection dropping)
        # here too, or it would reach HA's backup manager untranslated.
        async def _wrapped() -> AsyncIterator[bytes]:
            try:
                async for chunk in stream:
                    yield chunk
            except AddonError as exc:
                raise BackupAgentError(
                    translation_domain=DOMAIN,
                    translation_key="cannot_connect",
                ) from exc

        return _wrapped()

    @_wrap_addon_errors
    async def async_upload_backup(
        self,
        *,
        open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
        backup: AgentBackup,
        **kwargs: Any,
    ) -> None:
        """Upload a backup to the Borg repository via the add-on."""
        await self._client.upload_backup(
            backup_id=backup.backup_id,
            backup_meta=json.dumps(backup.as_dict()),
            open_stream=open_stream,
        )
        self._clear_borg_issue()
        self._drop_cache()

    @_wrap_addon_errors
    async def async_delete_backup(self, backup_id: str, **kwargs: Any) -> None:
        """Delete a backup from the Borg repository via the add-on."""
        await self._resolve(backup_id)  # raises BackupNotFound if missing
        await self._client.delete_backup(backup_id)
        self._clear_borg_issue()
        self._drop_cache()

    @_wrap_addon_errors
    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        """Return every backup known to the Borg repository."""
        return list((await self._fetch_listing()).values())

    @_wrap_addon_errors
    async def async_get_backup(self, backup_id: str, **kwargs: Any) -> AgentBackup:
        """Return metadata for a single backup."""
        return await self._resolve(backup_id)

    # -- internal helpers ----------------------------------------------------

    async def _resolve(self, backup_id: str) -> AgentBackup:
        """Look up *backup_id* in the cache or raise ``BackupNotFound``."""
        listing = await self._fetch_listing()
        if (entry := listing.get(backup_id)) is not None:
            return entry
        raise BackupNotFound(f"Backup {backup_id} not found")

    @callback
    def _report_borg_error(self, exc: AddonBorgError) -> None:
        """Create (or replace) this entry's repair issue for a borg failure."""
        detail = (exc.detail or exc.message)[-ISSUE_DETAIL_MAX_CHARS:]
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            borg_issue_id(self._entry.entry_id),
            is_fixable=exc.code in FIXABLE_BORG_ERRORS,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=exc.code,
            translation_placeholders={"title": self._entry.title, "detail": detail},
            data={ISSUE_DATA_ENTRY_ID: self._entry.entry_id, ISSUE_DATA_DETAIL: detail},
        )

    @callback
    def _clear_borg_issue(self) -> None:
        """Remove the repair issue once the add-on talks to borg successfully."""
        ir.async_delete_issue(self._hass, DOMAIN, borg_issue_id(self._entry.entry_id))

    def _drop_cache(self) -> None:
        """Force the next listing call to re-fetch from the add-on."""
        self._listing_valid_until = 0.0
        self._listing = {}

    async def _fetch_listing(self) -> dict[str, AgentBackup]:
        """Return all backups, re-fetching from the add-on when cache is stale."""
        if monotonic() <= self._listing_valid_until:
            return self._listing

        raw_backups = await self._client.list_backups()
        self._clear_borg_issue()
        result: dict[str, AgentBackup] = {}

        for raw in raw_backups:
            try:
                parsed = AgentBackup.from_dict(raw)
            except (KeyError, TypeError) as exc:
                _LOG.warning("Skipping backup with invalid metadata: %s", exc)
                continue
            result[parsed.backup_id] = parsed

        self._listing = result
        self._listing_valid_until = monotonic() + LISTING_CACHE_SECONDS
        return result
