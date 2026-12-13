# Q18/44204 A5 decoder compatibility audit — 2026-12-13

Scope: offline research only. No HA change, appliance command, active probe, new LAN connection, credential access, or deployment.

## Two published A5 interpretations

- [Q1A/0 field report #318](https://github.com/wuwentao/midea-lan/issues/318) reports equal frequency bytes 1 and 3 and a little-endian whole-outdoor-unit power field at 8–9.
- [Midea Duo MP12 discussion #469](https://github.com/mill1000/midea-ac-py/discussions/469), 2026-08-15, instead describes byte 1 as the commanded frequency cap, byte 3 as actual frequency, and byte 9 as current. It also describes A6 as carrying group-7 load fields and frequency. No full raw unequal-frequency A5 frame or exact Q18 identity is supplied in that discussion; this is a reported alternative layout, not a validated Q18 decode.

## Verified source behavior

Pinned midea-lan commit 09f58c3078137d892c5bd5e5f6693c83:
- [A5Body and constants](https://github.com/wuwentao/midea-lan/blob/09f58c3078137d892c5bd5e5f6693c83/midealan/devices/ac/message.py#L1711): body length >=27, bytes 1 and 3 must match. A match of zero/zero returns frequency zero and realtime_power zero.
- [Device precedence](https://github.com/wuwentao/midea-lan/blob/09f58c3078137d892c5bd5e5f6693c83/midealan/devices/ac/__init__.py#L829): any A5 message carrying realtime_power latches _a5_power_seen. Subsequent C1 realtime_power is deleted when present, unless that C1 has frequency zero (sets power to zero). The code does not test whether the C1 power is positive. Only initialization assigns the flag false in this file. This is midea-lan behavior, not proof of the same behavior in our installed midea-local.

## Public Q18 corpus and offline differential

Extracted four unique full type-04/A5 AA frames directly from [#345](https://github.com/wuwentao/midea_ac_lan/issues/345) and [#346](https://github.com/wuwentao/midea_ac_lan/issues/346); for #346 matched the Q18/44204 device identifier against [#49](https://github.com/wuwentao/midea_ac_lan/issues/49), without storing/publishing device IDs. All four passed outer length, additive checksum, and CRC-8 (reflected 0x8c) checks. Body offsets include body type as byte 0.

| Source | Message protocol | Full length | Count | Bytes 1/3 | Raw LE 8–9 | A5 guard |
| --- | ---: | ---: | ---: | --- | ---: | --- |
| #345 | 8 | 45 | 2 | 0/0 | 256 | accepts |
| #346 | 2 | 44 | 2 | 0/0 | 483 | accepts |

In a local JavaScript transcription of the two relevant upstream code branches, each of these four actual public A5 frames was placed between two **synthetic** C1 power updates, 600 W then 700 W. All four yielded 600 -> 0 -> 0 W, because the A5 zero/zero acceptance latches precedence and the later positive C1 field is removed. The test models the specific branch logic, not the complete library runtime or the appliance. It does not show real Q18 power or demonstrate that any of those devices actually emitted that C1 sequence.

A separate explicitly synthetic fixture mutated the PR #319 heating fixture to byte 1=63, byte 3=33 and recomputed its body CRC. The A5 guard rejected it, as expected. This proves the guard's structural effect, not that our Q18 emits unequal values.

## Implication

Do not replace the current library with a generic A5 decoder just to expose measurements. A valid checksum and zero/zero frequency match do not establish the model-specific meaning of all fields. A future Q18 analysis should retain both raw frequency bytes, record raw 8–9 separately, preserve independent C1 measurements and timestamps, and require independently corroborated semantics before reporting measured Hz/watts. A6 remains unclassified for Q18. No raw nonzero unequal-frequency Q18 A5 frame has been located here. No new Airwell measurements or new commands.

Existing Capture remains the appropriate passive source while an authorized session is running. A completed capture is not continuous observation. No speculative decoder or live change in this commit.

## Follow-up: real unequal A5 and candidate lifetime counter (2026-12-13)

A re-scan of all unique complete type-04/A5 packets in #345 and #346 recovered 11 frames with valid AA length, outer additive checksum and body CRC-8. One actual #346 frame (AC Corridoio, 2024-10-06 17:22:49.734, protocol 2, 44 bytes) has body[1]=0 and body[3]=50. It is rejected by the upstream equality guard. A later frame from that same device has 0/0. Device identity cannot be bound to Q18/44204: the reporter lists both Q13/8 and Q18/44204, and the known Q18 from #49 is AC Tavernetta, not this device. The structural mismatch is real; whether 50 denotes a physical frequency is unverified. Do not remove the guard globally on this basis.

The MP12 discussion #469 also reports a lifetime energy register at A5 body[5:7] (little endian), echoed in C1 group 5. On the four already identity-associated Q18 A5 captures, that candidate field is:

| Source | Number of frames | A5 bytes 5–6 | Unsigned LE raw value | Time between samples |
| --- | ---: | --- | ---: | --- |
| #345, Q18/44204, protocol 8 | 2 | BE 0B | 3006 | 376.850 s |
| #346, Q18/44204, protocol 2 | 2 | 11 01 | 273 | 18.416 s |

The seven other A5 frames have zero in those bytes, including the unequal 0/50 frame. The candidate is stable within each short Q18 sample pair and differs across installations. These observations are compatible with a retained counter but equally compatible with another device-specific field. Neither its unit nor its interpretation is established: there is no corresponding Q18 C1-45 payload, meter history over a counter transition, or nonzero-frequency A5 from the user's unit. Do not label the raw numbers kWh, expose a sensor, or reuse the MP12 load scale.

The [msmart-ng Group5/7 parser](https://github.com/mill1000/midea-msmart/blob/main/msmart/device/AC/command.py#L1334) reads group 5 humidity/fan/defrost and group 7 power at full payload 10–11. The installed-family [midea-local v15.5.0 parser](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L2008) interprets group 5 humidity at sliced data byte 0 and group 7 power at sliced data byte 6, equivalent to full payload 10–11. Neither shown parser exposes the proposed group 5 counter. Offsets must not be mixed across sliced and complete bodies. A future valid Q18 capture can test the A5/C1 counter correspondence and monotonicity against the independent Zamel meter without actively polling previously rejected C1 groups.

No new response to our request for the Carrier C1 raw frames in #1118 at this check. No live changes, active queries, or deployment.

## Historical report burst following ordinary fan-speed change

In [midea_ac_lan #345](https://github.com/wuwentao/midea_ac_lan/issues/345), the reporter explicitly describes the logged operation as a fan-speed change. The unit identifies as Q18/44204, message protocol 8. Relative to the ordinary set/40 request at 11:20:47.797, the log records a C0 set response (+0.119 s), normal C0/B1/C1-44 refresh replies (+0.228/+0.343/+0.437 s), and then A0 (type 05, +0.919 s), A1 (type 04, +3.980 s), A2 (type 04, +7.175 s), A5 (type 04, +10.211 s), and A6 (type 04, +13.287 s). The consecutive notification intervals are 3.061, 3.195, 3.036, and 3.076 seconds. The C0 report indicates power on and mode 5 (fan-only in the standard AC enumeration); these notifications do not prove that the compressor was running. The simultaneous normal refresh and incomplete historical logs prevent identifying a unique causal trigger. The other Q18/44204 log in [#346](https://github.com/wuwentao/midea_ac_lan/issues/346) shows A5/A6/A2 at approximately 3-second intervals but no corresponding preceding control operation in the excerpt.

[Midea module documentation §5.3.4 and §5.4.3](https://iot.midea.com/docs/device-access-file/02_module/02_module-description/module-instructions.html) distinguishes type-04 unsolicited operating reports from type-03 query replies and describes status forwarding to LAN TCP clients. This corroborates the transport interpretation but does not guarantee emission by every Q18 variant. A passive observation window encompassing ordinary, naturally occurring state changes is more informative than repeated C1 probes. Record receive timestamps and report types if they are available from the existing authorized observer. Do not induce changes to settings merely to test this hypothesis, infer causation from timing alone, or treat captured sample order as a time series.

## Distinguishing notification acknowledgements from engineering body types

The publicly accessible [M-Smart UART protocol V2.1.14, sections 2.2.2.10, 2.2.4 and 3.1.1–3.1.2](https://midea-file.oss-cn-hangzhou.aliyuncs.com/2025/5/21/11/SEHiSJUctZtYRTyzsuhV.pdf#page=10) distinguishes the outer message type 0x04 (appliance-originated data, no acknowledgement) from 0x05 (appliance-originated data, acknowledgement required). For 0x05 the module returns an acknowledgement to the appliance after receiving a network-side acknowledgement. For both, the module does not interpret the model-specific body. The module checks the outer framing before forwarding. PDF text was retrieved; page rendering failed, so no graphical details were inferred. [Official module guide, sections 5.3.3–5.4.3](https://iot.midea.com/docs/device-access-file/02_module/02_module-description/module-instructions.html) independently corroborates the message-type distinction and local state forwarding. These are general interface specifications, not verified firmware of the fitted module.

The historic #345 burst begins with **05:A0** then 04:A1/A2/A5/A6. The A0 body here must not be confused with the outer message type A0 (appliance identity query). The documented outer message type 0xA2 concerns OTA file download; that is also distinct from a notification 04:A2 body. Likewise, an AC C1 body is not the module's outer C1 OTA command. No OTA action or service-mode change follows from these names.

Read-only source review of [midea-local v15.5.0 AC response dispatcher](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/message.py#L2239), [generic receive path](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/device.py#L688), and [AC process_message](https://github.com/midea-lan/midea-local/blob/v15.5.0/midealocal/devices/ac/__init__.py#L763) found the 05:A0 state decoder, but no dedicated outgoing application-level acknowledgement in the inspected receive/dispatch paths. The #345 excerpt contains no logged client send between 05:A0 and the following A1/A2/A5/A6. This is negative evidence limited to those paths and that excerpt. It does NOT prove that acknowledgements are absent on the appliance/module UART or in cloud communication, or that a missing LAN acknowledgement gates telemetry. No ACK injection, emulation, account/network changes, or extra device requests are warranted.

A useful discriminator for future authorized captures is the presence of 05:A0 followed by type-04 reports, rather than only 03:C0 query replies. Compare report classes and timing without equating a missing report with a missing sensor. Existing passive capture is sufficient for this observation; no library patch.
