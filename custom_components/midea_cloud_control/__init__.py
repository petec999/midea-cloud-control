"""Midea Cloud Control integration.

Controls Midea-protocol appliances via the vendor cloud's transparent-send
endpoint, for devices that cannot be controlled locally because Midea retired
the token service that local control depends on.
"""

from __future__ import annotations

import logging

import voluptuous as vol
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import CloudError, MideaCloudClient
from .const import CONF_APPLIANCE_ID, CONF_APPLIANCE_NAME, CONF_CLOUD, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN, PLATFORMS
from .coordinator import MideaCloudCoordinator
from .q18_read import MODES
from .q18_lua_metadata import MODE as LUA_METADATA_MODE
from .q18_lua_audit import MODE as LUA_AUDIT_MODE

_LOGGER = logging.getLogger(__name__)

DIAGNOSTIC_SERVICE = "diagnostic_read"
_DIAGNOSTIC_SCHEMA = vol.Schema({
    vol.Optional("mode", default="state"): vol.In(("state", "group1", LUA_METADATA_MODE, LUA_AUDIT_MODE, *MODES)),
    vol.Optional("entry_id"): str,
})


async def _async_diagnostic_read(hass: HomeAssistant, call: ServiceCall) -> dict:
    """Use a loaded integration coordinator, never a separate cloud login."""
    coordinators = hass.data.get(DOMAIN, {})
    entry_id = call.data.get("entry_id")
    if entry_id is None:
        if len(coordinators) != 1:
            raise HomeAssistantError("Specify entry_id when the integration has multiple entries")
        coordinator = next(iter(coordinators.values()))
    else:
        coordinator = coordinators.get(entry_id)
        if coordinator is None:
            raise HomeAssistantError("Requested integration entry is not loaded")
    try:
        return await coordinator.client.diagnostic_read(
            coordinator.appliance_id, mode=call.data["mode"]
        )
    except CloudError:
        # Keep credentials, appliance IDs and raw cloud payloads out of service data.
        raise HomeAssistantError("Diagnostic cloud read failed") from None




async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a config entry."""
    client = MideaCloudClient(
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        entry.data[CONF_CLOUD],
        session=async_get_clientsession(hass),
    )

    try:
        await client.connect()
    except CloudError as err:
        raise ConfigEntryNotReady(f"Could not log in to {entry.data[CONF_CLOUD]}: {err}") from err

    coordinator = MideaCloudCoordinator(
        hass, client,
        int(entry.data[CONF_APPLIANCE_ID]),
        entry.data[CONF_APPLIANCE_NAME],
        timedelta(seconds=entry.options.get(CONF_SCAN_INTERVAL, int(DEFAULT_SCAN_INTERVAL.total_seconds()))),
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    if not hass.services.has_service(DOMAIN, DIAGNOSTIC_SERVICE):
        async def _handle_diagnostic(call: ServiceCall) -> dict:
            return await _async_diagnostic_read(hass, call)

        hass.services.async_register(
            DOMAIN, DIAGNOSTIC_SERVICE, _handle_diagnostic,
            schema=_DIAGNOSTIC_SCHEMA,
            supports_response=SupportsResponse.ONLY,
        )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, DIAGNOSTIC_SERVICE)
    return unloaded


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
