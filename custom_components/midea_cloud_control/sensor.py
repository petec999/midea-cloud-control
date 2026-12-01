"""Read-only sensor entities from the ordinary state response."""
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTemperature, EntityCategory

from .c0_diagnostics import c0_snapshot
from .const import DOMAIN
from .entity import MideaCloudEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        MideaTemperature(coordinator, "indoor_temperature"),
        MideaTemperature(coordinator, "outdoor_temperature"),
        MideaErrorCode(coordinator, "error_code"),
        MideaC0Trace(coordinator),
    ])


class MideaTemperature(MideaCloudEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        return self.value


class MideaErrorCode(MideaCloudEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        return self.value


class MideaC0Trace(MideaCloudEntity, SensorEntity):
    """Temporary raw C0 diagnostics from normal polls, disabled by default."""
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_name = "C0 diagnostic bytes"

    def __init__(self, coordinator):
        super().__init__(coordinator, "c0_diagnostic_bytes")
        self._attr_translation_key = None

    @property
    def value(self):
        return c0_snapshot(getattr(self.coordinator.data, "payload", None))

    @property
    def native_value(self):
        value = self.value
        return None if value is None else value["payload_hex"]

    @property
    def extra_state_attributes(self):
        value = self.value
        return None if value is None else {
            key: val for key, val in value.items() if key != "payload_hex"
        }
