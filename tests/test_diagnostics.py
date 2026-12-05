"""Tests for the 2N diagnostics."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from .conftest import SERIAL, FakeClients


async def test_diagnostics_redact_personal_data(
    hass: HomeAssistant, hass_client, fake_clients: FakeClients, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)

    text = json.dumps(result)
    for secret in (SERIAL, "7c-1e-b3-00-00-00", "192.0.2.10", "secret", '"ha"'):
        assert secret not in text
    assert result["entry"]["data"]["password"] == "**REDACTED**"
    assert result["capabilities"]["info"]["variant"] == "2N IP Verso"
    assert result["status"]["accounts"][1]["registered"] is True
