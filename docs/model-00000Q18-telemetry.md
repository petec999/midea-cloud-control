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

## Follow-up: display diagnostics and telemetry without NetHome (2026-12-01)

### Why the app's “Check” might not be visible

[The Midea Smart AC Wi-Fi manual](https://manuals.plus/m/ea5b9664e5e8631e5b4ad019be70e536ac077abf4e6dc8c035bc18edd07d11b3) explicitly says that not all models show every optional function, and an unavailable feature will be omitted from the app's Function list. Historical NetHome Plus manuals depict “Check → Detail”, but this is **not evidence that the option exists for Jaśminowa on its current firmware/app**. No account-specific Check endpoint has been verified. In particular, the [SmartHome iCheck code](https://github.com/ashevchuk/midea-ac/blob/b7323d1d8cbdc18de4e2a667bcd2d454c94045da/ac-check.pl) uses app ID `1010` and another cloud/service; its start operation performs a diagnostic, not just reads existing telemetry. Do not copy its API calls into NetHome Plus app ID `1017` or change the device's app binding.

### Manufacturer-provided service display: no extra network credentials

[Official Airwell HDH service manual Rev01, 2020-02-21, section 1.17](https://lh.airwell-res.com/sites/default/files/product_uploads/20AW-SERVICE%20MANUAL%20HDH-EN-20200221-Rev01_0.pdf#page=20), a family including **AW-HDH012-N91**, documents local *Information Inquiry*:

- Within ten seconds: **LED 3 presses, then SWING 3 presses** using a suitable remote. A two-second beep announces entry; LED selects next code, SWING previous. The indoor display shows a code for 2 s and its value for 25 s. This mode is for viewing; a failed/slow sequence can still perform ordinary display/swing actions. This procedure was **not run on the selected appliance**.
- Visible codes include `Fr` actual and `FT` targeted compressor frequency (0–159 Hz), `T1` room, `T2` indoor coil, `T3` outdoor coil, `T4` outdoor ambient, `T9` compressor discharge (identified as TP elsewhere in the manual), `TH` suction, `IF` indoor fan, `OF` outdoor fan speed, `LA` expansion-valve opening, `CT` continuous compressor runtime and `ST` compressor stop cause. Raw display encodings and range clipping in the manual must be respected before interpreting recorded values.
- This confirms a **local diagnostic display path** in the documented HDH family, not a way to receive those measurements over the existing NetHome Plus integration or an automatically verified feature on every hardware revision.

The 2020 [Airwell HDH catalogue](https://www.airwell-pro.de/wp-content/uploads/sites/2/2020/04/20AW-Airwell-Airconditioning-Heating-Products-Catalogue-Europe-EN-2020-04-09_0.pdf#page=22) lists the optional **test tool part 7ACEL1710**, designed to view parameters and fault history, but does not document any Home Assistant or machine-readable interface. It should not be treated as an HA telemetry gateway.

### Comparing two actual HA-capable hardware implementations

1. [ESPHome's standard Midea AC component](https://esphome.io/components/climate/midea/) works with a compatible indoor UART dongle (not cloud token/key); its documented optional sensors are **outdoor temperature, power usage and humidity setpoint**, each model-dependent. It does **not** presently promise full Fr/T2/T3/TP service sensors out of the box. Standard serial interface: 9600 baud; hardware-side UART logic is 5 V and a 3.3 V MCU requires appropriate level translation. Connector/pinout compatibility with this Airwell has not been physically confirmed.
2. [citi94/midea-homekit-dongle](https://github.com/citi94/midea-homekit-dongle) is a custom ESP32-S3 UART bridge tested on another Midea/Senville unit. Its program implements **C1 group queries and a JSON `/api` endpoint**; on that unit it reports Fr/FT, compressor current/voltage, T2/T3/T4/TP, indoor/outdoor fan RPM, defrost and power. These are compelling source-backed measurements using the **indoor serial interface** rather than the blocked NetHome cloud relay, but its hardware/model compatibility is **unverified** for the selected Airwell. It may replace rather than augment the existing Wi-Fi module, so it must not be installed automatically.
3. [fmck3516/midea-telemetry-esphome](https://github.com/fmck3516/midea-telemetry-esphome) reads an **outdoor `TEST` connector** and explicitly publishes Fr/FT, T1/T2/T3/T4/TP, fan RPM and many other diagnostic measurements to Home Assistant. Proven outdoor models include specific MRCOOL, Cooper&Hunter, Senville, Pioneer and ACiQ units. The documented Airwell AW-YHDH012-H91 outdoor wiring diagram does not clearly establish the exact compatible 4-pin `TEST` socket from the currently available text evidence. No claim is made that this outdoor project works on the Airwell; inspecting an outdoor PCB, if ever necessary, belongs to a qualified technician due to mains voltage and stored capacitor energy.

### Practical decision for this specific setup

- **Current software-only path:** existing HA cloud C0 reads and external ZAMEL energy meter remain reliable evidence, but they do not carry measured compressor Hz or coil temperatures. The four newly tried C1/B1 candidates each ended with cloud error 3176, with successful surrounding C0 controls. Stop repeating the same cloud frame families without another evidenced protocol transport.
- **Zero additional hardware, one-off physical validation:** the Airwell information-inquiry display is the first source-backed way to validate what sensors this particular unit exposes. No automatic logging/HA entities follow from that alone.
- **Continuous rich HA telemetry:** most promising is a **verified** compatible indoor serial bridge; an outdoor TEST-port bridge is conditional on proving that exact connector. Preserve the existing working control configuration until electrical/physical compatibility is independently established.

**Status:** Research and documentation only. No new appliance commands, cloud endpoints, hardware modifications or HA sensor entities were deployed in this follow-up.

## Follow-up 2: exact Airwell HDH wiring, Midea UART, and Q18 LAN accounts (2026-12-01)

### Airwell HDH indoor wiring **actually shows an OEM Wi-Fi controller**

The Airwell [HDH service manual wiring diagram, drawing **16022000003662**, printed p. 9 (PDF p. 13)](https://lh.airwell-res.com/sites/default/files/product_uploads/20AW-SERVICE%20MANUAL%20HDH-EN-20200221-Rev01_0.pdf#page=13) explicitly covers **AW-HDH012-N91** alongside the 009/018/024 versions. It depicts `Wi-Fi Controller` and optional `Wire Controller` on the indoor display/control section. `CN8` is the room temperature sensor, `CN9` the pipe sensor, and `CN3 (CN30)` the display-board connection. The diagram does **not** label an accessible 4-pin outdoor `TEST` connector or prove a particular USB/UART socket pinout. This strongly supports starting protocol-compatibility investigation at the indoor controller *after model/connector inspection*, rather than assuming an outdoor TEST port exists.

**Important coexistence caveat:** the [Airwell RCW22 installer manual for HDH & XDM, Appendix §4, p. 11 (PDF p. 14)](https://lh.airwell-res.com/sites/default/files/product_uploads/19.AW_.RCW22.IOM_.EN_.15.07.01.pdf#page=14) specifically instructs the installer to **disconnect the Wi-Fi PCB wire at `CN206`** before installing the wired-controller adapter. Thus its pictured wired-controller retrofit is **not evidence that a wired bus can be added while preserving the original Wi-Fi module**. No shared-bus or hot-plug design should be inferred from this drawing. The service manual delegates disassembly/electrical work to qualified personnel.

The [Airwell 2019 catalogue for HDH](https://lh.airwell-res.com/sites/default/files/product_uploads/19AW-Catalogue-Airwell%20Air%20Conditionning-export%20EN%2020191202.pdf#page=16) lists built-in Wi-Fi, RC08C remote, optional RCW22 wired control and `7ACEL1710` service monitoring tool. The latter is a display/adjustment accessory, **not an identified digital read-only gateway to Home Assistant**.

A [2023 Airwell AirHome manual](https://manuals.plus/m/47d54a71d7af692e4b13afa8ac067115bc26d5d503d650f9502dbb3a8a7d808a) lists the HDH family in its commissioning flow and declares a Smart Kit model **EU-OSK105**, a known Midea-style wireless dongle family. This establishes that Airwell has offered that module family, **not that the currently installed Wi-Fi module of Jaśminowa is EU-OSK105**. Do not select or wire substitute hardware from the label alone.

### Compatibility evidence from other projects (different scope)

- [mheers/midea-mcp-control](https://github.com/mheers/midea-mcp-control) reports successful **V3 LAN bootstrap/control against `00000Q18` and `00000Q1F`**. Its [cloud implementation](https://github.com/mheers/midea-mcp-control/blob/main/internal/cloud/cloud.go) explicitly supports **SmartHome/MSmartHome app ID 1010**, not NetHome Plus; its [energy client](https://github.com/mheers/midea-mcp-control/blob/main/internal/controller/energy.go) exposes an energy group when the local device supports it. It is not a new working way to get a token for the selected Jaśminowa NetHome Plus account, and the Q18 hardware subtype is not documented as identical to ours. No SmartHome login, device pairing or cross-cloud token request was attempted.
- [citi94/midea-homekit-dongle](https://github.com/citi94/midea-homekit-dongle) is a rich serial **replacement controller** tested on another Midea/Senville unit: it polls C1 engineering groups and provides JSON/logging with Fr/FT, T2/T3/T4/TP, fan RPM, defrost and power. It is not a LAN-over-TCP firmware flash of the existing NetHome module. The 5 V TTL/3.3 V level issue and any actual connector identity require hands-on compatibility verification. The source also contains control automations, so no arbitrary firmware should be installed for read-only observation.
- [fmck3516/midea-telemetry-esphome](https://github.com/fmck3516/midea-telemetry-esphome) provides extensive Fr/FT/T2/T3/T4/TP telemetry from a **separate outdoor four-pin TEST bus**, tested on different MRCOOL, Cooper&Hunter, Senville, Pioneer, ACiQ outdoor models. Its [UART comparison](https://github.com/fmck3516/midea-telemetry-esphome/blob/main/UART-comparison.md) distinguishes those readings from the more limited indoor Wi-Fi UART. The exact Airwell AW-YHDH012-H91 board has no source-confirmed matching TEST connector, so do not mark this as compatible or connect it.
- Additional [ESPHome OSK103/OSK105 replacement board](https://github.com/saper-2/esp8266-osk103) and [ESP32 Midea OEM firmware](https://github.com/pirsasha/esp32-midea-ac) corroborate that many Midea-style indoor Wi-Fi sticks interface with a serial controller. Both are third-party hardware designs with compatibility limits; neither is a proven read-only add-on to Jaśminowa's existing module.

### Why cloud service-group probes are no longer informative

The known `00000Q18/0` over NetHome Plus still answers C0 state and A0 info, while the independent C1 groups 0/1/3/4, B1 individual properties and B5 capability formats have returned `3176` with C0 controls successful. Repeating them under the same relay provides no new evidence; the real limitation is the *transport*, not a lack of offline decoders. Existing SmartHome Q18 local reports demonstrate model-family capability but do not grant any access to this specific device. No real compressor Hz, coil temperature, RPM, measured power or COP was added in this phase.

**Current practical order:** retain working cloud/HA control and the independent ZAMEL power sensor; use the documented Airwell service display for non-network corroboration when appropriate; only evaluate indoor UART hardware after identifying the specific fitted Wi-Fi module/connector and assessing whether its replacement would interrupt existing control. Do not assume coexistence with RCW22, do not open energized outdoor-unit controls, and do not auto-publish unvalidated estimates as measured compressor Hz or COP.

**Operations during this follow-up:** public research and documentation only. No HA commands, manufacturer-account changes, token requests, pairing, service-mode button commands, cloud scans or firmware modifications were performed.


## Experimental offline decoder and ordinary-C0 research capture (2026-12-01)

Branch `research/q18-test-port-offline` intentionally leaves the production integration on main unchanged.

- The upstream [TEST response byte map](https://github.com/fmck3516/midea-telemetry-esphome/blob/main/FRAME-BYTES.md) documents FT and Fr at type 02 bytes 2 and 3, operating mode 7 = defrost at byte 8, type 00 thermistor values and little-endian outdoor fan RPM. These mappings are not yet confirmed on Airwell 00000Q18/0. A valid checksum is necessary, not proof of hardware compatibility. A qualified technician must establish the exact fitted TEST connector and electrical safety before any physical connection.
- `tools/q18_test_port.py` is a standard-library-only offline response decoder. It has no network or device I/O; it cannot send TEST requests. It keeps fault sentinels as null and valid zero Hz as zero, preserves unknown fields raw, does not merge separate response times, and does not report synthetic watts. Run `python tools/q18_test_port.py --self-test` for its nine tests. The example response from the upstream README and synthetic frames are test fixtures, not Jaśminowa data.
- The [Hyundai/Midea UART discussion](https://github.com/reneklootwijk/midea-uart/issues/5) describes C0 payload index 16 value 0x19 as heating/cold-wind protection, not an exclusive defrost state. The [counterexample capture](https://github.com/dudanov/MideaUART/issues/18) shows index 16 = 0 during actual defrost. The normal integration already exposes this byte as error_code. Neither zero nor 25 proves the presence or absence of defrost on Q18.
- The new disabled-by-default diagnostic sensor **C0 diagnostic bytes** uses only the validated `StateResponse.payload` already returned by normal polls; the [msmart-ng implementation](https://github.com/mill1000/midea-msmart/blob/main/msmart/device/AC/command.py) supplies that payload after frame/checksum validation. No new query, login, protocol scan or write command is added. The entity records the raw status payload and its length, plus byte 16, explicitly marked `defrost_verified: false`. Use only for a bounded research window; message sequence bytes may cause state changes even during stable operation. Keep captured appliance data private. Missing/wrong-family payloads are unavailable, not zero. No compressor or defrost sensors are created from it.
- Tests: nine offline TEST decoder cases, four C0 helper tests including the published counterexample, and a mocked sensor setup/availability smoke test passed locally. The actual HA dependency stack was not available locally, so the complete HA test suite and live installation have not been tested.

Read-only HA check: the published cloud-new probe report finished 09:53:15 UTC (10:53:15 CET) on 2026-12-01. Initial C0 succeeded with 19-byte payload; group 1 returned 3176, final C0 3106. Status inconclusive. The already existing error-code sensor currently reports zero, but HA's long-term statistics are unavailable for it. No device requests were made in this follow-up, and nothing was deployed to HA. No new physical measurements have been obtained from Q18/0.


## C0 comparative capture and guarded patch installation (2026-12-01)

Analyzed the complete C0 RX windows in the public MideaUART issue #18
([defrost](https://github.com/dudanov/MideaUART/issues/18#issuecomment-2477692767),
[heating after defrost](https://github.com/dudanov/MideaUART/issues/18#issuecomment-2477700986)).
All 27 defrost and 23 heating C0 frames passed their outer length and checksum
checks. Each has a 23-byte response payload after removing the 10-byte frame
header and the two checksum bytes. Only payload index 11 (known indoor
temperature: 98 versus 96) and index 22 (varying possible message/sequence
byte) differed between windows. Index 16 remained zero. No exclusive
defrost marker is established. This capture is not Q18/0 and its payload
length differs from the observed 19-byte Q18 C0. Do not copy byte
interpretations across layouts.

The additional offline tool `tools/c0_capture_compare.py` compares labeled
windows of equal payload length and reports unknown differences without
assigning them meanings. The coordinator now has explicitly opt-in trace
logging using the dedicated logger
`custom_components.midea_cloud_control.c0_trace`. It logs only the already
validated C0 payload on successful normal polls, no credentials, cloud
envelope or appliance ID. It does not emit a trace when DEBUG is merely
inherited from another logger. Capture only one appliance at a time:
the trace has no appliance identity. No physical values are inferred.

The installer is pinned to research revision `b511c5c35de561ba8fe88cee8eb024c7e1976a0d`.
Its own immutable commit is `058b9a6b2eb2e96e27e72a199cacd2a50dfb4e71`.
Default is preflight only. To apply, use `--apply`. It verifies existing
and downloaded file blob hashes, checks Python syntax, saves the changed
files under a private backup directory, and attempts rollback if a write
fails. It makes no device requests and does not restart Home Assistant.
A Core restart is required to load modified Python code; after a restart,
enable only the dedicated logger with `logger.set_level`, collect a bounded
window and return that logger to INFO. Keep raw captures private. Never
infer compressor Hz or defrost without independent validation.

Twelve additional offline tests passed locally: five comparison tests,
three logging tests and four installer tests. Local Git blob hashes for
the tested analyzer, its tests, the logging helper and the installer
match the published branch. Full HA runtime and real Q18 capture remain
untested. The active HA installation is registered with the upstream HACS
repository, not this research fork. No remote terminal action is available
through the current connector, so no HA files were modified and no restart,
logging change, appliance command or new cloud request was made.
