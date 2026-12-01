# Physical diagnostic interface triage for Airwell HDH and Midea OEM clones

## Evidence-first conclusion (2026-12-01)

**Do not attach an S1/S2 RS-485 ESP32 listener to the Airwell HDH indoor/outdoor terminals solely because an OEM Senville central unit supports S1/S2.** On the *candidate* HDH family, the official indoor wiring diagram **16022000003662** labels the inter-unit terminal connections **W / 1(L) / 2(N) / S / PE**, not an isolated 5 V S1/S2 differential pair. Outdoor diagram **16022000019533** likewise shows W, 1(L), 2(N), S, L, N and mains feed. The S terminal is *not source-confirmed* as the S1/S2 physical layer and may be electrically hazardous.

Sources: [Official Airwell HDH service manual (indoor diagram, PDF p. 13)](https://lh.airwell-res.com/sites/default/files/product_uploads/20AW-SERVICE%20MANUAL%20HDH-EN-20200221-Rev01_0.pdf#page=13), [outdoor diagram, PDF p. 14](https://lh.airwell-res.com/sites/default/files/product_uploads/20AW-SERVICE%20MANUAL%20HDH-EN-20200221-Rev01_0.pdf#page=14), [MidATRIX/midea-s1s2-rs485-monitor](https://github.com/MidATRIX/midea-s1s2-rs485-monitor).

The official HDH candidate indoor diagram explicitly marks a **Wi-Fi Controller**, a **DISPLAY BOARD CN3 (CN30)** and an **optional Wire Controller**. It also labels **CN8 ROOM TEMPERATURE SENSOR** and **CN9 PIPE TEMPERATURE SENSOR**. These are physical connector labels for this HDH family only — the *actual* Jaśminowa indoor PCB and commercial model have not been verified to match, so do not equate protocol code `00000Q18/0` with `AW-HDH012-N91`.

### OEM protocol branches are not interchangeable

- **MidATRIX S1/S2**: passive 4800-baud RS485 differential bus measured on a separate-supply Senville ducted system; rich ODU telemetry. The project's own warning says shared-supply mini-splits can have dangerous voltages at similarly labeled terminals. The candidate Airwell HDH diagram instead identifies W/L/N/S. No plug-and-play match.
- **MidATRIX HA/HB**: a *different* two-conductor HBS/AMI ~19 V controller bus, measured with a specific Senville/KJR-120W central system. It can repeat S1/S2 engineering records. The candidate Airwell HDH diagram does **not** establish such a physical HA/HB bus.
- **HomeOps Midea XYE**: different wired-controller RS485 bus. Existing Airwell diagram shows an optional wired-controller connection but does not label it XYE. Do not equate these.
- **reneklootwijk/midea-uartsniffer**: SmartKey-to-AC serial bridge requiring hardware inserted in the communication path; unlike network polling, it is not truly non-invasive. It may preserve the original dongle in the communication chain but requires verified pinout/logic voltage and continuity.
- **citi94/midea-homekit-dongle**: replacement SmartKey tested on Senville with indoor UART, substantial compressor service telemetry. Does not verify our installed Wi-Fi module type, and swapping hardware changes the control path.
- **fmck3516/midea-telemetry-esphome**: a separate outdoor TEST interface tested on other outdoor PCB types, not confirmed by the present Airwell drawing. Outdoor cabinet contains hazardous mains/inverter capacitors; no owner DIY hookup recommendation.

### Most practical next identification path

1. **Non-invasive model identity**: obtain actual label of indoor and outdoor units, remote-controller model and (if visible without opening energized compartments) Wi-Fi module/SmartKey product code. Distinguish commercial Airwell HDH/HDHC/HDL/other series from protocol model `00000Q18`.
2. **Manufacturer remote Inquiry**: when a *matching* manual and remote model are identified, its display-based Fr, FT, T2, T3, T4/TP values can validate real measurements independently of NetHome Plus and without changing pairing. HDH's documented LED×3 then SWING×3 sequence is not universal; HDHC/other OEM manuals have different sequences.
3. **If a technician verifies a low-voltage serial bus**, capture real read-only frames with isolation/pinout verification and validate against the measured ZAMEL LEW-01 power and known C0 state. No speculative communication with S/L/N or outdoor inverter wiring.

This research makes **no new discovery about the exact Jaśminowa PCB** and does not unlock Hz/defrost via NetHome Plus; it eliminates a dangerous unsupported assumption about S1/S2, while promoting the indoor factory Wi-Fi/display branch as the better identification target.

No HA settings or appliance configuration were changed in this investigation.
