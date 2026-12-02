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
- The initial static audit sent no fresh requests to the appliance or vendor
  cloud. Later live follow-ups are recorded separately below. Earlier
  long/short group and vendor-frame tests are not presented as new experiments.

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
the optional service group. The comparison below uses C0-only sequences and
short group-1 sequences, with valid state controls and bounded repetitions.
No additional optional measurements have yet been established.

### Bounded Core follow-up: six live runs

Six runs on one appliance used the installed Core environment: `msmart-ng
2026.11.1`, `aiohttp 3.14.5` and `pycryptodome 4.6.0`. The repository baseline
for this follow-up was `2c3c327`. Each sequence was repeated twice on the same
appliance; the sample size is six runs and one appliance.

| Sequence | Runs | Elapsed time per run | Valid C0 replies | Group-1 result |
| --- | --- | --- | --- | --- |
| Short C0-only baseline | 2 | 7.198 s; 7.091 s | 6/6 | Not queried |
| Long C0-only baseline | 2 | 32.706 s; 32.723 s | 4/6; both final controls returned `3106` | Not queried |
| Short C0 → group 1 → C0 | 2 | 16.108 s; 16.112 s | 4/4 | Both returned cloud error `3176`; each group request took 9.553 s |

The total is **18 appliance queries: 14/16 valid C0 replies and 0/2 decoded
group-1 replies**. The two long baselines failed without sending any optional
group query. In the first long run, HA logged `3106` at `10:43:42.307Z`, about
29.84 seconds after its refresh and 4.82 seconds before the probe's final
`3106`. A reloaded integration creates a client with `_last_reconnect = -inf`,
so its first failed read can immediately trigger a new login despite the
normal reconnect cooldown; see the [client implementation](../custom_components/midea_cloud_control/client.py).
The repeated timing pattern is strongly consistent with interference between
the two authenticated clients. It does not establish the server's session
policy or directly prove which login invalidated a session.

The short group runs separate a second problem: both initial and final C0
controls succeeded, while group 1 returned `3176` in both runs. These group
failures therefore occurred with valid surrounding state controls and cannot
be explained solely by a failed final session check. No AC response reached
the parser for those group requests. This establishes failure to obtain the
optional data through the tested path, not absence of physical sensors or a
missing decoder as the demonstrated cause.

After every run, only the Midea integration entry was reloaded and verified
as loaded with a fresh state report. The tests sent no device-setting commands.
After the final restoration, ordinary HA reports continued advancing and the
observed post-test log window contained no new Midea errors.

### Cross-implementation comparison: eight additional live runs

Comparing a second integration only adds evidence when its actual query or
interpretation differs. The installed `msmart-ng 2026.11.1` command file is
identical to its current upstream revision `e92efc5`; upgrading that library
does not change the long group-1 query used in the six runs above.

The following four explicit read variants were installed from revision
`bfd3ef56f86c53adfd2525fc8298fea62d5c5577` and each tested twice through the
same `/new` relay, between default C0 controls. The second pass used a
different variant order. The eight trials ran on 2026-12-01 between
11:11:59 and 11:16:14 UTC (12:11:59–12:16:14 Europe/Warsaw):

| Variant | Query body, including CRC | Complete AA frame | Purpose |
| --- | --- | --- | --- |
| `state_lua` | 22 bytes, starting `41 81 00 FF` | 33 bytes | Compare the archived vendor's basic read with the 34-byte default msmart read |
| `group1_compact` | 7 bytes, `41 21 01 41 00 01 3C` | 18 bytes | Compare the compact service query with the long group-1 format |
| `group4_lua` | 22 bytes, starting `41 21 01 44` | 33 bytes | Test the vendor's power/energy group through the new relay |
| `group4_compact` | 7 bytes, `41 21 01 44 00 01 09` | 18 bytes | Compare the compact power/energy query |

| Variant | Middle-query result | Surrounding C0 controls |
| --- | --- | --- |
| `state_lua` | 2/2 successful C0, 19-byte payload; decoded values matched both controls in each trial | 4/4 successful |
| `group1_compact` | 0/2; both cloud `3176` | 4/4 successful |
| `group4_lua` | 0/2; both cloud `3176` | 4/4 successful |
| `group4_compact` | 0/2; both cloud `3176` | 4/4 successful |

The eight worker sequences made **24 diagnostic queries: 18/18 C0 successful
and 0/6 C1 successful**. These counts exclude the production integration's
setup reads and ordinary polls. Each failed C1 completed in 9.550–9.555 seconds. No `3106`
occurred in these trial reports. Every trial had a successful C0 before and
after its optional read, and the production integration was reloaded and
verified after each trial. The complete Core log window from 11:11:50 to
11:17:45 UTC contained no Midea records (both pagination pages were read).
Ordinary HA reports were still advancing at 11:19:51 UTC.

These observations distinguish the missing C1 reply from the session-loss
failure in the earlier long controls. They do not identify whether the cloud
relay, Wi-Fi module or appliance firmware withholds that reply, and do not
prove that the physical appliance lacks the corresponding sensors. No new
compressor-frequency, coil-temperature, internal-power or internal-energy
measurement was obtained. Repeating these same formats again would not
resolve that remaining uncertainty.

The compact layout is independently present in
[midea-local](https://github.com/midea-lan/midea-local/blob/3a44bc5c6a67e26d64690ffed3fb421830eaf336/midealocal/devices/ac/message.py),
[midealan, including an exact group-1 fixture](https://github.com/wuwentao/midea-lan/blob/3d968ab1351e13b3efe5974baf5b30799ad4ea06/tests/devices/ac/message_ac_test.py),
and the group-4 path in
[Homebridge Midea](https://github.com/kovapatrik/homebridge-midea-platform/blob/f081f36b33e7af963f00061c33e39baeb5385df5/src/devices/ac/MideaACMessage.ts).
The Lua variants follow the previously archived query branch and the existing
local `--vendor-frames` implementation. Compact frames were also available in
the older `--alternative` diagnostic: the new experiment combines those known
formats with the CBC relay and verified state controls, rather than claiming
that the formats have never been tried before.

For group 4, libraries disagree on BCD, binary and mixed formats and their
scaling. The archived Lua combines response bytes 16-18 into an unsigned
24-bit big-endian value without establishing physical units in that branch.
Comparison reports therefore retain raw measurement fields with unverified
units. They must not be used as watts, kWh or COP inputs without validation
against the actual device model and an independent meter.

Other inspected paths were not added to that initial comparison. ESPHome's pinned
[MideaUART power query](https://github.com/dudanov/MideaUART/blob/eeea6c3e9b4474f067054592b435be1c4e466815/include/Appliance/AirConditioner/StatusData.h)
has another padded layout and a UART-specific execution path; its success on
that interface does not prove cloud-relay support. Homebridge gates the BB
subprotocol on detection and excludes a B1 error-code tag that can affect the
display on some models. These do not justify a broad scan under a read-only
constraint. The comparison action accepts only explicitly named variants, never
arbitrary command bytes or control parameters.

### Protocol metadata and vendor capabilities: six additional live runs

Revision `5ea079b3737ab342d4084b74913b0d36bfa78732` was installed and the
three metadata variants were each tested twice on 2026-12-01 between
11:36:01 and 11:41:06 UTC (12:36:01–12:41:06 Europe/Warsaw). They kept the
same default C0 → one optional read → default C0 sequence. No appliance
setting commands were sent.

| Variant | Middle-query result | Surrounding C0 controls |
| --- | --- | --- |
| `appliance_info` | 2/2 successful A0 replies, both AA version 0, message type 160, frame length 30, body length 19 | 4/4 successful |
| `capabilities_lua_first` | 0/2; both cloud `3176` | 4/4 successful |
| `capabilities_lua_second` | 0/2; both cloud `3176` | 4/4 successful |

The six sequences made **18 diagnostic AC queries: 12 successful C0 controls,
two successful A0 metadata replies and four unsuccessful B5 queries**. The
A0 middle reads took 1.126 and 1.127 seconds; B5 failures took
9.548–9.554 seconds. No `3106` occurred. All fourteen successful responses
had AA message-version byte 0. Production setup and ordinary polls are not
included in these counts. The integration was restored and checked after
every trial, and the complete two-page Core log window from 11:35:50 to
11:41:30 UTC contained no Midea records. Ordinary reports continued advancing
at the subsequent 11:47 UTC check.

The A0 result agrees with the version already used in the tested C1 queries.
That observation does not justify scanning arbitrary version values. The
later source comparison below identifies one specific implementation that
uses version 3 for its power query and version 0 for state. B5 still
returned no capability declaration: energy enum `0x0216` remains unknown,
not zero or false. No new compressor Hz, coil-temperature, internal-power,
internal-energy or fan-RPM measurement was obtained in this phase.

The upstream
[appliance-information query](https://github.com/midea-lan/midea-local/blob/3a44bc5c6a67e26d64690ffed3fb421830eaf336/midealocal/message.py)
uses header message type `0xA0`, version byte 0 and a body of 19 zero bytes.
[Device initialization](https://github.com/midea-lan/midea-local/blob/3a44bc5c6a67e26d64690ffed3fb421830eaf336/midealocal/device.py)
reads the response's version byte before building subsequent AC queries.
Existing msmart C0 objects discard the AA header, so the recorded 19-byte
payloads cannot recover that byte. The new diagnostic retains only validated
header metadata, and the A0 result does not expose its potentially identifying
body. A version observed in a C0 response is labeled as that observation,
not automatically treated as an appliance-wide or LAN V2/V3 version.

The archived Lua's exact B5 `all_first_frame` and `all_second_frame` differ
from the previously tested msmart capability query. Their fixed AA version
byte is 3. That fact applies to those two specific query layouts and does not
justify changing C1 to version 3 or scanning version values. Lua's JSON
`version = 23` is a script constant, not a measured firmware version.

An explicitly present B5 property `0x0216` may declare energy support and
encoding. It is an enum, not simply a boolean. The source decoder interprets
values 2/3/4/5 as energy-statistics support and 2/3 as BCD. That declaration,
if returned, would help choose a later targeted query; it would not itself
be a power reading or validate the unit/scaling of a group-4 result. Missing
properties remain absent, rather than becoming false or zero by default.

The current HA model label is a static integration description, not a detected
hardware model. The saved Lua source has no measured subtype, firmware or
LAN-discovery result. Those missing metadata must not be filled from a similar
model or from the presence of a branch in a multi-model vendor script.

### Local transport: four live trials

Revision `5f91d98540c8391292af07aa66de68158d919f49` was installed and four
bounded trials were executed on 2026-12-01 between 12:14:42 and 12:17:12 UTC
(13:14:42–13:17:12 Europe/Warsaw). **The appliance answered V3 discovery,
but no local authentication or AC read was performed: the credential lookup
ended with a cloud error.**

| Trial | Observed result | Interpretation limit |
| --- | --- | --- |
| `lan_discovery` 1 | Initial cloud C0 OK; verified V3 discovery; final cloud C0 `3106` | Discovery is valid; the cloud controls are incomplete |
| `lan_discovery` 2 | Cloud C0 OK → verified V3 discovery → cloud C0 OK, 9.610 seconds | Confirms discovery with both cloud controls; does not test TCP authentication or local state reads |
| `lan_state` 1 | Cloud `3106` at `list_appliances`, 1.336 seconds | Stopped before discovery, credentials or LAN reads |
| `lan_state` 2 | Login/list and V3 discovery succeeded; first `getToken` request returned `9999`, 4.464 seconds | Stopped before the V3 handshake and all local AC queries |

Across these trials there were **six fixed UDP discovery datagrams and three
matching replies**, four diagnostic cloud C0 queries (three successful),
one credential API request, **zero authentication attempts and zero LAN AC
queries**. The worker counted 17 cloud HTTP attempts including its login,
listing and diagnostic requests. These counts exclude production-integration
setup and ordinary polling. No group-1/group-4 variant was run after the
credential failure. The reported `modelNumber` remained absent; no model was
inferred from a serial number or substituted with zero.

The first trial's `3106` coincided with a production cloud poll. The early
session failure in the next state trial coincided with user-confirmed manual
HA controls. Both are session-conflict observations, not evidence that local
telemetry is unsupported. The integration was restored and a fresh state
verified after every trial. No appliance-setting commands were sent by the
diagnostic.

The credential error is one actual observation on the selected NetHome Plus
account, not an extrapolation from an Ariston example. Its numeric code alone
does not identify the cause or establish permanent service retirement. The
current upstream [Midea AC LAN documentation](https://github.com/wuwentao/midea_ac_lan/blob/8caa460eb2c269b43b4d1ef5c11d61362a6c1498/README.md#important-notice)
separately states that NetHome Plus token retrieval is currently unavailable
even though its login option is retained. The result is consistent with that
documented limitation. The second UDP-ID encoding was not tried after the API
error; no alternate account, app, region or credential service was used.

The local physical-telemetry hypothesis therefore remains **untested**, rather
than disproved. No additional compressor-frequency, coil-temperature, power,
energy or fan-RPM measurement was obtained in this phase.

#### Scope of the installed local diagnostics

Only the selected appliance is eligible for a local connection. A small UDP
discovery exchange uses the two published Midea discovery ports, without
scanning address ranges. The diagnostic filters the target identity before
decoding identifying data, validates V2/V3 responses, rejects ambiguous
matches and discards other devices and V1/XML replies. This last distinction
matters because upstream discovery can fetch V1 information over TCP even
when automatic connection is disabled.

V3 authentication requires a matching token/key from the same selected account
and appliance. The lookup uses the documented `getToken` endpoint and at most
the two upstream UDP-ID encodings. It stops at the first valid match; API
errors and account limits are not bypassed with another account or region.
Only one handshake is allowed in a trial. Secrets remain in process memory,
and authentication failure prevents subsequent AC queries and V2 fallback.
Discovery, token retrieval, authentication and measurement are separate
observations; a failure at one stage is not reported as absence of sensors.

The measurement variants preserve C0 controls and the already reviewed
group-1/group-4 request formats. Their three AC queries use LAN throughout.
The discovery-only comparison has cloud C0 controls and is labeled accordingly.
The adapter disables automatic retries and discards queued or unsolicited
responses that cannot support the requested read. Unknown group-4 units
remain unverified. The cloud list additionally retains an actually present,
valid numeric `modelNumber`, without inferring a model from serial-number
fragments or substituting zero for missing metadata.

Primary implementation references are the pinned
[msmart discovery](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/discover.py),
[local transport](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/lan.py)
and [NetHome Plus token lookup](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/cloud.py).

### Additional source-specific cloud queries: six live trials

The next review found six explicitly defined read variants that differ from
the earlier trials. After the owner installed revision
`a9a03153c11c88bbd0b35a77fe8547cd84adfbb8`, each variant was tested exactly once
on 2026-12-01, from `12:49:05.361702` to `12:51:40.725779` UTC
(13:49:05–13:51:40 Europe/Warsaw). The order was `state_uart` →
`group1_homekit` → `group4_uart` → `group4_iobroker` → `group4_nodered` →
`capabilities_nodered`. **The UART state format worked through the cloud relay;
the other five optional reads returned cloud `3176`.**

The four-action layout was upgraded from its previous thirteen-variant
allowlist to nineteen variants. It retains the bounded worker and offline
fixture/transport tests, without a general terminal, updater or arbitrary-frame
interface.

| Variant | Exact source difference | Intended reply |
| --- | --- | --- |
| `state_uart` | MideaUART, body 23 bytes; extra `03` before ID/CRC; AA header byte 3 is length XOR appliance type | C0 state control for the UART frame style |
| `group1_homekit` | HomeKit dongle, body 21 bytes; 20 bytes before CRC, no message ID; UART XOR header | C1 group 1 |
| `group4_uart` | MideaUART, body 24 bytes; extra `04` before ID/CRC; UART XOR header | C1 group 4 |
| `group4_iobroker` | ioBroker, body 8 bytes; compact prefix plus sequence byte before CRC; message version 0 | C1 group 4 |
| `group4_nodered` | node-mideahvac, body 7 bytes; exact compact query with message version 3 | C1 group 4 |
| `capabilities_nodered` | node-mideahvac, body `B5 01 11` plus CRC; message version 3 | B5 declarations |

| Variant | Middle-query result | Surrounding default C0 controls |
| --- | --- | --- |
| `state_uart` | 1/1 successful C0, 19-byte payload, 0.572 seconds | 2/2 successful |
| `group1_homekit` | 0/1; cloud `3176` | 2/2 successful |
| `group4_uart` | 0/1; cloud `3176` | 2/2 successful |
| `group4_iobroker` | 0/1; cloud `3176` | 2/2 successful |
| `group4_nodered` | 0/1; cloud `3176` | 2/2 successful |
| `capabilities_nodered` | 0/1; cloud `3176` | 2/2 successful |

The six sequences made **18 diagnostic AC reads**: 12/12 default C0 controls
and the UART state query succeeded, giving **13/13 successful C0 reads**;
the four C1 queries and one B5 query failed. All 13 C0 responses had a
19-byte payload, AA message version 0, message type `03` and a 31-byte complete
AA frame. The five failed middle queries completed in 9.546–9.554 seconds.
No session error `3106` occurred in these trial reports. These query counts
exclude production setup reads and ordinary polling.

The production integration was reloaded and a fresh report verified after
each of the six trials: **6/6 restorations verified**. The inspected Core log
window from 12:48:00 to 12:52:00 UTC contained no Midea records; warning counts
were unchanged from their 12:15:57 UTC reference. This observation is limited
to that log window and those restoration checks, not a claim about a later
final device state.

This batch confirms compatibility of the tested UART basic-state frame with
this cloud path. It does not establish support for all UART queries. No new
physical telemetry or capability declarations were obtained. The controlled
failures do not identify whether the cloud relay, Wi-Fi module or appliance
firmware withheld the expected reply, and do not prove the absence of the
corresponding hardware sensors.

All six have AA message type `03` and use the existing selected-account
`/transparent/send/new` relay, between default C0 controls. The UART status
variant checked whether the different header/frame style could reach the
ordinary state path. Every named variant has a fixed reply family and, for
C1, a fixed group. An unsolicited C0 response cannot be counted as a
successful power or service-data read. The worker preserves raw group-4
values with unverified units and treats B5 only as capability metadata.

The MideaUART definitions are pinned to
[`StatusData.h`](https://github.com/dudanov/MideaUART/blob/eeea6c3e9b4474f067054592b435be1c4e466815/include/Appliance/AirConditioner/StatusData.h)
and [`Frame.cpp`](https://github.com/dudanov/MideaUART/blob/eeea6c3e9b4474f067054592b435be1c4e466815/src/Frame/Frame.cpp).
The HomeKit query follows
[`GroupDataQuery`](https://github.com/citi94/midea-homekit-dongle/blob/911e20f423d955fedfa0cd99a5bd89ac9f5415e1/src/main.cpp).
Those sources use the serial interface. Their inner-frame layouts are
specific evidence for these comparisons. The live result now establishes
cloud compatibility for the tested state frame; serial success alone does not
establish cloud compatibility for the service or power queries.

The ioBroker implementation is pinned to
[`refreshPowerUsage`](https://github.com/TA2k/ioBroker.midea/blob/465d738e489d1128d8ecfe327ea5461259784f04/lib/midea/devices/ac.js)
and its [packet builder](https://github.com/TA2k/ioBroker.midea/blob/465d738e489d1128d8ecfe327ea5461259784f04/lib/midea/packet.js).
It uses LAN and adds a sequence byte before the encoder adds CRC. Its fresh
counter starts at 1 and increments before use, so the first-call fixture has
sequence 2. Our transport keeps its existing bounded random query-ID policy
(1–254) for that field; tests cover both the source-first-call value and the
permitted range. The upstream test only checks part of the body, and no
validated device capture was found for this exact 19-byte frame. This variant
is therefore labeled an experimental source format.

The Node-RED wrapper depends on `node-mideahvac`; the independent evidence is
in that dependency's [command implementation](https://github.com/reneklootwijk/node-mideahvac/blob/c6c8f800bd78a19e7834b469d7d2443d5a9d4a9a/lib/ac.js)
and [complete byte fixtures](https://github.com/reneklootwijk/node-mideahvac/blob/c6c8f800bd78a19e7834b469d7d2443d5a9d4a9a/test/01_cmds.spec.js).
It explicitly uses version 0 for `getStatus()` and version 3 for
`getPowerUsage()` and the first capability query. This command-specific
evidence supports two fixed trials despite the earlier A0/C0 version-0
observations; it does not justify trying arbitrary versions. Its second B5
layout repeats the already tested Lua layout and is not added as a new query.

Other inspected integrations did not supply another compatible read path:
openHAB and Gladys use group-4 forms already represented in the existing
comparisons; `midea_auto_cloud` exposes its alternate status endpoint through
different app-account classes; an outdoor-unit telemetry project uses a
separate physical bus. None of those findings changes the selected NetHome
Plus account or supplies a cloud-readable compressor-frequency measurement.

No additional LAN token/key lookup, app/region fallback, LAN attempt,
device-setting command or broad property scan was performed in this batch.
The meaningful next evidence remains an actual matching C1/B5 reply with
working surrounding controls. New measurements must be validated before they
become production sensors or COP inputs.

### Airwell and clone review: four new reads prepared, not yet tried live

This next extension follows the completed six source-layout trials above.
It adds **four fixed query variants**, bringing the comparison list from 19
to 23 while keeping four HA shell actions. The installer uses schema 6 and
recognizes the exact previous schema-5 block for an in-place upgrade with
backup and rollback. No live result from these four variants is claimed here.

#### Airwell's own diagnostic documentation

The official [HDH service manual, Rev01, 2020-02-21](https://lh.airwell-res.com/sites/default/files/product_uploads/20AW-SERVICE%20MANUAL%20HDH-EN-20200221-Rev01.pdf#page=20)
includes AW-HDH012-N91. Section 1.17 and the table on printed pages 16–17
(PDF pages 20–21) describe local display diagnostics: FT/Fr for requested and
actual compressor frequency, T1/T2/T3/T4/Tb/TP/TH temperatures, IF/OF fans,
LA expansion-valve position, CT continuous compressor runtime and ST stop
cause. The frequency display spans 0–159 Hz. This is a family-level
pilot/display interface, not an AA/AC or NetHome API specification; the table
does not establish which fields our Wi-Fi module exposes or supply power/COP.
The [official HDH product page](https://www.airwell-pro.de/product/wandsplitgerat-monosplit-multisplit-hdh/)
also describes installer access to sensor/compressor parameters. No local
service-mode sequence or device-setting command was sent in this review.

#### New source-backed query families

| Variant | Source evidence and output | Interpretation limit |
| --- | --- | --- |
| `group3_compact` | C1 group 3, payload byte 10; `outdoor_fan_speed_raw` plus source conversion ×8 | Actual-versus-target speed and RPM scaling are unverified on this appliance |
| `group0_compact` | C1 group 0; three sets of raw days/hours/minutes/seconds | Generic operating counters; not identified as compressor runtime |
| `humidity_b1` | One B1 tag `0015`; values 1–100 reported as humidity | 0/255 are missing, 101–254 invalid; no sensor validation yet |
| `louver_vertical_b1` | One B1 tag `0009`; raw position code | No assumption that the code is an angle in degrees |

The compact group and B1 definitions are in pinned
[midea-local AC messages](https://github.com/midea-lan/midea-local/blob/3a44bc5c6a67e26d64690ffed3fb421830eaf336/midealocal/devices/ac/message.py).
The group-3 change [midea-local PR 736](https://github.com/midea-lan/midea-local/pull/736)
was tested upstream on MFAG70VB-N/MFAG70VB-W V3. Its engineer-screen comparison
supports the raw byte; the screen's set-speed label and plugin's ×8 RPM
interpretation are retained as a qualification, not resolved by assumption.
The [public B1 captures in issue 102](https://github.com/wuwentao/midea_ac_lan/issues/102)
show humidity values on other models independently of zero-valued group-4
responses. They also establish a trailing message-ID byte and payload CRC.
These captures support the narrow parser, not compatibility with this Airwell.

Each B1 query asks for one property because an unsupported property can cause
an otherwise useful multi-property response to be empty. Replies must match
the exact tag, status/length structure, one trailing message-ID and payload
integrity. Empty/missing values, nonzero device status and invalid values
remain distinguishable, with validated header metadata retained. No B0 write,
error-property scan, guessed temperature tag or new account path was added.

#### Model identification and paths that are still conditional

Bounded discovery now retains only the documented nonunique model code at
decrypted payload bytes `[17:25]` and the complete two-byte subtype at
`[57+n:59+n]`, where `n` is the SSID length. These offsets come from pinned
[midea-local discovery](https://github.com/midea-lan/midea-local/blob/0b8cb623a6c402017ffde1fbf96ba70cfb3da5e5/midealocal/discover.py).
The code requires eight ASCII alphanumeric characters; a missing or partial
subtype stays null, so absent data cannot become subtype 0. Contradictory
valid metadata from one endpoint clears both fields. The cloud `modelNumber`,
protocol model code and commercial model designation remain separate.
Full serial numbers, MACs, names, addresses and keys are not exported.
This extension uses the existing discovery read and performs no token lookup,
LAN handshake or automatic decoder activation.

[Midea LAN issue 318](https://github.com/wuwentao/midea-lan/issues/318)
and [PR 319](https://github.com/wuwentao/midea-lan/pull/319) document passive
A5 notifications for protocol model `00000Q1A`, subtype 0, with candidate
compressor frequency, outdoor input power and coil temperatures. That change
adds a model-gated notification decoder, not a query or a NetHome subscription.
Its energy cross-check integrates the same reported power; it is not an
independent electricity-meter validation. Our appliance's corresponding
protocol model/subtype have not yet been obtained. No A5 query was invented,
and no type-04 notification was repurposed as a command.

The clone survey also distinguishes physical interfaces from cloud queries:

- [MRCOOL, Senville and Pioneer outdoor telemetry](https://github.com/fmck3516/midea-telemetry-esphome/blob/dd298b68bf1e74b0a58b815a1b296ee3a3bca8e7/README.md)
  uses a separate TEST-port clock/data bus, not the AA/AC Wi-Fi transport;
  those captures do not establish Airwell HDH port compatibility.
- [LinzN's Midea integration](https://github.com/LinzN/midea-ac/blob/adba8e9cde62152ea5895b239b06640ec6ca38bd/src/main/java/de/mirranet/midea/ac/protocol/AcMessages.java)
  uses the already known C1 group layouts; the additional brands do not yield
  a different wire-level service query.
- [ashevchuk's iCheck client](https://github.com/ashevchuk/midea-ac/blob/b7323d1d8cbdc18de4e2a667bcd2d454c94045da/ac-check.pl)
  uses another app/host family and includes an active-check operation. It is
  not demonstrated as a numeric telemetry read for our selected NetHome Plus
  session, so it was not invoked or ported.

The next live evidence will be one bounded sequence per new query plus a
discovery-only metadata read after installing this revision. A valid reply
will need validation before it can become a production sensor or an input
to heating-efficiency calculations. The prior NetHome token failure is not
retried, and the known failed queries are not rerun without new evidence.

## Primary comparison sources

- [msmart-ng command encoder and response parser](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/device/AC/command.py)
- [midea-local AC message definitions](https://github.com/midea-lan/midea-local/blob/3a44bc5c6a67e26d64690ffed3fb421830eaf336/midealocal/devices/ac/message.py)
- [Midea AC LAN supported and optional entities](https://github.com/wuwentao/midea_ac_lan/blob/main/doc/AC.md)

The AC LAN documentation explicitly describes service-diagnostic entities as
optional when an appliance does not return the corresponding group data.

## NetHome Plus local control: independent Homebridge implementation (2026-12-02)

[mgcrea/homebridge-midea-nethome](https://github.com/mgcrea/homebridge-midea-nethome) and its [protocol notes](https://github.com/mgcrea/homebridge-midea-nethome/blob/main/docs/protocol.md) describe captures from official iOS NetHome Plus 5.42.1 and working V3 local control on six other AC units, model 44204, using the standard LAN token exchange. This repository's last push was 2026-09-01. It is not proof of working token issuance in December, nor of Q18/0 engineering telemetry; its energy decoder is explicitly unimplemented. It also notes registration-dependent restrictions on token issuance.

A useful new difference is that the third-party NetHome Plus profile uses appId=1017 with src=17, whereas our experimental /new client uses src=1017. Its legacy login includes iampwd, and its documented captured account uses a regional production host. The original captured iOS registration differs from the public profile; the plugin uses its own standard published NetHome Plus client configuration. These observations warrant offline comparison with official app initialization and the existing legitimate account flow, not alternate identities, credential extraction, or repeated token API calls after a provider rejection. This project's getToken fields udpid and applianceCodes are already covered by our prior implementation. Both UDP-ID byte orders are known; no LAN handshake has been achieved on the selected Q18.

The current HA token-cache audit found no matching cache in the searched live configuration. Backup archives were not investigated. Existing account binding remains unchanged. No new cloud calls or device writes occurred in this research step.

## Local backup inventory result (2026-12-02)

Operator ran commit cfd792df321144424816adb9cdbba1c2026c7036. Found 81 local archives across two accessible directories. Of 12 sampled archives, 11 had no nested config archive recognized by the scanner and one was inspected; zero matching cache paths or midea-devices.json inventories were identified. Six archives exceeded the size limit and 63 eligible archives were not sampled. This is not an exhaustive negative result. No credentials were read, no archive restored, no remote backup storage checked, and no cloud/LAN requests were sent. The scanner recognizes nested homeassistant.tar.gz/homeassistant.tar, so direct configuration archives were not assessed by this result. Further backup inventory has low expected value absent evidence of a previously successful local V3 integration for this specific appliance.

The APK LAN routing audit (46834856023) identified LAN discovery and provisioning-related isLanOnline calls but did not establish an independent local authorization path for normal AC control. Do not equate method-name matches with working local access. The remaining useful software-only evidence would be actual offline read behavior in the already paired official app, or independently confirmed changes to supported token issuance. No new internal measurements were obtained.

## Upstream review 2026-12-02 — official app and Java client

The [Home Assistant issue #180429](https://github.com/home-assistant/core/issues/180429) includes a November 6 report that official NetHome Plus Android also encounters the token endpoint error and ignores it. A December 1 Carrier XPower report confirms the continuing setup issue. These are independent user observations, not a vendor statement or a capture from our Airwell. The latest [midea-local v15.4.0](https://github.com/midea-lan/midea-local/releases/tag/v15.4.0), published December 1, contains unrelated changes, not a NetHome Plus token fix.

Reviewed [LinzN/midea-ac](https://github.com/LinzN/midea-ac), a newer Java LAN client (last push November 17), including its KeyResolver and MideaAirCloud. It supports engineering telemetry if the device returns it, but V3 still relies on obtaining valid local authorization. Its fallback corresponds to the existing public default-key method; this is not evidence that the selected Q18 accepts it. Another Q18 subtype 5120 explicitly rejected methods 1/2/99 in [HA #181116](https://github.com/home-assistant/core/issues/181116). Do not report the Java port or its MQTT bridge as a fix for NetHome Plus authentication. No newly established authorization path, active device test, or configuration change.

## Method 99 live result (2026-12-02)

Operator ran commit 87f73db57882c15b7dc58ea8e3f031815c52159b. Two UDP discovery datagrams produced one matching V3 response for protocol model 00000Q18, subtype 0; advertised IP matched and metadata did not conflict. The single method 99 authentication attempt returned lan_authentication_failed. Zero cloud requests, zero appliance-setting writes and zero AC reads were attempted. The adapter deliberately reports a generic authentication failure, so this observation does not identify the precise handshake failure or prove that the appliance explicitly rejected the candidate. No new telemetry was obtained.

Do not repeat method 99 or unchanged NetHome Plus token acquisition without materially new evidence. Next useful evidence is an actual working authorization path reported by an owner of the same Q18 subtype/firmware, or a supported vendor restoration of token issuance. Preserve the existing working cloud integration and pairing.

## SmartHome pairing error 114011 (2026-12-02)

The owner reported on November 24 that the phone joined the Airwell AP, but SmartHome pairing stopped at error 114011; NetHome Plus subsequently discovered and controlled the same appliance. A separate [Chinese Midea user report](https://tieba.baidu.com/hottopic/browse/hottopic?topic_id=1145102) describes the exact same error after joining an older AC's hotspot and entering home Wi-Fi details; changing routers did not fix it. This is a comparable symptom, not an official interpretation of the numeric code. SmartHome's supported-brand list on [Google Play](https://play.google.com/store/apps/details?id=com.midea.ai.overseas&hl=pl) does not explicitly mention Airwell, which is not proof of model incompatibility.

Next offline experiment: look for the specific error mapping in the publicly distributed SmartHome Android build, without executing the APK, collecting credentials or re-pairing the device. Archive SHA-256 for version 3.21.0 is published by [APKPure](https://apkpure.net/tr/msmarthome/com.midea.ai.overseas). Preserve the currently working NetHome Plus pairing.

### Exact 114011 configuration entry

The verified SmartHome 3.21.0 archive contains exactly one reference to 114011 in `assets/error_conf_list.json`. [Initial scan](https://github.com/petec999/midea-cloud-control/actions/runs/46847722897) and [exact record extraction](https://github.com/petec999/midea-cloud-control/actions/runs/46848484698) both succeeded. The entry is `{"desc":"7","list":"14,12"}`. These are references to descriptions/troubleshooting items, not yet an interpretation of the underlying error. A [dictionary lookup](https://github.com/petec999/midea-cloud-control/actions/runs/46848587752) has been submitted to resolve them. No pairing or device commands performed.

### Resolved 114011 localized description (2026-12-02)

[Resource-resolution audit](https://github.com/petec999/midea-cloud-control/actions/runs/46848924580) completed successfully. The verified SmartHome 3.21.0 Android package contains `netconfig_fail_description7` ("The phone failed to connect to device."), `netconfig_fail_guideline12` (disable automatic WLAN joining or equivalent), and `netconfig_fail_guideline14` (keep the phone close to the device), matching the earlier error configuration references desc=7 and list=14,12. Polish resources give the same meaning. The asset consumer was not recovered, so this is a strongly supported localized UI mapping, not a confirmed internal failure stage or proof of hardware compatibility. Guideline 7 (home Wi-Fi/password) is not one of the two referenced guidelines. The symptom warrants checking automatic network switching and phone-side Wi-Fi behavior, rather than assuming backend rejection or re-pairing immediately. No device or account changes made.

### AP provisioning comparison and independent Bluetooth implementation

[Comparison run 46849463747](https://github.com/petec999/midea-cloud-control/actions/runs/46849463747) completed. The verified NetHome Plus APK declares target SDK 34 (min 21); SmartHome 3.21.0 declares target SDK 36 (min 28) and NEARBY_WIFI_DEVICES, in addition to the shared Wi-Fi/network and Bluetooth permissions. NetHome's decoded provisioning classes contain WifiNetworkSpecifier, requestNetwork, bindProcessToNetwork and UDP socket operations. The SmartHome scan returned zero matched Java networking APIs anywhere, indicating inadequate coverage of the relevant executable code, not that SmartHome lacks those APIs or uses a proven different wire protocol. Do not infer incompatibility from this result. [Android documentation](https://developer.android.com/privacy-and-security/local-network-permission) confirms Android 16 local-network restrictions are opt-in, unlike mandatory enforcement for apps targeting Android 17.

Reviewed [fiam/home-assistant-midea-connect](https://github.com/fiam/home-assistant-midea-connect), including bluetooth_discovery.py, bluetooth_provision.py and both provider-specific binding clients. It implements a genuinely different Bluetooth onboarding path, with an explicit Wi-Fi setup and vendor-account binding stage, followed by ordinary V3 credential acquisition. It does not derive local V3 credentials offline or guarantee cross-app migration. The existing HA connector returned no configured Bluetooth/Bluetooth-adapter/ESPHome entries; this is not proof that the HA host or Airwell lacks BLE hardware. Do not install the fork, change pairing or initiate Bluetooth provisioning without establishing support and rollback. Preserve existing NetHome operation. No new measurements.

### Legacy SmartHome DEX comparison and official SDK reference

[Legacy/current comparison 46850102908](https://github.com/petec999/midea-cloud-control/actions/runs/46850102908) completed successfully. Both verified archives (3.6.0 and 3.21.0) expose only three class definitions in their large primary DEX files and no selected Android network API references; the legacy JADX scan yielded five Java files and zero provisioning classes. This strongly suggests protected or packed executable code, not absence of network APIs. Independent [PortaSplit research, 2026-05-30](https://maxammann.org/posts/2026/05/notes-midea-portasplit/) also reports protection limiting ordinary SmartHome Java static analysis. Stop downloading additional versions solely to repeat the same scan.

The vendor's public [Midea Android SDK](https://github.com/midea-sdk-org/android-sdk) documents AP and MSC onboarding, separate configuration stages, and resumable failures. Its [published error constants](https://github.com/midea-sdk-org/android-sdk/blob/master/doc/javadoc_di/constant-values.html) distinguish AP association failure/timeout (13056/13058) from configuration transmission failure/timeout (14592/14594) and device disconnection (14596). The older SDK does not list 114011. These codes cannot be mapped one-to-one onto the current SmartHome UI error. This is a useful documented distinction, but it does not establish a working alternative Airwell onboarding or LAN authorization method.

Current boundary: the already paired Airwell remains accessible by cloud C0 and discoverable via LAN V3; actual local authentication is unresolved. Do not retry method 99, the same getToken request or the HTTP 504 diagnostics. No new internal measurements. Preserve existing Wi-Fi configuration and account ownership.

## Independent NetHome Connect account-client comparison (2026-12-02)

Reviewed the published [Midea Connect NetHome account client](https://github.com/fiam/home-assistant-midea-connect/blob/e3ad37662a51ec2b0d95a95c1164c14b8eab7d21/custom_components/midea_connect/nethome_account.py) and its [credential acquisition flow](https://github.com/fiam/home-assistant-midea-connect/blob/e3ad37662a51ec2b0d95a95c1164c14b8eab7d21/custom_components/midea_connect/account_device.py). The source was published after the August NetHome token incident. It documents Android 5.44.0's NetHome Plus client profile (1108, src 17), its login flow, account-provided production regionDomain and a smaller getToken form. Unlike the prior generic 1017 /new trial, its token request omits appId and applianceCodes. No evidence that this implementation currently returns a working Q18 token has been established; the source's tests use fictional identities.

Added tools/probe-nethome-connect.py (4db0945f) and tests/test_probe_nethome_connect.py (9551644f). The one-shot opt-in probe verifies the upstream Git blob before executing its reviewed account client, limits outbound requests to the two login endpoints and one token request on known production hosts, and only targets the existing NetHome HA entry and matching Q18/0 discovery. It does not create accounts, rebind devices, change HA, or print credentials. The account membership scope is the existing HA configuration and matching local discovery, not a fresh cloud device listing. If a valid token is returned and local authentication succeeds, it performs C0, C1 group 1 and C0; any rejection stops the trial, with no alternate credential source or automatic retry.

The separate [Midea developer cloud-to-cloud v3 API](https://iot.midea.com/docs/control-midea-cloud-devices/cloud-2-cloud-v3-api.html), tracked in [midea-local #685](https://github.com/midea-lan/midea-local/issues/685), requires registered developer credentials and OAuth user authorization; its property model is not a drop-in replacement for the existing NetHome session. No live call to that API was attempted. No new internal measurements or confirmed token issuance yet.

### C1 decoder and BB applicability check (2026-12-02)

Compared the pinned [msmart Group1Response](https://github.com/mill1000/midea-msmart/blob/e92efc5166d3bdaad43993cf63828a272dd65616/msmart/device/AC/command.py) with [midea-local v15.4.0 XC141MessageBody](https://github.com/midea-lan/midea-local/blob/v15.4.0/midealocal/devices/ac/message.py). The group-1 offsets agree after accounting for the four-byte C1 group header: actual/target compressor frequency, current/voltage, T1/T2/T3/T4 and discharge temperature. The existing diagnostic decoder is therefore suitable for a first validated C1 reply. Source agreement is not a measurement validation for Q18/0.

The newer upstream BB/30 decoder also exposes compressor frequency, but [model capability selection](https://github.com/midea-lan/midea-local/blob/v15.4.0/midealocal/devices/ac/__init__.py) enables that protocol explicitly for a different verified model/subtype, with runtime detection as a separate path. There is no Q18/0 BB model entry, and the selected Q18 has returned C0 rather than BB. Do not send speculative BB queries or interpret another model's data as measurements. The immediate remaining experimental milestone is the already implemented independent NetHome Connect authorization comparison; its synthetic tests passed (46851800626), but no live result is documented. Avoid duplicating the probe or initiating another unrelated APK audit.

### NetHome Connect live result (2026-12-02)

Operator ran the one-shot probe from commit 8210a12a4e6249addce811d9d8e423e8e5afe020, using the pinned independent NetHome Connect client. The selected Q18/0 produced one matching V3 discovery response; no metadata conflict or advertised-address mismatch. Login succeeded but token acquisition returned AccountError, cloud error 9999. Three cloud requests attempted (two login requests and one token request), zero local authentication attempts, zero AC reads and zero device-setting writes.

The independent client profile 1108/src 17 and reduced token request form did not resolve the failure observed with the earlier 1017 profile. This is a negative result for the existing paired account, not proof that all Midea authorization services or Q18 hardware are incapable of LAN control. Do not retry these equivalent token requests or the failed method 99 and app2base experiments absent materially new evidence. No new internal measurements; retain working NetHome Plus cloud control and pairing.
