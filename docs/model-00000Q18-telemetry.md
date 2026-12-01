# 00000Q18 / subtype 0 — Airwell/Midea telemetry leads (2026-12-01)

## Grounded identity and latest read-only experiments

The selected Jaśminowa Airwell unit was verified via local UDP discovery:
- Device family AC (`0xAC`), LAN V3, protocol model code **`00000Q18`**, subtype **`0`**.
- A single verified matching discovery response; no metadata conflict; two surrounding cloud C0 control reads succeeded.
- The model code/subtype are protocol metadata, not necessarily the complete commercial model or firmware revision.
- No local TCP authentication was attempted in this discovery. The previous NetHome Plus token lookup ended at cloud error `9999` before local authentication or reads.
- Four additional cloud read candidates (`group0_compact`, `group3_compact`, `humidity_b1`, `louver_vertical_b1`) each returned `3176`, with valid C0 controls before and after. No physical service telemetry was received. `3176` denotes a missing asynchronous relay reply in observed usage; it cannot by itself prove a sensor is absent or which layer failed.
- No device-setting command was sent in these diagnostic trials.

## Exact-model evidence from other hardware

1. **Same model, subtype 8, valid LAN measurements.** [wuwentao/midea_ac_lan #894](https://github.com/wuwentao/midea_ac_lan/issues/894), 2026-07-24, documents `00000Q18` subtype **8**. In the good phase it read 44 Hz compressor frequency, 634 W compressor power, 2 A, 246 V, 31°C condenser, 7.5°C evaporator, 25°C indoor coil and 680 rpm indoor fan. The issue is about intermittent resets to zero or sentinel values in a newer integration release, not about a new cloud endpoint. Do not copy these values or assume subtype-8 capability for the selected subtype-0 unit.

2. **Same model and subtype 0, LAN B5 declarations.** In [home-assistant/core #185149](https://github.com/home-assistant/core/issues/185149), comments dated 2026-10-11 report four `00000Q11` and one `00000Q18`, all subtype **0**, LAN V3. Their local library produced first and second B5 capability replies. The shared decoded results included `energy_stats: false`, `energy_bcd: false`, `humidity: false`, but true display and angle/rate-select declarations in the second response. This supports local B5 operation *on that installation*, not on Jaśminowa, and does not establish that all subtype-0 units lack service-group telemetry. The reporter also described a capability initialization bug dependent on the AC power state.

3. **V3 local authentication can fail independently of cloud token availability.** [Homebridge Midea #180](https://github.com/kovapatrik/homebridge-midea-platform/issues/180) describes a `00000Q18` whose V3 handshake replied `8370...ERROR` despite newly obtained token/key pairs, while app cloud control still worked. [Home Assistant #181116](https://github.com/home-assistant/core/issues/181116) documents another Q18 subtype 5120 where even SmartHome-derived keys did not establish the local session. Thus neither model code nor possession of keys guarantees LAN access; conversely subtype-0 B5 evidence prevents calling all Q18 universally cloud-only.

4. **Do not generalize the Q1A passive A5 decoder.** [midea-lan #318](https://github.com/wuwentao/midea-lan/issues/318) and [PR #319](https://github.com/wuwentao/midea-lan/pull/319) document compressor Hz, outdoor-unit power and T2/T3/TP values in unsolicited A5/notify1 *for `00000Q1A`, subtype 0*, requiring a real authenticated LAN stream. As of 2026-12-01 PR #319 is open and decoder explicitly gates this exact Q1A pair, not Q18. No A5 traffic has been captured on Jaśminowa.

## Actual manufacturer Lua for the Q18 protocol model

[Exact Q18 Lua](https://github.com/wuwentao/midea-lua/blob/main/lua/0xAC/T_0000_AC_00000Q18_2023072401.lua) exists; inspected source is around 167 kB, unlike a generic fallback. Its supported queries include normal C0 state, two B5 capability frames, C1 group 4 power (`41 21 01 44`), C1 group 5 humidity (`41 21 01 45`), and named B1 properties. Group 4's bytes 16–18 are interpreted by both a raw big-endian power field and a BCD-derived alternative `real_time_power_10`. **This is decode logic, not evidence that the unit returned those bytes**. The C1 group-4 and B5 layouts in this file match forms previously tried through the selected NetHome Plus cloud relay and rejected with `3176`. The Lua has no dedicated compressor-frequency or A5 decoder, so it supplies no new safe cloud command for Hz/T2/T3/TP.

## Different possible path: official NetHome Plus “Check”

The vendor app has documented optional self-diagnostic screens: **Function → Check → Detail**. Depending on app, firmware and model, Detail may list *compressor frequency/current, outdoor unit current/voltage, evaporator/condenser/exhaust/ambient temperature*. Historical documentation:
- [NetHome Plus manual, Check/Detail](https://www.airo-hvac.com/fichas-tecnicas/NETHOME-PLUS.pdf#page=23).
- [Midea Wi-Fi app English manual, Check](https://midea.bg/klimatici-midea/wi-if-upravlenie-midea/user-manual-for-midea-wi-fi-for-air-conditioners.pdf#page=13).
- [NetHome Plus iOS release history](https://apps.apple.com/pl/app/nethome-plus/id1008001920) lists a Check-function optimization dated 2025-01.

**Important:** these are documented features on other supported hardware, not yet observed on this account or Q18 subtype 0. No request path or API response for this Check function has been captured. The [SmartHome iCheck sample client](https://github.com/ashevchuk/midea-ac/blob/b7323d1d8cbdc18de4e2a667bcd2d454c94045da/ac-check.pl) instead authenticates to **MSmartLife / SmartHome app ID 1010** and different `mp-...` servers. It is not a proven drop-in path for the user's **NetHome Plus app ID 1017**, and its `--start` operation is not a passive read. Do not run that client with credentials from another app.

### Next evidence worth collecting

1. Without changing pairing or device settings, inspect **Jaśminowa → Function → Check → Detail** in the existing NetHome Plus app. If present, confirm the actual displayed measured values, timestamp and model, then evaluate whether they can be sampled externally without changing appliance operation. The Check function may actively trigger a diagnostic; do not assume it is a passive query.
2. If the feature exists, inspect its supported data flow via a documented client/app interface, not trial-and-error API calls under another account or region. Never put secrets, device ID, MAC, SSID or full serial into public logs.
3. If Check is absent, passive A5 decoding requires a legitimate authenticated LAN session and model-specific evidence; serial/TEST-port monitoring is a separate **hardware** project, not supported by the existing cloud integration. The [Airwell HDH service manual](https://lh.airwell-res.com/sites/default/files/product_uploads/20AW-SERVICE%20MANUAL%20HDH-EN-20200221-Rev01.pdf#page=20) documents local display service variables Fr/FT/T1/T2/T3/T4/Tb/TP/TH but does not document NetHome access to them.

No new HA sensors or compressor/energy measurements should be published without a corresponding real, validated reply. Keep existing working C0 cloud control and independently metered electricity consumption unchanged.
