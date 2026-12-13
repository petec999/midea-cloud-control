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
