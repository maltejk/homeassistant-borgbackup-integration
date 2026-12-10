"""BorgBackup repair flows."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

from . import AddonError, BorgEntry
from .const import DOMAIN, ISSUE_DATA_DETAIL, ISSUE_DATA_ENTRY_ID

_LOG = logging.getLogger(__name__)


class BreakLockRepairFlow(RepairsFlow):
    """Let the user break a stale Borg repository lock.

    Raised for the `repo_locked` issue. On confirmation the add-on runs
    `borg break-lock`; finishing the flow removes the issue. Breaking a lock
    that another machine really holds can corrupt the repository, which is
    why this is an explicit, warned user decision rather than automatic.
    """

    def __init__(self, entry_id: str, detail: str) -> None:
        self._entry_id = entry_id
        self._detail = detail

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        entry: BorgEntry | None = self.hass.config_entries.async_get_entry(
            self._entry_id
        )
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await entry.runtime_data.break_lock()
            except AddonError as exc:
                _LOG.warning("Breaking the Borg repository lock failed: %s", exc)
                errors["base"] = "break_lock_failed"
            else:
                return self.async_create_entry(data={})

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"title": entry.title, "detail": self._detail},
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Return the fix flow for a fixable BorgBackup issue."""
    data = data or {}
    entry_id = data.get(ISSUE_DATA_ENTRY_ID)
    if isinstance(entry_id, str):
        return BreakLockRepairFlow(entry_id, str(data.get(ISSUE_DATA_DETAIL) or ""))
    _LOG.debug("%s issue %s has no entry_id; using plain confirm", DOMAIN, issue_id)
    return ConfirmRepairFlow()
