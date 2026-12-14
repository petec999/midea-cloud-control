# 00000Q18 / subtype 0 — Airwell/Midea telemetry leads (2026-12-01)

## Heating trial correlated with the dedicated ZAMEL LEW-01 (2026-12-01, 19:10–19:22 CET)

After the owner explicitly authorized switching Jaśminowa on, Home Assistant enabled HEAT with fan Auto and subsequently set the target from 23°C to 28°C. These are owner-authorized device-setting operations, unlike the passive earlier tests. The unit remained on HEAT/28°C during this observation.

**Independent electrical ground truth:** Home Assistant's `sensor.zamel_lew_01_electricity_meter_power_active_phase_1` is the instantaneous dedicated AC-circuit meter; `sensor.klimatyzacja_energia_suma` matches its total active energy register to the displayed precision. Five-minute power statistics show:

| Local 5-minute bin | Mean W | Min W | Max W | Meter energy change |
| --- | ---: | ---: | ---: | ---: |
| 19:00 | 5.65 | 5.45 | 6.00 | 0.00047 kWh |
| 19:05 | 5.70 | 5.42 | 6.32 | 0.00047 kWh |
| 19:10 | 405.83 | 5.06 | 639.89 | 0.03390 kWh |
| 19:15 | 969.52 | 639.89 | 1274.04 | 0.08059 kWh |

At approximately 19:22, the dedicated meter still showed about 1006 W. The large change from approximately 5.7 W standby to over 1 kW constitutes strong evidence that the refrigeration system/compressor actually started. The meter measures total appliance input, however, not compressor shaft power or commanded Hz, and a sampled watt value cannot establish a calibrated watts-to-Hz mapping.

**C0 byte stability despite compressor power:** the 19-byte C0 reads between 19:10 and 19:22 changed only indexes 1 (power_on), 2 (setpoint), 11 (indoor-temperature report) and 12 (outdoor-temperature report). Once power and setpoint settled, no further non-temperature byte changed despite the ZAMEL power ramping from standby to more than 1 kW. No independently identifiable compressor-frequency, defrost or coil-temperature field has been revealed in the basic state. This is strong evidence for the observed **read path and operating episode**, not proof of global firmware impossibility.

**Temperature semantics caveat:** the device-reported indoor temperature first fell to 23.5°C at 19:13:46 and then reached 30°C at 19:21:31, rising 6.5°C in 7 min 45 sec. This is unusually rapid for whole-room air temperature and may reflect a thermistor affected by local return airflow, mixing or reporting dynamics. Do not relabel this value as supply-air or coil temperature without hardware verification. The Home Assistant entity `sensor.klimatyzacja_temperatura_pomieszczenia` tracked `sensor.sypialnia_jasminowa_temperatura_wewnetrzna` with identical values and update timestamps; it is **not independent room-temperature corroboration** (its template/source should be inspected separately before asserting exact derivation).

**What remains unproven:** no valid C1 service telemetry for Fr/FT, T2/T3, fan RPM or defrost; the earlier cloud 3176 failures persist. The selected NetHome Plus V3 device has no retrieved matching LAN token/key. The Airwell HDH family service display documents service variables but is not a verified machine-readable interface for this particular installed board. Model `00000Q18`, subtype 0 are LAN discovery metadata, not a fully confirmed commercial model.

**Best next work without changing appliance settings:** retain passive C0 and dedicated ZAMEL power evidence, label inferred compressor activity from a *meter threshold* as an **estimate** (with hysteresis and startup delay), not measured Hz, and pursue a model/connector-verified diagnostic path if physical telemetry is truly required. Do not issue speculative C1/B1/B5 cloud commands again, publish raw private payloads, or change account pairing.

## Passive C0 byte-diff: two observed temperature states (2026-12-01)

A read-only comparison of **two actual Jaśminowa C0 payloads**, taken at different times with the appliance reported off, gives a narrow reproducible result. No new cloud request or device operation is needed for this comparison.

| Observation | Earlier | Later |
| --- | --- | --- |
| HA reported indoor | 30.0°C | 24.5°C |
| HA reported outdoor | 1.0°C | −1.0°C |
| C0 byte 11 (zero-based) | 0x6E = 110 | 0x63 = 99 |
| C0 byte 12 (zero-based) | 0x34 = 52 | 0x30 = 48 |
| Other bytes | identical across both 19-byte payloads | identical |

The upstream **msmart-ng StateResponse** parser identifies indexes 11 and 12 as indoor and outdoor temperature. Base Celsius is **(raw byte − 50) / 2**, with extra precision carried by nibbles of byte 15. In both captures byte 15 is zero: (110−50)/2=30; (99−50)/2=24.5; (52−50)/2=1; (48−50)/2=−1. This is independently confirmed by the [pinned msmart-ng parser](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/device/AC/command.py).

The available HA Core log window 18:45:25–18:50:25 CET additionally contains 11 successive identical C0 payloads roughly 30 seconds apart. No varying service measurement can be inferred from these constant frames during this **off** period. This does not show what changes when the compressor actually runs and does not prove that the appliance lacks additional sensors.

**Consequence:** the room/outdoor temperature offsets are validated on this device. We still have **zero validated** compressor Hz, coil temperature, fan RPM, defrost or internal power readings for this cloud connection. C1/B1/B5 error 3176 observations are unchanged. Further useful evidence needs an actually different transport or valid reply, ideally model-verified authenticated serial/LAN capture or local Airwell service display. Do not retry the same C1 commands based only on this diff.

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

## Photo-confirmed hardware identification (2026-12-02)

Owner's photographs establish the exact indoor nameplate model AW-HDH012-N91 and product reference 7SP023142 (rated thermal output 3517 W cooling, 3810 W heating; R32). The QR code was decoded locally and contains a jump.appsmb.com/kt_APP/index.html application redirect, a Q18 identifier and the printed MAC. The MAC prefix 84:7C:9B is registered to GD Midea Air-Conditioning Equipment Co., Ltd. ([OUI registration](https://maclookup.app/macaddress/847c9b)). The complete QR, serial number, unique MAC suffix and images are intentionally excluded from this public repository. The QR does not expose a separate LAN token/key pair or identify the installed radio chipset.

The [exact product parts list](https://www.piecesxpress.com/nomenclature-13038-0-pieces-detachees-unite-murale-airwell-aw-hdh012-n91-dci-7sp023142.htm) identifies main PCB 17122000018215 (assembly 1PR031358), display assembly 17222000002878, display board 1PR031339 and remote 7ACEL1740 RC08C. The identical main PCB spare reference is also listed by [Altech](https://www.cdl-elec.fr/p/pieces-detachees/carte-de-commande-principale-altech-17122000018215-A7174858), and the display assembly is explicitly sold as a [Midea OEM part](https://www.partstown.com/midea/mida17222000002878). These are stronger hardware-family identifiers than searching Airwell alone, but parts catalogues do not confirm the installed PCB revision, Wi-Fi module type, radio SoC, or firmware compatibility. The exact Airwell parts list does not separately identify the radio module. Do not equate another OEM's USB adapter/display assembly with the radio itself or flash firmware based solely on MAC/model identifiers. Next useful evidence is an actual externally accessible Wi-Fi module label, if visible under the normal filter access panel with the appliance safely isolated from mains; do not remove electrical covers or disturb wiring. No new device requests or configuration changes performed.

### Exact Altech and Aurora cross-reference

The [Altech spare-part applicability list](https://easysav.com/climInterieurs/altech/pieces-detachees/main-control-board-subassembly-17122000018215-7174858) explicitly identifies MSABBU-12HRFNX-QRD0GW (6839687) as using main board 17122000018215. This is the same catalogued board reference as Airwell AW-HDH012-N91. The Midea [Aurora operating manual](https://www.klimakoncept.hr/upload/2-pdf-klimakoncept/1-klima-uredaji/6.5-midea/upute-za-upotrebu-midea-aurora-klimakoncept.pdf#page=27) and Aurora service manual distributed by Klima-Therm in its Kaisai Pro+ documentation identify the same MSABBU model paired with MOBA30-12HFN8-QRD0GW. These identify useful OEM search aliases, not guaranteed identical installed firmware or Wi-Fi radio.

The same Altech model has a [Wi-Fi-labelled spare part](https://easysav.com/climInterieurs/altech/pieces-detachees/wifi-17222000a01295-7174827), 17222000A01295. However, the [Ecox parts description](https://ecoxline.com/en/ecox-split-air-conditioner-parts/wifi-usb-port-for-indoor-unit-ce-kfr70gn1y-12f8jdgnwxxsxk121-rohs-2033330a0960-17222000a01295-fits-ecox/1979.html) identifies this as the indoor Wi-Fi USB female port assembly, not the radio module. Do not treat it as the installed radio's model or a verified alternate protocol. The shared Airwell display assembly 17222000002878 also appears in ComfortStar and Carrier parts lists, but those examples use different main PCB references and therefore are weaker cross-references.

Owner prefers no flashing/reprogramming or additional hardware. Searches should prioritize verified stock-radio local control and model-specific authorization reports for Aurora/MSABBU and the documented OEM variants. No verified token-free LAN V3 implementation for this exact installed Airwell was found. No device or HA changes made.

### AirHome as a model-specific alternative (2026-12-02)

Airwell's own [AirHome 2.6.1 manual](https://lh.airwell-res.com/sites/default/files/product_uploads/Manuel-Airhome-V2.6.1-Avril2026-FR.pdf) explicitly lists HDH in section 2.2 (pages 17–22), with separate Bluetooth and Wi-Fi onboarding flows and a Wi-Fi fallback for non-BLE units. This is stronger evidence of intended model-family support than generic SmartHome compatibility. It does not prove that the particular installed radio supports BLE, that AirHome can share the existing account binding, or that AirHome can read the unit without cloud access. The [AirHome 2.5.1 changelog](https://apkpure.net/airhome-%E2%80%93-smart-home/com.airwell.airhome/download/2.5.1) identifies a pairing fix for Android 14/15; the [2.6.1 App Store release notes](https://apps.apple.com/us/app/airhome-maison-connect%C3%A9e/id1568507383) list HDH-family Bluetooth pairing among the changes. No app installation or pairing change was made.

The [Homey community thread](https://community.homey.app/t/app-pro-midea-midea-hvac-solutions-smart-climate-controls/121036/1) reports an Airwell owner using NetHome Plus and unable to discover the units with another Midea integration (2024-12-13). Other Kaisai users reported success after SmartHome migration in November 2024. These predate the current token outage and do not establish token-free authorization. The current [Midea AC LAN documentation](https://github.com/wuwentao/midea_ac_lan/) still warns that NetHome Plus token acquisition is unavailable and that stock radios can restart when WAN access is blocked. Do not block WAN or change cloud ownership merely to test another integration.

No exact-model search result establishes a token-free LAN V3 client for the stock AW-HDH012-N91 / Altech MSABBU-12HRFNX-QRD0GW / Aurora hardware family. The [AirHome Android package](https://apkpure.net/airhome-%E2%80%93-smart-home/com.airwell.airhome/download) is a genuinely new candidate for offline protocol-family inventory. Workflow .github/workflows/airwell-airhome-protocol.yml at bcbbb0fc inventories verified public package metadata and SDK references (run 46856739313); it does not execute the APK or access any account, extract credentials, flash, or reconfigure the appliance. The relevant French PDF text was indexed; direct PDF rendering was unavailable in the web tool.

### AirHome protocol inventory result (2026-12-02)

[Audit 46856739313](https://github.com/petec999/midea-cloud-control/actions/runs/46856739313) completed successfully. The verified AirHome package (target SDK 35) yielded 15,896 Java source files. It contains distinct Gree SDK and Midea MSmart components, including Bluetooth GATT, UDP socket/broadcast and Wi-Fi network selection implementations. This establishes that AirHome is multi-vendor, not that both protocol families apply to the selected HDH/Q18. The Q18 uses the Midea wire family as established by its actual discovery and existing NetHome operation. The inventory found no exact Q18 identifiers or complete literal NetHome token/relay endpoints; absence of those literal strings is not proof of a different backend, since paths may be composed dynamically. Generic engineering string references do not establish available measurements.

Next step: trace high-level model/provider selection and documented local transport entry points; distinguish ordinary discovery, commissioning and authenticated local reads. Do not attempt to extract embedded secrets, bypass authorization, change account binding, or send unverified commands. No new telemetry or HA configuration changes.

### Successful AirHome pairing and read-routing result (2026-12-02)

The owner reported successful pairing in AirHome without replacing or flashing the stock HDH/Q18 radio. The existing HA cloud integration returned a successful C0 state read afterwards (indoor 21.5 C, outdoor -2 C, target 26 C, error code 0). HA's cached climate state differed from the diagnostic power flag at that observation, so do not equate this with a verified simultaneous app-control test. The next q18_thermal read failed with the integration's generic "Diagnostic cloud read failed" message. Earlier HA logs around commissioning also show intermittent 3123/offline errors. They must not be assigned to that latest thermal read without a corresponding timestamp. No new engineering measurements.

[AirHome read routing audit 46860323884](https://github.com/petec999/midea-cloud-control/actions/runs/46860323884) completed; Midea SDK BLE configuration classes B and J contain getToken references, and the archive contains relative appliance/transparent/send route strings. Neither establishes that the pairing token is the 64-byte V3 authentication token or that this app uses that cloud relay for HDH runtime telemetry. The AirHome [public product description](https://www.airwell.com/en/airhome-application/) advertises energy monitoring, but the availability, origin and accuracy of consumption data for this unit are not yet established. Next offline task: distinguish the purpose of the BLE token, find the actual app-to-SDK/provider bridge and look for the specific consumption data model. No further pairing, credential acquisition, device commands or HA changes are warranted without new evidence.

### AirHome runtime model result (46861657718)

[Completed runtime model audit](https://github.com/petec999/midea-cloud-control/actions/runs/46861657718) confirms a React Native bundle. The fixed engineering-field scan found two occurrences of defrost in the bundle and no other matches from its selected compressor/coil/consumption identifier list. This does not exclude other naming conventions or numeric datapoints. AirHome supports multiple appliance families, so neither occurrence is evidence of HDH/Q18 defrost telemetry. The MSmart SDK declares String getToken() in MSDeviceBleConfigParams; the 16 call sites are in BLE configuration classes, including BLE_SENDTOKEN and binding contexts. These findings support a commissioning role, not verified LAN V3 token/key retrieval. Do not equate the two credential types.

Next targeted static check: classify the two defrost references by neighboring public appliance-family and data-field identifiers, and identify the runtime bridge's ordinary read/data model. No credentials, full bundle text, pairing changes or live device commands. All client regression tests passed (46861657714). No new physical measurements.

### AirHome Hermes bundle classification (46862987777)

[Completed classification](https://github.com/petec999/midea-cloud-control/actions/runs/46862987777) confirmed a 6,774,428-byte Hermes bytecode bundle, two raw defrost references, and general datapoints/properties/subscription/native-module identifiers. No allowlisted appliance-family markers occurred within the tested 1024-byte neighborhoods of either defrost occurrence. This is not a semantic attribution: compiled string-table proximity is not function-level data flow, and generic subscription identifiers may belong to unrelated framework code. No new Q18 measurements or authorization path established.

The [P1sec Hermes parser](https://github.com/P1sec/hermes-dec/tree/2e796663e1fedb93dca51060797ebf3327b3fedb) is now pinned in workflow airhome-hermes-xrefs.yml (commit b367ba9c) to associate selected telemetry labels with actual bytecode function operands and structural function references, not raw string proximity. The audit checks the bytecode version and reports unsupported/failed decoding rather than guessing; it emits only fixed categories and numeric metadata. No application source or credentials are published. No new device requests or HA modifications.

### AirHome Hermes function-reference result (46863378738)

[Completed Hermes analysis](https://github.com/petec999/midea-cloud-control/actions/runs/46863378738) identifies bytecode version 96, 26,215 decoded function headers and no reported opcode decode exceptions. Twenty functions reference the allowlisted Midea category; two reference datapoints (25996: GetById/LoadConstString; 26080: PutNewOwnById). Neither has a direct or one-hop structural reference to a recognized model family. Two defrost strings are present, but none is referenced through the scanned direct string operands. The same limitation applies to the compressor and HDH categories: raw string existence is not evidence of runtime use. Serialized literal/object buffers and indirect calls were outside this scan. Do not label defrost as a working Q18 datapoint on this basis.

Owner reports the HDH module likely has no Bluetooth. This is not hardware-confirmed; exclude BLE provisioning from the immediate research scope and retain the working stock Wi-Fi configuration. No new LAN credentials, device measurements or HA changes. A further static check, if warranted, should resolve serialized literal/object references rather than repeat broad keyword scans. Prior regression runs 46863378899 and 46863422678 passed.

### AirHome serialized engineering model and native bridge (46864176547)

[Audit 46864176547](https://github.com/petec999/midea-cloud-control/actions/runs/46864176547) decoded all 5,015 encountered static object operands and 9,456 array operands, with no reported decode errors. Six functions contained the selected engineering categories. Five adjacent functions (11847–11851) define compressor-related object keys paired exclusively with string values; each also contains localization indicators. They appear to be localized labels, not numeric compressor measurements. No exact normalized compressor-frequency, compressor-electrical or coil-temperature aliases were identified. Two other engineering phrase keys in function 9946 map to integers, but the object also contains localization and generic family categories; their meaning and HDH relevance remain unverified. No numeric Fr measurement is established.

The native-module scan found com/pairingairwell/PairingAirwellModule.java and PairingAirwellPackage.java, with no matching ordinary read/event method names. This is a limited name-based scan, not proof that the module has no other relevant functionality. The remaining AirHome-specific hypothesis is that runtime state is obtained from a separate server/provider data model rather than hard-coded engineering names. The next offline check should focus on the two known datapoints functions, their surrounding module's ordinary data-read interfaces and provider association, distinguishing telemetry from generic UI/framework or third-party appliance code. Avoid another broad string scan. No application source or secrets are published. No new device requests or HA modifications.

### AirHome datapoint provenance result (46864740467)

[Targeted provenance audit](https://github.com/petec999/midea-cloud-control/actions/runs/46864740467) decoded 26,215 Hermes function headers with no reported errors. Function 9946 contains an object of 6,596 keys whose values are all Unicode private-use integer codepoints, including both previously matched defrost-related icon identifiers. These are glyph mappings, not equipment measurements. The five compressor-related objects in functions 11847–11851 have the same 41-pair structure, text values and localization references. They are consistent with translated interface labels, not a compressor-frequency data definition. The two datapoints functions (25996 and 26080) and their immediate structural scopes contain chart and generic property categories, but no detected Midea/HDH/engineering data association. This is stronger evidence against the previous datapoint hypothesis, though it does not establish the entire server-side data schema.

Do not continue interpreting these static labels/icons as available Airwell telemetry. The remaining app-specific research question is whether ordinary server-provided device state includes dynamically defined properties not represented by these strings. A supported owner-authorized read interface would be required to validate that hypothesis. No newly measured compressor value, V3 token, or appliance/HA change.

### AirHome runtime-state model: negative result (46865208638)

[Completed runtime-state audit](https://github.com/petec999/midea-cloud-control/actions/runs/46865208638) examined 26,215 Hermes function headers and all 5,015 encountered static object operands; no decode errors were reported. The bounded function-scope comparison found zero candidates associating the selected equipment-provider, ordinary state-read and runtime-property categories. It does not prove that no server-side telemetry or indirect network path exists. Together with the confirmed icon/localization/chart provenance, there is no verified HDH engineering-data interface in the analyzed static code.

Stop repeating equivalent AirHome string/bytecode scans. Preserve the existing working HA integration, AirHome pairing and stock radio. Remaining evidence needed for a materially new software-only experiment: a supported owner-authorized AirHome read interface with actual engineering fields, a confirmed change in V3 authorization availability, or an exact-model report demonstrating a working stock-radio path. A service-display Fr/FT observation can independently confirm the physical measurements but is not a continuous network read. Do not equate ZAMEL wattage with measured Hz or claim estimated defrost as observed data. No new device requests, pairing, credentials, HA changes or engineering measurements in this audit. All regression tests passed (46865207832).

### Chinese Meiju V2 path comparison and current live read (2026-12-02)

The pinned [Cyborg2017/midea_smart_home cloud implementation](https://github.com/Cyborg2017/midea_smart_home/blob/b1ef1e2f2461ce7c95768fd8b1528b027963a681/custom_components/midea_smart_home/midea_lib/cloud.py) uses a Meiju-specific V2 token endpoint with an account-associated homegroup, a separate domestic Lua cloud status API and a Thing Model API. Its LAN controller still requires a valid device token/key for V3. The [international SmartHome field report #994](https://github.com/midea-lan/midea-local/issues/994), dated 2026-10-30, independently reports 40404/no route for V2 on the international gateway (different appliance). This is not a demonstrated replacement endpoint for NetHome or AirHome. No Meiju account/device binding is established for Jaśminowa, so the domestic authenticated method was not executed against it. Do not send existing account credentials to an unrelated service or rebind the device solely to test it.

On the existing HA integration session, a fresh C0 read returned power off, indoor 30.0 C, outdoor -0.5 C, target 26.0 C, error code 0. Both allowlisted q18_thermal and group1 diagnostic reads failed with the generic Diagnostic cloud read failed error. Importantly q18_thermal is B1 property 0x0090, not C1; group1 sends the actual C1-group-1 query and requires a decoded Group1Response. Earlier documentation describing q18_thermal as C1 was imprecise. The latest failures do not expose exact cloud error codes, so do not assign a historical code to them. No new Hz measurement. The exact upstream Q18 Lua has group 4/5 builders but lacks group 1; the Chinese integration's generic sensor mappings alone do not add group-1 support. These results establish that the current cloud path still fails on extended reads, not that every authorized LAN V3 or domestic cloud path is impossible. No device writes, new login, re-pairing, firmware or HA changes made.

### AirMaster / passive network observation boundary (2026-12-02)

Airwell's [September 2025 investor presentation, slide 23](https://groupe-airwell.com/wp-content/uploads/AIRWELL_INVESTOR_PRESENTATION_HY25_US.pdf#page=23) explicitly shows AirConnect 4.0 as the gateway connecting AirHome and AirMaster service/maintenance, and AirNest as the professional commissioning companion. The [AirConnect 4.0 installation manual](https://manuals.plus/m/2839cd5492973ff62245a74c96ad95c9290a3db695480a1f33220bb39322d4a6) identifies the gateway's wired Modbus connection to equipment and Wi-Fi/Ethernet uplink. No evidence found that the existing HDH Midea Wi-Fi radio alone supports this AirMaster diagnostic path. Do not equate the separate gateway with the installed module or recommend purchasing it without exact model compatibility.

The owner declined installing a phone packet-capture application. Read-only inspection of available Home Assistant integrations found two ASUS routers exposed through UPnP with only WAN status, external IP and aggregate upload/download-rate entities; no packet capture, flow-log, DNS-log or traffic-capture action was exposed. No direct access to the phone or router traffic is available through the current connectors. Consequently no live packet capture was performed. No network reconfiguration, TLS interception, credential collection, device commands or HA changes. A passive capture remains useful only if an authorized network observation point becomes available; it would distinguish destinations and transports, not itself reveal encrypted service measurements.

### V3 discovery trailer / factory UDP identifier hypothesis (2026-12-02)

A genuinely different detail was found in the Chinese integration: [Cyborg2017/midea_smart_home 6b224fcd](https://github.com/Cyborg2017/midea_smart_home/commit/6b224fcd6aecadb6d5228400f25f16702b100450), dated 2026-08-20, describes the final 16 bytes of V3 UDP discovery as a factory-written UDP ID for newer Wi-Fi modules, potentially different from the two SHA-256-derived IDs. The upstream implementation forwards it into the authorized domestic Meiju V2 token flow. Our existing parser intentionally ignored this opaque trailer; the inner signed-envelope validation does not authenticate the outer trailer. The interpretation is an upstream implementation claim, not proven on Airwell Q18/0.

The same author's [2026-09-12 commit dacf01c9](https://github.com/Cyborg2017/midea_smart_home/commit/dacf01c9bdf58b3afd1d9bfefdb885d76b64685e) explicitly reports that NetHome Plus V1 token issuance still returns 9999 and its V2 endpoint has no usable route. Do not retry the rejected endpoint simply because a different discovery identifier is available. The [HA issue 180429](https://github.com/home-assistant/core/issues/180429) also still reports the NetHome issue. No new token or authenticated LAN read established.

Diagnostic-only changes ae77942c and f323715d classify a selected valid V3 discovery trailer against the two derived IDs, zero or different; only a coarse category is reported, not the trailer, device ID, MAC, credentials or packet contents. Conflicting observed categories become mixed_observations. Authentication and the existing discovery read allowlist are unchanged. Synthetic regression cases cover both byte orders, zero, a different trailer, mixed observations and V2 absence. These changes are in the repository only; no updated worker was deployed in HA. The installed actions run pinned local files, and the available connector has no installer or terminal action. Consequently there is no live classification result for Jaśminowa yet. Preserve the existing pairing, and do not infer token validity from this classification.

### Independent V3 hardware validation and German IP-Symcon comparison (2026-12-02)

The previously listed [Go implementation's hardware validation notes](https://github.com/mheers/midea-mcp-control/blob/5e93d9a2abeb6f4d01361e9cc2d6890fab1d1aba/docs/research/midea-mcp-control-research.md#subsequent-local-validation) specify two Q18 units and one Q1F successfully authenticated with personal SmartHome account credentials. Different legitimately issued pairs remained valid on those particular devices. Subtypes are not given. Its discovery implementation removes the final 16 bytes of the outer V3 response, so it is not independent confirmation of the Chinese factory-UDP-ID interpretation. The Go repository exposes energy but does not demonstrate measured Fr for Q18/0. Do not retry its bootstrap against the existing NetHome account.

Newly reviewed [German IP-Symcon Midea module](https://github.com/Schnittcher/Midea/tree/508ac970e1593bbda597ac1bcdf1f803e97cd8a3) documents EU/global NetHome and SmartHome support, but its source uses the existing V1 token endpoint. The EU-to-global fallback does not establish a solution for the already tested NetHome token outage. The [electricity command and response implementation](https://github.com/Schnittcher/Midea/blob/508ac970e1593bbda597ac1bcdf1f803e97cd8a3/MideaAir/libs/MideaCommands.php#L229-L242) differs from the known Q18 C1 group-4 request: it uses a 15-byte frame with report-type header 0x04 and a different body. The corresponding decoder has fixed offsets for C1/A0/B5, with no B5 property-ID or frame-specific length validation. Its B5 16-bit /100 W formula is bounded at 655.35 W, which cannot represent the full input power observed by this installation's independent meter. It is not a verified alternative power measurement on this model. The [community discussion](https://community.symcon.de/t/modul-midea/143878) includes a PortaSplit owner with successful local control but unsuccessful attempt to obtain the power value; the later changelog alone does not establish that the revised power parser solved it on Q18. The German module's defrost bit is in its dehumidifier decoder, not a new AC C0 defrost decoder. The [msmart-ng defrost PR](https://github.com/mill1000/midea-msmart/pull/250) instead relies on C1 group 5, previously tested here.

No new authorization path, validated alternative AC read command, or actual compressor value was found. No new device requests or HA modifications. Do not send the unverified report-type frame or infer power from arbitrary B5 offsets. Prioritize a verified supported interface or model-specific field capture rather than adopting another generic parser.

### Unsolicited state reports over Wi-Fi: evidence and remaining limits (2026-12-02)

[Midea's official module specification, sections 5.3–5.4](https://iot.midea.com/docs/device-access-file/02_module/02_module-description/module-instructions.html) distinguishes network-initiated read/control requests from appliance-initiated 0x04/0x05 reports. It documents forwarding reports to connected LAN TCP clients and a one-second appliance-side reply deadline for queries in that module family. This is general architecture, not proof of the deadline or internal telemetry supported by the installed HDH module. In particular, it does not identify which layer caused the measured cloud error 3176.

[Q18 subtype 8 field log #976](https://github.com/wuwentao/midea_ac_lan/issues/976), August 6, 2026, contains actual B5 notifications of both 0x04 and 0x05 message types, alongside solicited C0 and C1-group-4 replies. It confirms unsolicited reports can be received over the local TCP transport on a related Q18 variant, but does not demonstrate unsolicited compressor frequency on Q18/0. A separate Breezeless E owner in the same discussion reports less regular compressor-frequency/power updates with polling disabled. Thus passive notifications are not a proven replacement for the C1 queries. The [Q1E field report in HA #181116](https://github.com/home-assistant/core/issues/181116) further distinguishes V3 authentication success from failed appliance-level queries: a separate unit with subtype 4096 eventually returned C1 group 1 through AC LAN using message protocol 8. This does not resolve the original Q18 subtype 5120 author's authentication failure, nor establish protocol 8 for our observed subtype 0.

The [official partner V3 cloud documentation](https://iot.midea.com/docs/control-midea-cloud-devices/cloud-2-cloud-v3-api.html) includes a registered-device subscription/callback interface, with partner OAuth and client authorization requirements. No existing authorized AirHome/NetHome subscription interface exposing engineering data was found. The [day report documentation](https://github.com/wuwentao/midea_ac_lan/blob/main/doc/E3.md) describes daily usage statistics for E3 gas water heaters through SmartHome/Meiju, not real-time compressor Hz or NetHome support; do not apply that endpoint to this AC merely because it is a Midea device.

The current tools/lan_read_transport.py implementation intentionally distinguishes query responses from notifications, ignores unsolicited frames during a bounded diagnostic query, and does not treat them as successful replies. A separately labeled, bounded observation mode could be useful after a legitimate V3 session is established. It would require an actual authenticated local connection and should retain only validated measurement categories, not packets or credentials. No such connection is available now; no speculative implementation or deployment was undertaken. No new device requests, pairing, credentials, HA changes or measured Hz. Do not retry the old token or report-type commands without new evidence.

### Vendor plugin event interface and exact-Q18 notification decoder (2026-12-02)

[Midea's plugin API, section 3.4.5](https://iot.midea.com/docs/development-specification/plugin-development/plugin/plugin-api.html) documents the Meiju Weex plugin event receiveMessage, which delivers Lua-decoded JSON plus the original type-04 uplink data. This is separate from sendLuaRequest (section 3.4.3), which can choose LAN-preferred or cloud-only query routing. The event is delivered by the authorized host application; it is not a standalone HTTP subscription endpoint and does not establish support in AirHome or NetHome Plus. Neither the existing NetHome relay nor the independent Homey implementation exposes this event stream.

The [exact Q18 Lua, pinned revision 1c6b37c9](https://github.com/wuwentao/midea-lua/blob/1c6b37c93c31245b8fc20d6cc47104ec3fbfff11/lua/0xAC/T_0000_AC_00000Q18_2023072401.lua#L1915) explicitly handles type-05/A0 status, type-04/A1 (lines 2097–2112), and type-05/B5 (lines 2468–2647). A1 decodes current power-on operating duration in minutes and indoor/outdoor temperatures. This duration is not proven compressor runtime. The C1 decoder (lines 2448–2466) handles groups 4 and 5 without an explicit message-type condition, but has no group-1 compressor decoder. A raw authenticated observation could therefore distinguish unsupported telemetry from fields omitted by this Lua; there is no evidence that Q18/0 actually sends unsolicited group-1 data.

The actual Q18/8 reports in [issue 976](https://github.com/wuwentao/midea_ac_lan/issues/976) show notification B5 and solicited C1; the Q18/8 [issue 894](https://github.com/wuwentao/midea_ac_lan/issues/894) demonstrates measured frequency but not unsolicited frequency. The Q18/0 comments in [HA issue 185149](https://github.com/home-assistant/core/issues/185149#issuecomment-6107752921) document working local B5 capability queries but no engineering push stream. Another independent [ziwoas AC protocol comparison](https://github.com/shostakovich/ziwoas/issues/75) likewise distinguishes B5 notifications from solicited C1 group responses. Do not equate any B5 payload with measured Hz.

No standalone authorized notification subscription available through the installed HA integration was identified. No live packet capture or additional device requests were made. Preserve the current pairing and stock radio; a useful next experiment requires an authorized receiver or a newly documented exact-model notification capture, not another arbitrary command or speculative parser.


### Subtype-specific Lua selection: a concrete lookup defect (2026-12-03)

The merged [midea-lan PR #341](https://github.com/wuwentao/midea-lan/pull/341)
preserves modelNumber separately from the eight-character SN8/appModel and
passes it as a string to MideaAirCloud's protocol metadata lookup. This is
relevant to NetHome Plus, not only SmartHome. The newer MideaAirCloud
implementation attempts /v1/appliance/protocol/lua/luaGetCbc before the legacy
luaGet endpoint. This is protocol-definition retrieval, not a device telemetry
query or a V3 authentication fix.

Two independently inspected omissions prevented our earlier tool from
explicitly selecting subtype 0: tools/fetch-lua.py used a truth-value check
on model_number, while the current midea-local MideaAirCloud.download_lua
ignores its model_number argument and sends only the legacy luaGet request.
The archived partial vendor Lua and the one public Q18 script dated
2023072401 therefore do not establish which exact subtype-specific file the
vendor would currently select. The cloud might still return the same file.
No claim is made that this omission caused any historical 3176 reply.

Seven public midea-lua branches were inspected (ac_c3, ac_lua, add_ac, add_lua,
add_lua2, add_new and main). Six resolve to blob a4337bb2d92cecf525c8b9310aa51d5baea3de11
and main to bbda09b703a9b65615666f7cadb0805d120e4e9c.
The main history records relocation and StyLua formatting. Both versions
contain the same named group-4 and group-5 queries; direct inspection confirms
their command prefix and body size match. Neither contains a named
compressor-frequency or defrost field. These are not new hardware captures.

The research branch adds a pure validation helper and adapts the existing
standalone fetch-lua.py so that the actual legacy metadata request contains
modelNumber="0", derived from independently established Q18/0 discovery.
It checks the selected device type, SN8 and manufacturer code, rejects
contradictory cloud subtype or request identity, and does not change account
or appliance authorization. The six offline tests use synthetic identities;
the exact published test/helper blobs match the locally tested files.
[Full regression CI](https://github.com/petec999/midea-cloud-control/actions/runs/47058135326)
succeeded at commit 06a66e7e531b937519748e096c60de3b7ce7d474.

No new vendor download was performed. The current installed HA diagnostic
service exposes only its fixed state, group1 and q18 read modes; it has no
Lua metadata retrieval action. The existing standalone tool still requires
an interactive login and is not an authorized unattended execution path.
The legacy patch does not add the modern CBC downloader. A future
owner-authorized, existing-session metadata read could check the returned
filename/version, then privately compare its actual query and response
branches with the archived Lua. If the cloud returns the same definition,
close this avenue rather than resend unsupported frames. No new credentials,
login, device command, HA change, pairing change or new Fr/FT measurement.


### Model-only metadata path through the existing NetHome session (2026-12-03)

Further inspection of [midea-lan PR #341](https://github.com/wuwentao/midea-lan/pull/341)
shows that the upstream CLI supports a model-only protocol-definition lookup.
Its synthetic 32-character SN-shaped key embeds the 8-character SN8 at
positions 9–16; the remaining positions are fixed filler. The upstream tests
verify construction of that request, not a successful live Q18/0 download.
This is a protocol metadata lookup, never a device identity for control,
pairing or V3 token issuance.

The research branch adds `q18_lua_metadata` as an explicit, opt-in mode of
the existing shared-session diagnostic service. It sends a bounded
`luaGetCbc` metadata request using the already authenticated NetHome client
and the fixed generic manufacturer 0000 / AC / Q18 / subtype 0 lookup.
Manufacturer 0000 is the public generic file family, not a verified
Airwell-specific manufacturer code. The returned filename is accepted only
if it matches that model family and a valid date-shaped revision; only the
revision, its equality to 2023072401, and presence of a download reference
are reported. A matching filename does not prove identical content or
device-specific compatibility. No real serial, appliance identifier, token,
raw cloud body or download URL is returned. The mode neither follows the
download URL nor executes Lua. It refuses DEBUG logging of the older cloud
client, shares the existing polling lock, never logs in or requests a token,
and does not send an appliance frame. The underlying library can still retry
transient HTTPS failures within the operation's timeout; no new application
retry or fallback was added.

Twelve additional offline tests cover the synthetic model key, explicit
subtype zero, returned metadata validation, secret suppression, malformed
responses, other-cloud/session/debug rejection, absence of device requests
and re-login, and serialization against normal polling. The full
[regression workflow](https://github.com/petec999/midea-cloud-control/actions/runs/47060721825)
succeeded at commit `97e74729680f5a23620a71f03f95b831cd499e67`.
The research mode is not installed in the active HA integration. A public
source search did not identify a confirmed live Q18/0 CBC metadata result
or a newer Q18 Lua revision. No live lookup, device settings change,
account change, firmware change, or new measured Hz. Do not retry via an
unrelated account or force an update of the working integration. If the
mode is later safely available, one metadata read is sufficient to screen
for a changed revision; verify any actual downloaded source separately.


### First live CBC metadata result through NetHome Plus (2026-12-03)

The owner installed the guarded metadata patch from the research branch.
HA reported the integration loaded and advertised the new q18_lua_metadata
mode. The first invocation with an explicit entry selector was rejected
before any cloud request (entry not loaded); invoking the action without
that selector resolved its single loaded coordinator. One metadata read
through the existing authenticated NetHome Plus session then returned:

- status: unverified_metadata
- lookup_scope: generic_model_not_device_bound
- model: 00000Q18; requested subtype: 0; manufacturer lookup: 0000
- download_reference_present: true
- protocol_revision: null; same_revision_as_archive: null
- physical_measurements: false

This is new live evidence that the vendor CBC metadata endpoint returns
a nonempty download reference for the generic Q18/0 lookup with the
existing NetHome session. It does NOT prove that the returned reference
identifies the intended model-specific file, a new Lua revision, or the
installed Airwell OEM variant. The strict expected filename/date pattern
did not match the metadata. No file was fetched. The actual filename,
URL and raw response are deliberately not exposed by the installed mode.
The next discriminating step would be a bounded, privacy-preserving
classification of the metadata and a verified vendor-host-only read of
the referenced definition, without executing Lua, sending appliance
frames or making a new login. Do not treat unknown metadata as new
telemetry or rerun the same metadata-only action without a reason.

A subsequent HA state read showed heat, target 26 C and error code 0.
No device setting command, token request, pairing change, additional
login or firmware modification was made. No actual Fr/FT measurement.


### Bounded static source audit after the live CBC metadata result (2026-12-03)

The new opt-in mode `q18_lua_source_audit` extends the proven metadata lookup
with one bounded GET of the returned vendor definition. It uses the existing
NetHome session only for the fixed generic Q18/0 metadata request. The file
download uses a separate anonymous HTTPS session, no cookies, no account
headers, no redirects and no proxy environment. The initial allowlist is
restricted to the vendor domain families appsmb.com, smartmidea.net, midea.com
and midea.cn. The resolver rejects nonpublic, reserved and multicast addresses.
Unknown CDN families, insecure URLs, unexpected encodings and oversized
responses fail closed. CBC decoding follows the public MideaAirSecurity
implementation in [midea-lan](https://github.com/wuwentao/midea-lan/blob/main/midealan/security.py):
the public application constant is used, not user credentials or LAN keys.
No Lua is executed, written to disk, returned through HA or published.

The static lexer ignores comments and treats quoted text separately. It checks
legacy function structure, compares literal query names with the public
archive, recognizes literal C1 group query selectors, and reports only
allowlisted engineering-name candidates. File hashes and query counts are
evidence of source identity or differences, not proof of available
measurements. The generic manufacturer 0000 lookup remains explicitly
not device-bound. A matching filename, a new hash, a new field name, or a
different selector does not establish a supported Q18/0 read.

The [regression run](https://github.com/petec999/midea-cloud-control/actions/runs/47070699236)
at c81b6e9e7a66751c6edd7fb6fe41082ef8cab443 completed 308 tests successfully,
including 12 source-audit tests and seven installer tests. Its ephemeral
fixture was the actual immutable public Q18 Lua archive at
[ee9e1155](https://github.com/wuwentao/midea-lua/blob/ee9e1155f7e2b20eaf60f6f047df46123c5afb47/lua/0xAC/T_0000_AC_00000Q18_2023072401.lua).
The file matched the known Git blob, SHA-256
0c6dd68f8b2b3ced1fcaa6a28d5562783c4d9be18f41ae1d25f3c2c7ea6e3bb5.
The analyzer recovered 110 distinct query names, no added or missing names,
literal groups [4,5], and engineering key candidates current_humidity,
real_time_power and real_time_power_10 only. There was no literal group 1
or compressor-frequency key. This verifies the analyzer against real archived
source, not the current cloud file.

The targeted installer `tools/install-q18-lua-audit.py` requires the exact
previously installed metadata helper, modifies only unique diagnostic anchors,
preserves unrelated local code, backs up changed files, runs a configuration
check and rolls back on failure. It does not restart HA itself. The tested
revision is c81b6e9e7a66751c6edd7fb6fe41082ef8cab443. No source-audit deployment
or live file download has yet been performed; the currently installed HA
mode returns only metadata. No appliance commands, new login, authorization
changes, pairing changes or measured compressor Hz occurred in this step.


### First live static source-audit attempt (2026-12-03)

After the owner installed the pinned source-audit patch and restarted HA,
the new diagnostic mode was advertised. A single authorized invocation
returned status download_host_or_url_not_verified, download_reference_present
true, filename_mentions_q18 false, protocol_revision null and
same_revision_as_archive null. The generic Q18/0 metadata request therefore
still returned a reference, but the URL validation blocked the GET. The
status does not distinguish an unapproved host from another rejected URL
property. The filename flag also does not distinguish a missing filename
from a filename that does not contain Q18. The returned host, URL and
filename are not exposed by the installed mode. No file was downloaded,
decoded or compared; no physical measurements or device binding were
verified. Do not broaden the CDN allowlist on this evidence alone. A
future discriminating diagnostic could classify the rejected URL property
and verify any candidate vendor CDN independently before downloading.
No device command, new login, token request, pairing change or firmware
modification was performed. The pending one-shot task was paused before
this direct invocation to avoid a duplicate audit.


### Blocked reference classification and documented legacy comparison (2026-12-03)

The official [NetHome Plus app description](https://play.google.com/store/apps/details?id=com.midea.aircondition)
states that its cloud is powered by AWS. That is a possible explanation for
a non-Midea CDN hostname, NOT evidence that the actual returned link uses
AWS or that arbitrary S3/CloudFront objects are trusted. Public source
review did not establish the hostname returned by this lookup. The live
first-generation audit reported only a combined URL-rejection status.

The updated audit helper reports separate fixed categories for filename
shape, URL scheme, host family and URL-rejection reason. It never returns
the URL, its path, userinfo, query or fragment, or the raw filename.
Constrained static brand-labelled DNS hints may be reported for known CDN
families, without authorizing them. No CDN host has been added to the
download allowlist and no HTTP URL is upgraded or fetched.

The public [midea-lan MideaAirCloud downloader](https://github.com/wuwentao/midea-lan/blob/main/midealan/cloud.py)
documents legacy luaGet as a fallback to luaGetCbc. The revised helper
performs at most one application-level legacy lookup with explicit subtype
0, and only after a blocked CBC download reference. It preserves the CBC
result separately. The legacy decoder follows the public app-key ECB
format. Requests retain the original generic model-only scope, no new
login, no appliance frames, no secret retrieval and no pairing or
firmware changes. The same strict HTTPS/CDN/DNS checks apply to both
endpoints; a failure of the original metadata API does not trigger a
legacy retry. The library's own bounded transient retries are unchanged.
Both results remain source evidence, not physical measurements.

At commit 9e6213272b73274ba960059e89ded7b99021ae29 the
[regression workflow](https://github.com/petec999/midea-cloud-control/actions/runs/47072352876)
completed all 321 tests, including the 13 additional classification,
legacy fallback and installer tests. The pinned real public Lua fixture
continues to reproduce the 110 named queries and literal C1 groups 4/5.
The single-file upgrade checks the original installed helper and metadata
blob hashes, makes a private backup, validates HA configuration and rolls
back on failure. It does not replace the client, coordinator, service
definitions or HACS integration and does not restart HA itself.
The upgrade has not been applied to HA; the current live integration
still uses the first-generation source audit. No additional device request
or live Lua download has been performed in this iteration.


### Live CBC versus legacy reference classification after upgrade (2026-12-03)

After the owner applied the pinned single-file upgrade and restarted HA,
the Jaśminowa integration was loaded and advertised q18_lua_source_audit.
One invocation without entry_id returned the new attempts array,
confirming the upgraded helper ran. Both the CBC and the one documented
legacy fallback returned the following identical classifications:

| Field | CBC | Legacy |
| --- | --- | --- |
| Download reference present | true | true |
| Filename shape | other_lua_name | other_lua_name |
| Filename mentions Q18 | false | false |
| URL scheme | http | http |
| Host family | aliyun | aliyun |
| Rejection | non_https | non_https |
| Protocol revision | null | null |

The actual problem is now discriminated: both references were HTTP,
not HTTPS, under the Alibaba Cloud domain family. Neither response
provided a safe static brand-labelled host hint. The file names had a
.lua suffix but neither identified Q18. Identical classifications do not
prove the links or files themselves were identical. The scope was the
generic manufacturer 0000 / model 00000Q18 / subtype 0 lookup, not a
verified device-specific mapping. No download or decryption occurred;
no URL, raw filename, or signed parameters were returned or published.

Public source review on 2026-12-03 found no independent confirmation of
the specific returned OSS bucket or a trusted HTTPS reference to the
same Q18 definition. The public [midea-lan downloader](https://github.com/wuwentao/midea-lan/blob/main/midealan/cloud.py)
and [midea_auto_cloud downloader](https://github.com/sususweet/midea_auto_cloud/blob/master/custom_components/midea_auto_cloud/core/cloud.py)
follow returned download references but do not establish ownership of
this particular host. The complete, non-truncated public
[midea-lua main tree](https://api.github.com/repos/wuwentao/midea-lua/git/trees/main?recursive=1)
still contains exactly one Q18-named source:
lua/0xAC/T_0000_AC_00000Q18_2023072401.lua, Git blob
bbda09b703a9b65615666f7cadb0805d120e4e9c, matching the known archive.
No new model-specific source was located. Public reports for Q18 subtype
8 are not evidence of supported engineering telemetry for subtype 0.

Do not rewrite the HTTP URL to HTTPS, expand the allowlist to all Aliyun
hosts, or repeat the same lookup. A future useful input would be
independently verified vendor-issued HTTPS metadata and an actual
model-specific mapping; absent that, this generic cloud Lua path is
exhausted within the current constraints. No changes were made to HA or
the appliance, no new login or token request, and no new measured Fr/FT.


### Historical Q18/44204 unsolicited A5 field evidence (2026-12-08)

The change in research priority follows the owner's successful SmartHome setup and the other integration thread's reported working LAN V3. The native integration is using model 00000Q18 with subtype value 44204; this is not necessarily a subtype newly negotiated by the appliance query. In [midea-local v15.2.1 device.py](https://github.com/midea-lan/midea-local/blob/v15.2.1/midealocal/device.py#L251-L255) the subtype comes from configuration, while the [appliance response handler](https://github.com/midea-lan/midea-local/blob/v15.2.1/midealocal/device.py#L672-L685) separately updates the message protocol version. [Current discovery code](https://github.com/midea-lan/midea-local/blob/main/midealocal/discover.py#L198-L207) extracts a subtype from the discovery reply if present. Keep the earlier observed subtype 0 and the current reported subtype 44204 as separate metadata observations.

**Newly located historical field evidence (not a new capture on the Airwell):**

- [midea_ac_lan #345](https://github.com/wuwentao/midea_ac_lan/issues/345), 2024-10-06: the reporter identifies the device as 00000Q18 (44204). Its actual error log includes a full AA frame with message protocol 8, message type 0x04, body type 0xA5.
- [midea_ac_lan #346](https://github.com/wuwentao/midea_ac_lan/issues/346), 2024-10-06: the reporter has Q13/8 and Q18/44204 units. Two A5 frames can be associated with the Q18/44204 by cross-checking the same reporter's device label and matching identifier in [issue #49](https://github.com/wuwentao/midea_ac_lan/issues/49). No unique identifier is reproduced here. Those frames use message protocol 2.
- These are actual received type-04/A5 packets, logged as unrecognized message bodies by the historical parser, not C1 query replies or synthetic fixture data. The presence of 0x04 confirms notification message type, not that the unit sends notifications continuously or without any preceding command.

Offline verification of the three public frames: each starts with AA, frame length equals the second byte plus one, and the sum of bytes after AA, including the final checksum, is zero modulo 256. The first frame has 45 bytes; the other two have 44. Taking the body after the ten-byte header and excluding the final checksum, applying the offsets and frequency-echo guard in [midea-lan PR #319](https://github.com/wuwentao/midea-lan/pull/319) gives:

| Source | Message protocol | Fr/echo | Raw power field LE | Guarded power | Candidate T2 | Candidate T3 | Candidate TP |
| --- | --- | --- | --- | --- | --- | --- | --- |
| #345 | 8 | 0/0 | 256 | 0 W | 20.5 C | 19 C | 19 C |
| #346, two frames | 2 | 0/0 | 483 | 0 W | 23.5 C | 20.5 C | 19 C |

The new decoder was hardware-validated on Q1A/0, not these Q18/44204 units. These offline decoded values are **not independently validated physical measurements**. Zero frequency matching an echo is insufficient proof that the layout is identical; the raw nonzero power fields do not represent established input watts. The guard produces 0 W at zero frequency. No nonzero Fr, FT, measured fan RPM, defrost or trustworthy engineering temperature has been established from these historical Q18 captures. They do establish actual A5 notification support on at least two reported Q18/44204 installations and make observing A5 on the owner's existing authorized LAN technically relevant.

The [new Q18 Lua](https://github.com/wuwentao/midea-lua/blob/main/lua/0xAC/T_0000_AC_00000Q18_2024013001.lua#L3162-L3210) still explicitly builds only C1 groups 4/5, and other query names fall into the B1 property path. The current [native C1 group request implementation](https://github.com/midea-lan/midea-local/blob/main/midealocal/devices/ac/message.py#L500-L535) uses a shorter body. The other integration thread already tested the vendor Lua groups 4/5 and native engineering-group variants without replies, and observed no A5 during more than nine minutes of heating. Therefore do not repeat those tests or treat the historical A5 as an Airwell measurement.

Next useful evidence: existing-session logs from normal operation, especially natural state transitions, or an exact-model nonzero A5 capture from another owner with confirmed interpretation. Do not start a parallel socket, trigger appliance state changes, modify the active integration, or claim a zero-Hz sensor is valid solely because the generic decoder accepts a zero/zero echo. No new device requests, configuration changes, credentials, or deployment were performed in this review. This documentation-only commit records the public-source offline analysis; it does not add a speculative decoder.

### 2026-12-10: appliance-reported subtype and A0 request variants

Read-only review of existing Home Assistant logs from 8 December, without a new device request. At 09:12:41 CET the existing LAN V3 connection received a type 0xA0 appliance-info reply, with body length 19, header appliance-protocol version 0, reported appliance type 0xAC, and body bytes 2–3 interpreted little-endian as 44204 (0xACAC). This independently corroborates the configured subtype 44204; the earlier discovery observation of 0 remains distinct. The log representation omits the original trailing checksum, so this is not a full wire-frame checksum validation. The interpretation follows [midea-lan PR #303](https://github.com/wuwentao/midea-lan/pull/303) and the official [Midea hardware access guide, section 2.6.3](https://iot.midea.com/docs/device-access-file/new-device-access.html). No unique identifiers or undocumented payload tail are reproduced.

Offline inspection of [Q18 Lua 2023072401](https://github.com/wuwentao/midea-lua/blob/main/lua/0xAC/T_0000_AC_00000Q18_2023072401.lua), [Q18 Lua 2024013001](https://github.com/wuwentao/midea-lua/blob/main/lua/0xAC/T_0000_AC_00000Q18_2024013001.lua#L3094), and [midea-local v15.4.0](https://github.com/midea-lan/midea-local/blob/v15.4.0/midealocal/message.py#L731) establishes three A0 request layouts. The short vendor variant (11 bytes, header version 3) is present in both revisions; the long vendor variant (31 bytes, header version 3, 20 zero body bytes) is present in 2024013001. The native library sends 30 bytes with header version 0 and 19 zero body bytes. All three constructed examples passed offline length and additive checksum checks. Only the native variant is confirmed in the reviewed historical local log. The official general SDK example uses a 31-byte A0 request with version 0 and shows a version-2 response on a different appliance type. Consequently, request and response header version need not be identical; neither A0 variant nor a changed header version is evidence of unlocking C1 or A5. A0 is documented as an information query during initialization, not an engineering-mode enable command. The general SDK guide also describes 0x04/0x05 as appliance-originated reports forwarded to cloud/app, not a guarantee of periodic engineering reports on a local socket.

Home Assistant Core 2026.12.1 declares midea-local 15.4.0 in its [manifest](https://github.com/home-assistant/core/blob/2026.12.1/homeassistant/components/midea/manifest.json). Historical native probe logs show timeouts for groups 0/1/2/3/4/5/7 and B5, with version 0. These are historical outcomes, not a readback of the current in-memory unsupported list after the later HA restart. No need to retry them without a materially different verified path. No new Hz, refrigerant temperature, fan RPM, defrost or internal power measurement. Do not send alternative A0 variants solely to force a protocol version; no existing authorized HA action for an isolated A0 read was found. Keep passive monitoring and existing local control intact.

### 2026-12-10: candidate embedded 0x0D network status in 0x1E responses

A passive read of existing Home Assistant AC debug logs between 08:45 and 11:40 CET returned eight Received/query messages classified as body type 0x1E. All eight visible 20-byte bodies have the same structural prefix: candidate inner length 30, device type AC, sync byte equal to length XOR device type, and inner message type 0x0D at offset 8 of the visible body. This is consistent with the leading portion of a module-to-appliance network-state notification after the leading AA sync byte, not an engineering report. The candidate inner frame would require 31 bytes including sync and checksum, so its original full integrity cannot be checked from the available body. Do not synthesize missing bytes or treat the reconstructed outer header as original wire data.

The publicly hosted [M-Smart UART protocol V2.1.14, sections 3.2.3 and 3.6.1](https://midea-file.oss-cn-hangzhou.aliyuncs.com/2025/5/21/11/SEHiSJUctZtYRTyzsuhV.pdf) assigns the 0x0D payload layout to the 0x63 response format. Applying the documented offsets to these eight *partial* candidates yields module type 1, station mode 1, signal level 3 or 4, router state 0, Midea-cloud state 0, and local-connection flag 1. No private IP address, MAC, device identifier, or raw frame is published. This is evidence consistent with connected network/cloud states at the observation times, not an independent cloud-session verification. The first candidate was before the heating test; seven were after shutdown. None establishes cloud connectivity during the heating interval. The cloud bitmask, connection count, full payload, original checksum and reason for embedding/truncation remain unverified. PDF page rendering failed; the section text was accessible, with independent structural corroboration in the [Midea hardware access guide, 2.6.3](https://iot.midea.com/docs/device-access-file/new-device-access.html) and [ESPHome PortaSplit source](https://api-docs.esphome.io/midea__portasplit_8cpp_source) (different hardware).

The official guide associates appliance-originated 0x04/0x05 reports with cloud-connected data forwarding; it does not promise that diagnostic A5/C1 reports are generated by every AC or delivered to every authenticated LAN client. These candidate flags weaken a simple disconnected-cloud explanation for the absence of reports at the observed times. They do not prove that reports were generated, routed to LAN, or suppressed by the module. No active query, cloud/session change, serial injection, reset or hardware action is justified by this finding. Retain the existing passive observation window; no new AC engineering measurements or estimated Hz.

### 2026-12-10: documented LAN status forwarding and response deadline

The official [Midea module instructions, sections 5.3–5.5](https://iot.midea.com/docs/device-access-file/02_module/02_module-description/module-instructions.html) describe transparent transport in both directions. Section 5.4.3 explicitly allows status reports to be forwarded to all local TCP clients; 5.5.3 separately describes cloud forwarding. Section 5.3.2 documents a one-second appliance-side reply deadline for request types 0x02, 0x03 and 0xA0 and matching message type/identifier checks. The module may discard late or invalid responses. The [hardware access guide, section 2.6.3](https://iot.midea.com/docs/device-access-file/new-device-access.html) further separates transport from model-specific payload interpretation. This is general module/SDK documentation, not a confirmed firmware specification for the installed Airwell radio. It weakens a categorical cloud-only explanation for absent A5, but does not establish that this unit generates or forwards A5 or C1. A longer client timeout alone cannot recover a response that has already been discarded inside the module.

Read-only review of the installed midea-local 15.4.0 receive path ([device.py](https://github.com/midea-lan/midea-local/blob/v15.4.0/midealocal/device.py#L688)) confirms that normal decrypted payloads are passed to the device parser even when they are not responses to a pending query. A narrow AC logger cannot prove completeness before the parser. Filtered existing HA log searches on 10 December, 08:45–12:27 CET, returned no matching Midea warning/error entries for illegal payload/message or errors processing messages. This is not a raw network capture and does not exclude silent filtering, missing logs, or a failure upstream of the LAN session. The broader DEBUG logger was not enabled. No changes to the appliance or integration, no new requests, no additional connection. No engineering measurements were obtained. Do not retry prior queries merely by increasing the timeout.

### 2026-12-11: Carrier Q18 repeated C1-41/47 readings and C1-44 counter failure

New field report from the same Carrier owner, [midea-local #1118, 2026-12-11 05:05 UTC](https://github.com/midea-lan/midea-local/issues/1118#issuecomment-7610556566), directly answering our earlier question. The owner reports a cooling test with midea-local 15.5.0 and a separate read-only LAN V3 client. There were 19 running samples roughly 25.6 seconds apart, spanning 7 min 42 s. C1-41 and C1-47 returned values in all 19 samples: initially 14 Hz / 21 W, subsequently 32 Hz / 555–757 W. This is repeated field-reported engineering telemetry on a Carrier 00000Q18 with *saved* subtype 0, not our Airwell or a confirmed negotiated subtype 0. Firmware and negotiated subtype remain unconfirmed. Carrier Air Healthy Home was the owner's working phone app; the LAN credentials were recovered from an existing HA backup, not obtained via a newly verified cloud-token method. No new authorization path follows from this report. These were queried C1 replies, not spontaneous 0x04/0x05 notifications. No independently measured compressor frequency, whole-unit input power, FT, T2/T3/TP, fan RPM or defrost data were provided in this comment. Raw C1-41/47 frames were not published, so their checksums and interpretation cannot be independently checked.

The published sanitized C1-44 payload groups show that the three bytes interpreted as instantaneous whole-unit power remain zero throughout. Energy method 12 produces a 2.56 kWh startup jump and repeated 655.36 kWh session steps; method 101 produces a 1 kWh startup jump and 100 kWh session steps. Both are inconsistent with the short test; the session field's second byte advanced from 0 to 7, then returned to 0 at shutdown. Its real unit is unknown. The reported approximately 0.092 kWh integrated compressor telemetry is a scale comparison, not a calibrated whole-unit energy measurement. Neither method is a valid power fix on this evidence.

Code cross-check against [midea-local 15.5.0 AC parser](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L1844) and [C1 dispatcher/47 parser](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L2029): the full C1 body has group selector at index 3, with group payload beginning at index 4. In group 41 payload, byte 0 is Fr, byte 1 FT, bytes 7/8 T2/T3 and byte 10 TP. Group 47 payload offset 6 is an unsigned two-byte little-endian compressor power field (default IntParser byte order). These are code definitions, not independently validated exact-model raw readings. No new decoder is justified. Existing HA logs 05:24–06:24 CET on 11 December contain routine C0/query and 0x1E/query, without C1/A5. No new requests or changes to HA/appliance were made. Next useful evidence is an actual sanitized C1-41/47 capture, A0-confirmed subtype and firmware from the Carrier owner, or a spontaneous engineering report in our existing authorized logs. Do not retry previously rejected Airwell C1 groups on the strength of the Carrier results alone.

### 2026-12-14: Claudio's Q18/44204 C1-41 and C1-47 raw-frame validation (LAN V3)

**Source:** [crivabene's direct response, 2026-12-14 12:00:53 UTC](https://github.com/midea-lan/midea-local/pull/1130#issuecomment-7698059513), following [our question](https://github.com/midea-lan/midea-local/pull/1130#issuecomment-7697911118). This is an external field report, not a measurement from Jaśminowa. Three indoor units share one outdoor unit (multisplit); the reporter states model family Q18, subtype 44204, negotiated message protocol 0, LAN V3 and midea-local 15.5.0. The Midea app reports V1.0.8 (150029092122) for each unit; the exact board/radio firmware identity and comparability with Airwell are not independently established. The reporter observed actual and target frequency 0 Hz when idle and up to 37 Hz during heating, with the three readings moving together. C1-47 responded but always decoded to 0 W, including when running. The reporter used standard integration polling after authentication, not a special diagnostic client. The full frames below were captured with all units off, so they do not themselves prove nonzero Hz during operation.

The earlier December 2 statements in this document about failed V3 authentication describe the historical cloud/credential path, not the current Airwell integration: local V3 C0 is now working, with an appliance-information reply corroborating subtype 44204 and protocol 0 (see December 8 entry above). Do not confuse discovery subtype 0, subtype 44204, negotiated message protocol and the protocol byte of an individual reply.

Public, sanitized source frames (unaltered, never transmitted in this audit):

```text
C1-41 request  aa11ac000000000000034121014100013c5f
C1-41 response aa1fac00000000000303c1210141000000008c0556573e3e000000000000d27f
C1-47 request  aa11ac00000000000003412101470001eda8
C1-47 response aa1fac00000000000303c12101470000000000000000000000000000000044c1
```

**Offline integrity audit:** using the exact [v15.5.0 CRC8 lookup table and calculate()](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/crc8.py) and [AA header/checksum semantics](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/message.py#L358-L363), all four frames satisfy `len(frame) == frame[1]+1`, `CRC8(frame[10:-2]) == frame[-2]`, and `sum(frame[1:]) % 256 == 0`. Recomputed values:

| Frame | Total bytes | Header byte 8 | Type byte 9 | CRC8 | Additive checksum |
| --- | ---: | ---: | ---: | --- | --- |
| 41 request | 18 | 0 | 03 | 3c | 5f |
| 41 response | 32 | 3 | 03 | d2 | 7f |
| 47 request | 18 | 0 | 03 | ed | a8 |
| 47 response | 32 | 3 | 03 | 44 | c1 |

Both requests are exactly the standard short `MessageGroupDataQuery` format ([v15.5.0 AC builder](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L500-L547)): body `41 21 01 41|47 00 01` then CRC8, no variable serial byte. Replies are solicited type-03, not A5/04/05 notifications. Byte 8 is 03 in both valid responses even though the requests and reported negotiated version are 0. [v15.5.0 appliance-info handler](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/device.py#L672-L685) updates the outgoing protocol on the A0 appliance reply; [group matching](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L391-L400) checks AA/type/body and group nibble, not equality of protocol byte 8. Therefore protocol 3 in a reply is not a reason to send protocol 3 or force renegotiation. It is also unrelated to encrypted LAN transport version V3.

**Offline field interpretation** (source [group-41 parser](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L1838-L1876), [group-47 parser and dispatch](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L2026-L2068)): payload starts at full AA byte 14. Group 41 payload is `00 00 00 00 8c 05 56 57 3e 3e 00 00 00 00 00 00`. Applying the published parser gives Fr=0, FT=0, indoor ambient 28 C, indoor coil 28.5 C, outdoor coil 6 C, outdoor ambient 6 C, discharge field 0. These are decoded idle-frame fields, not independent sensor calibration; in particular TP=0 may be unavailable or an idle placeholder. Group 47 payload is 16 zero bytes, so compressor power decodes to 0 W. No independent power validation and no nonzero Fr/FT raw frame have yet been supplied. C1-42/43/45 fan/humidity/defrost data are not demonstrated here.

**Differential against the existing Airwell research:** the old repository Lua-derived q18_power/q18_humidity builders ([q18_read.py at 3bf3f687](https://github.com/petec999/midea-cloud-control/blob/3bf3f6879085013c036aecbd0b6a662235e8ec46/custom_components/midea_cloud_control/q18_read.py)) use a longer body with 16 zero bytes and a serial; those historical cloud commands are not equivalent to this short native LAN group query. That difference does not establish that the current native Airwell integration sends a different request: both installations report v15.5.0, whose short group query construction is deterministic for the same version/group. The actual previously transmitted local Airwell AA frames have not been independently recovered in this audit. Do not retry merely because a different historical cloud builder exists.

The native [build_query sequence](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/__init__.py#L727-L761) includes C0, combined B1 and self-clean query, two B5 capability queries, power/humidity and group 0/1/2/3/7; the BB subprotocol branch is distinct. [Probe handling](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/device.py#L554-L657) retries before recording a class in the unsupported list and awaits appliance info before constructing the normal queries. Inspect the owner's already saved log for actual query hex, timestamps, skips, and any reply with body C1 or protocol byte 3; if debug evidence is unavailable, state that explicitly. Compare exact firmware identifiers with verified board/module provenance and do not infer equality from a generic app version. Seek a running raw C1-41 sample with nonzero Fr/FT from external reporters. Preserve the established LAN integration. No new device requests, restarts, account changes, credentials, firmware, or control-code changes were performed for this audit. No evidence yet warrants a live replay. This entry is a documentation-only checkpoint.
