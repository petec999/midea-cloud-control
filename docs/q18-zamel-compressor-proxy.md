# Airwell Q18/0: optional compressor-activity estimate from dedicated ZAMEL

This is an **inference from mains input**, not a frequency, defrost or compressor diagnostic. It does not expose firmware internals. It does not write to the appliance or access NetHome/SmartHome accounts.

## Evidence behind the starting threshold

The selected Jaśminowa unit has a dedicated **ZAMEL LEW-01** power meter:

`sensor.zamel_lew_01_electricity_meter_power_active_phase_1` (W).

Live readings from 2026-12-01: standby average 5.65–5.70 W (max 6.32 W), rising to 405.83 W mean during startup and 969.52 W mean / 1274.04 W maximum in the next 5-minute bin. The 200 W threshold is a **provisional engineering heuristic**, well above observed standby and below confirmed heating draw, not a calibrated boundary across all operating modes.

## Optional YAML helper (NOT installed automatically)

Source: [ha-airwell-zamel-compressor-proxy.yaml](../examples/ha-airwell-zamel-compressor-proxy.yaml).

It creates one template binary sensor with availability protection, 60-second delay on and 120-second delay off; therefore transient/invalid readings should not toggle the output immediately. It never writes to the AC. Verify the HA package inclusion mechanism and existing entity name/unique ID **before** adding it; this repository does not edit `configuration.yaml`, because the owner's existing YAML contains local managed C0 customizations and earlier installer safety checks detected ambiguous layouts.

The helper must be labeled **likely compressor running**, not compressor Hz, and should not be used to calculate COP or automatically declare defrost. During outdoor defrost input may remain high; motors, heaters and unusual load transitions can affect the watt reading.

## Source-specific route to true internal telemetry

1. **LAN token limitation:** NetHome Plus now rejects token retrieval with code 9999 for many newer V3 devices. Some 00000Q18 devices also reject a local V3 handshake even when token/key have been obtained. Therefore do not silently rebind this working device into another vendor account just to try LAN. See upstream [NetHome incident](https://github.com/wuwentao/midea_ac_lan/issues/1034) and [Q18 V3 error](https://github.com/kovapatrik/homebridge-midea-platform/issues/180).
2. **Specific subtype 0 evidence:** other Q18 subtype-0 systems have provided LAN B5 capability replies, but another Q18 firmware has rejected V3 auth. Model code alone does not establish available measurements. See [HA core issue 185149](https://github.com/home-assistant/core/issues/185149).
3. **Manufacturer service display:** the Airwell HDH service manual documents Fr/FT/T2/T3/TP and fan data on the indoor unit's service-information display, but does not publish an HA-readable serial interface. This is the closest supported non-cloud route to verify actual compressor frequency without changing account binding, provided the exact physical model and remote are compatible.
4. **Preserve Wi-Fi while investigating serial data:** [midea-uartsniffer](https://github.com/reneklootwijk/midea-uartsniffer) documents an intermediary serial bridge which observes original SmartKey-to-appliance traffic. This is not a passive network tap, not plug-and-play for Airwell Q18, and may interrupt operation during hardware work. Hardware voltage/pinout, electrical isolation and Wi-Fi preservation must be checked by a qualified technician. Seeing regular C0 on serial also does not imply the factory module polls engineering C1 groups.

**Bottom line:** expose a truthfully labeled power-based indicator today if needed. True Hz/coil/defrost telemetry still requires a genuine C1/A5/service response on a compatible interface, not another decoder or guessed watt-to-Hz calibration.
