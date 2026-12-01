# Cloud telemetry audit — 2026-12-01

## Result

The inspected vendor Lua does not provide an alternative read path for
compressor frequency, indoor/outdoor coil temperature, discharge temperature,
actual fan RPM, or defrost state. Those measurements cannot be recovered from
the short C0 state response received by the tested appliance. Adding entities
without an actual corresponding response would leave them without data.

This finding concerns the inspected protocol paths and observed cloud replies.
It does **not** prove that the appliance has no such sensors, or that every
firmware and transport will behave the same way.

## Evidence and limits

- Repository baseline: `d25cb60c4976339dd416b5eb887a7fa6e60b7433`.
- Owner-supplied diagnostic JSON: `msmart-ng 2026.11.1`, `midea-local 15.3.0`;
  initial `StateResponse` C0 with a 19-byte payload; capabilities and groups
  1, 2, 4, 5, 7 and 11 reported `no_reply`; final `state_after` also reported
  `no_reply`.
- Archived vendor Lua paste: 157,876 bytes, SHA-256
  `743166dc471f1119a51293a2797bd135b84f8ee77590d812e68a81ef8f5f998d`.
  The pasted copy ends inside the final JSON-output function, immediately after
  `local ret = encode(retTable)`. It is not a complete executable Lua file.
  The response parser (`binToModel`) and request builder (`jsonToData`),
  including the complete query branch, precede the truncation and are visible.
  This audit examines those sections statically; it does not execute the Lua.
- No fresh requests were sent to the appliance or the vendor cloud for this
  audit. Previously performed long/short group and vendor-frame tests are not
  presented as new experiments.

The vendor source, account details, device identifiers, authentication data and
raw private captures are not included in this repository. Offsets below refer
to the archived ASCII paste, include its terminal prompt, and start at zero.

## Protocol map

| Path | Inspected behaviour | Interpretation |
| --- | --- | --- |
| Basic query, `41 81 00 FF` | C0 state; Lua query body is 22 bytes including message ID and CRC | Existing state path |
| C0 indoor/outdoor | Body bytes 11 and 12; extra precision in byte 15 | Device-reported indoor/outdoor temperature |
| C0 fan field | Body byte 3; `102` is Auto in `msmart-ng` | A control level/code, not measured RPM |
| C1 group 4, `41 21 01 44` | Lua decodes `real_time_power` from bytes 16–18 as a 24-bit big-endian value | Requires an actual group response; the Lua alone does not establish scaling |
| C1 group 5, `41 21 01 45` | Lua decodes `current_humidity` from byte 4 | No defrost decoder in this Lua branch |
| B1 property query | Comfort functions, louvre angles, humidity, operating-time field, limits and settings | No mapped coil temperatures, compressor frequency or actual fan RPM |
| B5 capabilities | Function support and configuration ranges | Not a measurement report or proof that C1 service groups work |
| B0 property command | Write path | Not a diagnostic fallback |

The relevant sections start at offsets 44,161 (`binToModel`) and 73,408
(`jsonToData`). The query branch ends at offset 93,723, before the control
branch. The final JSON-output function begins at 125,680.

### Why the vendor group queries are not a new experiment

The Lua creates only two explicit C1 query names: `group_data_four` and
`group_data_five`. Each uses `41 21 01 44/45`, zero-filled remaining fields,
then a message ID and CRC. The standard `msmart-ng` group command has the same
22-byte body layout, although the message-ID selection differs. The existing
`--vendor-frames` path already implements the Lua form; `--alternative` covers
the compact library form. Repeating these as a newly discovered Lua method
would not add a different protocol path.

The generic library has decoders for C1 groups 1, 2, 5 and 7 that can expose
service measurements on other appliances. Their existence is not evidence
that the tested appliance returns those replies through the cloud.

### Misleading names to avoid

- `b5_temperature_0` through `b5_temperature_6` are capability bytes, not seven
  temperature sensors. The matching property `0x0225` also maps cooling,
  automatic-mode and heating setpoint limits.
- B1 `operating_time` (`0x0228`) is also writable. Its physical meaning and unit
  are not established here; do not label it compressor running hours.
- `high_temperature_monitor` (`0x0047`) and `rate_select` (`0x0048`) appear in
  the query builder without matching decoded outputs in this source. Their
  names do not establish temperature or power measurements.
- The `41 61 00 FF 02 00 02 …` display frame belongs to the Lua **control**
  branch. A C0 reply to it is not evidence of an alternative diagnostic read.
  A query-type header alone does not guarantee a command is read-only.

## Indoor temperature is not a verified supply-air sensor

The vendor mapping calls the field `indoor_temperature`. The generic protocol
separates indoor ambient temperature (T1) from indoor coil temperature (T2) in
its optional group-1 data. Neither the Lua nor the short C0 response identifies
the physical mounting point of this particular unit's thermistor.

Keep the field described as the device-reported indoor temperature. Do not
rename it supply-air temperature based on a high reading during heating.
Use the independent room sensor to assess comfort. Identifying the thermistor
physically requires the actual appliance model and its service documentation.
Fan mode plus this temperature is not sufficient to calculate delivered heat
or the air conditioner's COP.

## What the failed final state read changes

The previous default probe combined absent API results and missing replies
into `no_reply`. It also returned success when the first state query succeeded,
even if the final control query failed. Therefore the supplied run does not
isolate unsupported optional queries from a session or transport problem.

The diagnostic correction applies to the default run, `--state-only` and
`--transport-check`. It distinguishes the transport stages exposed by the
library, validates the expected response type and, for runs with two control
checks, marks the run inconclusive when either control check fails. It preserves
successful measurements already received and reports optional failures as
failures to obtain data, never as proof of hardware absence. These reports do
not expose credentials, API payloads or raw reply frames. The existing
`--vendor-frames` path and raw reads in `--alternative` retain their earlier
response handling.

In `midea-local 15.3.0`, `raise_for_error=True` exposes only selected cloud
errors. Other API errors and transport failures can still be reduced to
`None` by the library. Therefore `empty_api_result` identifies an empty library
result, not its underlying cause. The correction adds no requests or retries;
the library's existing internal retry policy remains in effect.

No additional group measurements have been unlocked by this reporting fix.
The appropriate next action is to retain the working state and external
energy measurements and avoid another broad capability scan without new
evidence. A future focused test should be motivated by a concrete new frame,
firmware change or captured valid response, with functioning state controls.

## Focused follow-up: a different cloud transport

The primary implementation in
[veghadam/midea-cloud-cli](https://github.com/veghadam/midea-cloud-cli/blob/4fbb015b9c2fa9445e8f0448aa242f51a02621b3/midea_cloud.py)
provides a concrete transport difference: login and transparent-send endpoints
ending in `/new`, `encryptVersion=1`, AES-CBC session key/IV derivation and
`funId=0008`. Its m0 envelope carries a message ID, timestamp and appliance-ID
bytes. These differ from this integration's existing ECB relay.

`tools/probe-cloud-new.py` isolates that difference while retaining the
installed `msmart-ng` state and group-1 frames and parser. It sends at most
C0 → C1 group 1 → C0, with 15-second gaps and no retries. A failed initial
control skips the optional group; a failed final control makes the result
inconclusive. The default global server matches the existing library's
NetHome Plus configuration. No new broad capability scan is introduced.

The reference implementation's own AC mode map and command builder are not
copied. Neither its README claims about other libraries nor the existence of
its working basic-state path proves that optional C1 telemetry is available.
The new transport and launcher initially passed offline validation. The first
owner-run live report is now available; its results are below. Production
integration code and existing device settings are untouched.

### First live `/new` result and control follow-up

The owner-run report used NetHome Plus, the global server, `msmart-ng
2026.11.1`, `aiohttp 3.14.5` and `pycryptodome 4.7.0`, with 15-second gaps:

| Step | Observed result | Request duration |
| --- | --- | --- |
| Initial C0 | Valid state, 19-byte payload | 0.570 seconds |
| Group 1 | Cloud error `3176`, no decoded reply | 9.610 seconds |
| Final C0 | Cloud error `3106` (invalid session) | 0.092 seconds |

The first state proves that the new CBC transport works for this appliance's
basic state. It did not unlock optional telemetry in this run. The failed
final control makes the group experiment inconclusive.

The concurrently running HA integration logged `3106` about 95 milliseconds
after the optional group request ended. Its client can respond to a failed
read by logging in again, subject to its reconnect cooldown. The timing is
consistent with two clients invalidating each other's sessions, but does not
prove the server's session policy. In particular, the optional `3176` preceded
that HA warning, so it must not automatically be blamed on a later reconnect.

After the separate probe had ended, three explicit HA entity refreshes
produced fresh state reports with no new Midea log errors in the observed
interval. This supports a healthy ordinary-read baseline; it does not test
the optional service group. The next comparison uses C0-only sequences and
short group-1 sequences, with valid state controls and bounded repetitions.
No additional optional measurements have yet been established.

## Primary comparison sources

- [msmart-ng command encoder and response parser](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/device/AC/command.py)
- [midea-local AC message definitions](https://github.com/midea-lan/midea-local/blob/3a44bc5c6a67e26d64690ffed3fb421830eaf336/midealocal/devices/ac/message.py)
- [Midea AC LAN supported and optional entities](https://github.com/wuwentao/midea_ac_lan/blob/main/doc/AC.md)

The AC LAN documentation explicitly describes service-diagnostic entities as
optional when an appliance does not return the corresponding group data.
