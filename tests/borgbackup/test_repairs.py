#
# Tests for BorgBackup – repairs.py
#
# Unit tests for the "repository is locked" fix flow.
#
# To run: pytest tests/borgbackup/test_repairs.py
#

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.repairs import ConfirmRepairFlow
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

from custom_components.borgbackup import AddonBorgError
from custom_components.borgbackup.repairs import (
    BreakLockRepairFlow,
    async_create_fix_flow,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_flow(
    entry: MagicMock | None, detail: str = "lock detail"
) -> BreakLockRepairFlow:
    flow = BreakLockRepairFlow("entry_abc", detail)
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry = MagicMock(return_value=entry)
    flow.handler = "borgbackup"
    flow.flow_id = "flow_1"
    return flow


def _make_entry(state: ConfigEntryState = ConfigEntryState.LOADED) -> MagicMock:
    entry = MagicMock()
    entry.title = "BorgBackup"
    entry.state = state
    entry.runtime_data.break_lock = AsyncMock()
    return entry


# ---------------------------------------------------------------------------
# async_create_fix_flow
# ---------------------------------------------------------------------------


class TestCreateFixFlow:
    """Tests for async_create_fix_flow."""

    async def test_returns_break_lock_flow(self):
        flow = await async_create_fix_flow(
            MagicMock(), "borg_error_x", {"entry_id": "x", "detail": "d"}
        )
        assert isinstance(flow, BreakLockRepairFlow)
        assert flow._entry_id == "x"
        assert flow._detail == "d"

    async def test_without_entry_id_falls_back_to_confirm(self):
        flow = await async_create_fix_flow(MagicMock(), "borg_error_x", None)
        assert isinstance(flow, ConfirmRepairFlow)


# ---------------------------------------------------------------------------
# BreakLockRepairFlow
# ---------------------------------------------------------------------------


class TestBreakLockRepairFlow:
    """Tests for BreakLockRepairFlow."""

    async def test_init_shows_confirm_form_with_placeholders(self):
        entry = _make_entry()
        result = await _make_flow(entry).async_step_init()
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "confirm"
        assert result["description_placeholders"] == {
            "title": "BorgBackup",
            "detail": "lock detail",
        }
        entry.runtime_data.break_lock.assert_not_awaited()

    async def test_confirm_breaks_lock_and_finishes(self):
        entry = _make_entry()
        result = await _make_flow(entry).async_step_confirm({})
        entry.runtime_data.break_lock.assert_awaited_once()
        assert result["type"] is FlowResultType.CREATE_ENTRY

    async def test_failure_shows_error_and_keeps_flow_open(self):
        entry = _make_entry()
        entry.runtime_data.break_lock = AsyncMock(
            side_effect=AddonBorgError("connection_failed", "x", "")
        )
        result = await _make_flow(entry).async_step_confirm({})
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "break_lock_failed"}

    async def test_entry_missing_aborts(self):
        result = await _make_flow(None).async_step_confirm({})
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "entry_not_loaded"

    async def test_entry_not_loaded_aborts(self):
        entry = _make_entry(ConfigEntryState.SETUP_RETRY)
        result = await _make_flow(entry).async_step_confirm({})
        assert result["type"] is FlowResultType.ABORT
        entry.runtime_data.break_lock.assert_not_awaited()
