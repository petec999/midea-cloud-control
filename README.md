# Midea Cloud Control

Home Assistant integration for Midea-protocol air conditioners that **cannot be
controlled locally** because Midea retired the token service.

Works with **Ariston Clima**, **NetHome Plus**, and **Midea Air** accounts.

## Why this exists

Every existing Home Assistant integration for these units (`midea_ac_lan`,
`midea-ac-py`, and friends) controls the appliance **locally** over TCP 6444.
That requires a per-device `token` and `key`, which are only obtainable from
Midea's cloud endpoint:

```
POST /v1/iot/secure/getToken  →  {"msg":"system error","errorCode":9999}
```

**The endpoint returned errors during development.** Appliances onboarded before the
shutdown keep working, because their token was already stored. Newly onboarded appliances may lack retrievable local credentials even though the vendor app still works.

This integration takes a different route. The legacy endpoint

```
POST /v1/appliance/transparent/send
```

worked during development. It relays a raw Midea protocol frame to the appliance *through
the cloud*, and needs **no token and no key** — only a normal app login. That is
the same path the vendor app uses, which is why the app keeps working when
Home Assistant cannot connect.

## Trade-offs

This is cloud control. Be clear-eyed about what that means:

- Requires internet access and Midea's servers being up.
- State is **polled** (30 s default), not pushed.
- ~1 s round trip per command, versus near-instant local control.
- Midea is retiring these APIs progressively; `transparent/send` could follow
  `getToken`.

If you can run [ESPHome's Midea component](https://esphome.io/components/climate/midea.html)
on a replacement Wi-Fi dongle, **do that instead** — it is fully local, faster,
and depends on nothing external. This integration is for people who can't or
won't swap hardware.

## Installation

**HACS** — add this repository as a custom repository (type: Integration),
download, restart Home Assistant.

**Manual** — copy `custom_components/midea_cloud_control` into your
`/config/custom_components/` directory and restart.

Then: **Settings → Devices & Services → Add Integration → Midea Cloud Control**.
Enter the email and password of the app your appliance is registered in, pick
the matching app from the dropdown, then select your appliance.

> The app selector matters. Picking the wrong one fails with a vague error,
> because the clouds have separate user databases.

## Features

| | |
|---|---|
| HVAC modes | off, auto, cool, dry, heat, fan only |
| Target temperature | 17–30 °C, 0.5 °C steps |
| Current temperature | indoor sensor |
| Fan | silent, low, medium, high, max, auto |
| Swing | off, horizontal, vertical, both |
| Attributes | outdoor temperature, eco, turbo, sleep, filter alert, error code |

## Current fork: 0.2.1

The main branch contains version 0.2.1. Compatibility varies by appliance and is not universally hardware-validated. Existing climate
entity IDs and configuration entries are retained. New read-only entities:
indoor/outdoor temperature, filter alert and numeric error code. No extra
cloud requests are needed for these sensors.

Optional ECO, Turbo, Sleep and Display switches are disabled by default in
the entity registry. Enable individually only on appliances you own and
can test. ECO activation is restricted to cooling. Commands are checked
against subsequent state readback; display uses a conditional toggle and
is never automatically repeated. The basic state response does not prove
that these commands are supported by every device.

Polling is configurable per appliance (30–300 seconds). Reads may reconnect
once after a failure, with a 120-second reconnect cooldown. The client does not
retry write transactions; the underlying cloud library may retry individual
HTTP requests. The read/merge/write transaction is serialized per
client, not across independent installations or the vendor app.

Advanced compressor, energy and defrost requests returned no reply on the
tested cloud-connected appliance; these are not enabled in this build.

The [vendor Lua and cloud telemetry audit](docs/telemetry-audit.md) records
which paths were actually inspected and tested. A failed final basic-state
check makes a diagnostic run inconclusive; it is not proof that an appliance
lacks the optional measurements.

### Offline regression tests

```bash
git clone https://github.com/petec999/midea-cloud-control.git
cd midea-cloud-control
python -m unittest discover -s tests -v
```

Run with the project's Python environment and dependencies installed. Tests
mock cloud requests and exercise the real installed command encoder. These
are client tests, not a substitute for a Home Assistant or hardware test.

## Command-line probe

Useful for confirming your account and appliance work before touching Home
Assistant:

```bash
python tools/probe.py list  --user EMAIL --password PW
python tools/probe.py state --user EMAIL --password PW --id APPLIANCE_ID
python tools/probe.py set   --user EMAIL --password PW --id APPLIANCE_ID --temp 22
```

Do not commit credentials, access tokens, appliance identifiers or captured authentication responses. Command-line passwords can be visible in shell history and process listings; use a dedicated test environment and avoid sharing command output containing secrets.

## Extended diagnostic probe (read-only by default, experimental)

Use the probe to discover what the appliance and its cloud relay actually support.
The default run only sends reads and omits credentials and raw reply frames from
its JSON report. Existing write-test flags are opt-in. Run from a local Linux
terminal with Python 3.10+:

```bash
git clone https://github.com/petec999/midea-cloud-control.git
cd midea-cloud-control
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -U midea-local msmart-ng pycryptodome aiohttp
python tools/probe-all.py --cloud "Ariston Clima" > midea-report.json
```

The script prompts for credentials interactively; choose the correct cloud
(Ariston Clima, NetHome Plus or Midea Air). A single appliance is selected
automatically; for multiple appliances choose its number. Prompts and progress go to the terminal (standard error); standard output
contains the JSON report.

It queries state, capabilities, then groups 1, 2, 4, 5, 7 and 11 sequentially
with a two-second delay and bounded timeouts. Unsupported library classes,
unexpected responses and failed optional requests are recorded independently.
Group 4 reports both energy encodings; neither should be assumed correct until
compared with a known meter. A successful response is not proof every field is
valid; zero and null have different meanings. A failed query does not prove
the hardware lacks that capability. Do not run this continuously.

The default run and `--transport-check` require both initial and final basic
state checks to succeed. Otherwise the report is `inconclusive` and the script
exits with code 2, while preserving any measurements it did receive. Exit code 0
means the state controls passed; optional group queries can still have failed.
`--state-only` requires an actual state response. The updated diagnostic paths
distinguish empty API results, missing replies, exposed cloud errors, timeouts,
decoding errors and unexpected response types. The cloud library can still
hide some underlying errors behind an empty result, so `empty_api_result` does
not establish the cause. See the [audit](docs/telemetry-audit.md) for the scope
and remaining limits.

The probe is experimental; cloud/device compatibility must be confirmed on
real hardware. It does not install or change the Home Assistant integration.

### Focused `/new` cloud transport test

`tools/probe-cloud-new.py` tests a separate cloud transport: `/v1/user/login/new`
and `/v1/appliance/transparent/send/new`, AES-CBC session encryption and the
`funId=0008` m0 envelope. It uses the same `msmart-ng` state and group-1 command
encoders as the existing diagnostic. This is a transport experiment, not a
claim that extra measurements are supported by the appliance.

The probe makes at most three device queries, separated by 15 seconds by
default: **basic state → group 1 → basic state**. If the first state fails,
it skips group 1 and attempts only the final state control. It has no write
commands, capability scan, automatic retry or fallback to another region.
The default server is the same global host used by the existing NetHome Plus
and Midea Air integration. A successful final control is required for a
completed result; a failed optional group never proves hardware absence.

From an existing checkout, with diagnostic dependencies installed:

```bash
python tools/probe-cloud-new.py --cloud "NetHome Plus" --device "APPLIANCE_NAME"
```

It prompts for the account and hides password entry. In the Home Assistant
terminal it can instead read the selected integration's saved credentials
locally, without printing them or passing them as command-line arguments:

```bash
python tools/probe-cloud-new.py --ha-config /config --device "APPLIANCE_NAME"
```

The dedicated launcher prepares an isolated Python environment and downloads
only the diagnostic files at an explicit immutable commit:

```bash
python3 tools/run-cloud-new-probe.py --revision FULL_COMMIT_SHA --device "APPLIANCE_NAME"
```

Replace `FULL_COMMIT_SHA` with the full commit hash containing the diagnostic
and `APPLIANCE_NAME` with the exact configured name. On the owner's configured
installation the launcher defaults to `Jaśminowa`. Repeated invocation does
not clone over `/tmp/midea-probe`. It saves a private sanitized JSON report in
`/config/midea-diagnostics/reports/`; dependencies remain separate from Home
Assistant. The config entry is only read, and no integration reload is needed.

When run inside an HA add-on with `SUPERVISOR_TOKEN` and Home Assistant API
access, the launcher also publishes its validated result to
`sensor.midea_cloud_probe`. The full report is in the `report` attribute, so
an assistant can read it through HA without filesystem access or copying JSON
from the terminal. This is a diagnostic state created through the HA REST API;
it is not a permanent integration entity and may disappear after a Core restart.
The private report file remains available. A publication failure is reported
without losing that file or rerunning the device queries.

To publish the latest already saved report without repeating the cloud test:

```bash
python3 tools/cloud_report_publication.py --ha-config /config
```

Only the selected sanitized report is sent to the fixed local Supervisor
endpoint. Credentials stay in the local process. This does not alter
`allowlist_external_dirs` or install a general-purpose shell action.

Exit code **0** means both state controls passed; check the group-1 result
separately. Exit code **2** means the test is inconclusive, including a login or
config-entry failure. Launcher preparation failure exits **1**.
Reports omit account details, device identifiers,
tokens and raw frames. These scripts have offline regression coverage; a real
account/device result is still required before enabling additional telemetry.

Protocol reference: [midea-cloud-cli at the audited revision](https://github.com/veghadam/midea-cloud-cli/blob/4fbb015b9c2fa9445e8f0448aa242f51a02621b3/midea_cloud.py).
The derived transport includes the original MIT notice. Its AC command builder
and mode mapping are not used.

### Assistant-triggered, bounded read tests in Home Assistant

For installations where the assistant can call HA actions but cannot execute
terminal commands, `tools/install-ha-probe-actions.py` adds three fixed
`shell_command` actions and one comparison action with twenty-three fixed
read variants. Run the installer from the HA terminal using the full revision
containing the worker. Running a newer pinned revision upgrades an unchanged
managed installation, including the original three-action layout and the
earlier four-action comparison layouts:

```bash
python3 tools/install-ha-probe-actions.py --revision FULL_COMMIT_SHA
```

The installer preserves existing shell commands, creates private backups,
checks HA configuration and reloads the shell-command integration. The worker
uses the Python and libraries inside **Home Assistant Core**, not the terminal
add-on's virtual environment. Its files are kept in
`/config/midea-diagnostics/core-actions/`.

Referenced empty YAML maps and lists (`{}` and `[]`), such as the default
script and scene files, are accepted during the include scan. A missing
directory include contributes no files, matching HA's empty-directory
behavior. If a layout is unsupported, the installer reports the relative
file, line where available and a fixed reason code without printing
configuration values.

| Action | Device reads | Gap |
| --- | --- | --- |
| `shell_command.midea_cloud_probe_baseline_short` | C0 → C0 → C0 | 2 seconds |
| `shell_command.midea_cloud_probe_baseline_long` | C0 → C0 → C0 | 15 seconds |
| `shell_command.midea_cloud_probe_group1` | C0 → group 1 → C0 | 2 seconds |

The comparison action accepts one named `variant`:

```yaml
action: shell_command.midea_cloud_probe_compare
data:
  variant: group1_compact
```

| Variant | Middle read, between two default C0 controls |
| --- | --- |
| `state_lua` | The archived vendor Lua's basic-state query |
| `group1_compact` | The compact service-group query used by midea-local/midealan |
| `group4_lua` | The vendor Lua's power/energy group query |
| `group4_compact` | The compact power/energy group query used by midea-local/Homebridge |
| `appliance_info` | The upstream appliance-information query; retains only validated AA header metadata |
| `capabilities_lua_first` | The vendor Lua's exact first capability query |
| `capabilities_lua_second` | The vendor Lua's exact second capability query |
| `state_uart` | MideaUART's basic-state frame, including its length/type XOR header byte |
| `group1_homekit` | HomeKit dongle's service-group query, with 20 pre-CRC bytes and no message ID |
| `group4_uart` | MideaUART's 24-byte power-query body and XOR header byte |
| `group4_iobroker` | ioBroker's compact power-query body with an extra sequence byte; experimental source format |
| `group4_nodered` | node-mideahvac's exact compact power query using message version 3 |
| `capabilities_nodered` | node-mideahvac's first capability query, `B5 01 11`, using message version 3 |
| `group0_compact` | Three raw operating-time counters from C1 group 0; their scope is not validated compressor runtime |
| `group3_compact` | Outdoor-fan byte from C1 group 3, with a separately labeled, unverified source-derived RPM value |
| `humidity_b1` | Only B1 property `0015`, reported as humidity when its one-byte value is 1–100 |
| `louver_vertical_b1` | Only B1 property `0009`, retained as a raw position code without assumed angle units |
| `lan_discovery` | Bounded local discovery, including optional nonunique protocol model code/subtype, between cloud C0 controls |
| `lan_state` | Three basic-state reads over a verified local connection |
| `lan_group1` | The long service-group query, between local C0 controls |
| `lan_group1_compact` | The compact service-group query, between local C0 controls |
| `lan_group4_lua` | The vendor power/energy query, between local C0 controls |
| `lan_group4_compact` | The compact power/energy query, between local C0 controls |

These are separate short trials with 2-second gaps. Group-4 results retain raw
measurement values with unverified units; they are not validated watts, kWh or
COP inputs. Appliance information and capability declarations are metadata,
not measurements. The two fixed Lua capability frames use the version byte
found in those exact frames; this does not change the version of C0 or C1
queries in other variants. The Node-RED dependency explicitly uses version 3
for its power and capability queries and version 0 for ordinary state reads;
these two fixed source formats are not a version scan. A reported
energy-capability enum is preserved as a declaration,
without claiming that a power or energy measurement has been obtained.
See the [audit](docs/telemetry-audit.md) for completed live cloud comparisons
and LAN discovery trials. The selected appliance answered V3 discovery, but
the tested NetHome Plus credential request failed before local authentication;
no local AC measurements have yet been obtained.

The four group-0/group-3/B1 variants are **implemented and tested offline but
not yet run on the selected appliance**. Each has one fixed read and the same
two C0 controls. A valid B1 reply with no value, a device status, a humidity
sentinel or an out-of-range value is reported separately from a successful
measurement. Payload integrity and exact family/group/tag checks are required.
No B0 setter, arbitrary property list or device-control operation is exposed.
These additions need the pinned installer to upgrade the previous
nineteen-variant managed block; the number of shell actions remains four.

The six UART/HomeKit/ioBroker/Node-RED comparison variants were each tested
once after revision `a9a03153c11c88bbd0b35a77fe8547cd84adfbb8` was installed.
The trials ran on 2026-12-01 at 12:49:05–12:51:40 UTC
(13:49:05–13:51:40 Europe/Warsaw). **The UART state query succeeded**, returning
the existing C0 state with a 19-byte payload in 0.572 seconds. The other five
middle queries returned cloud `3176`; all 12 surrounding default C0 controls
succeeded, with no `3106` in the six trial reports. The integration was restored
and a fresh report verified after every trial.

This establishes cloud compatibility for the tested UART state format only.
No additional physical telemetry or capability declarations were obtained.
The five failures do not identify which layer withheld a reply or prove that
the appliance lacks the corresponding sensors. The [audit](docs/telemetry-audit.md)
records the counts, timings and bounded log observation. Updating the worker
requires rerunning the pinned installer from the HA terminal; existing actions
cannot download or execute arbitrary replacement code.

Local discovery sends one standard discovery datagram to each of the two
documented UDP ports and listens briefly. It does not scan address ranges.
Only a V2/V3 reply matching the selected appliance ID is considered; other
devices and V1/XML replies are discarded without authentication or TCP reads.
Discovery success alone is not a successful appliance-state read.
The model fields are `protocol_model_code` (the documented eight-character,
nonunique SN8 code) and `protocol_subtype`; they are distinct from the cloud's
numeric `modelNumber` and the commercial model name. Missing or truncated
fields remain null. Conflicting valid metadata from the same endpoint clears
both fields and sets `model_metadata_conflict`. The full serial, MAC, SSID,
address and credentials are not exported. The extended metadata has not yet
been read from the selected appliance and does not enable any model-specific
decoder automatically. Discovery alone performs no token lookup or handshake.

The LAN measurement variants verify the target, then perform their controls
and optional read over the local connection. A V3 target requires a matching
token/key from the same selected account and appliance; the two documented
UDP-ID encodings are bounded, and the first valid matching pair ends the
lookup. One authentication attempt is permitted. Credentials remain in
memory, are never printed or written to disk, and an authentication failure
ends the trial without falling back to V2 or another account. V2 uses its own
local transport without a V3 token. Model metadata, discovery, cloud requests,
authentication and AC reads are reported separately.

No action accepts command text or device-control arguments. The comparison
template and worker both restrict the variant to this fixed list. They return a
sanitized JSON report in `stdout`, with the usual `stderr` and `returncode`
fields supplied by HA. Execution is bounded to 50 seconds, below HA's
60-second shell-command limit; concurrent workers are rejected. The worker
checks its actual installed libraries and the selected local config entry
before it logs in. It does not change appliance settings.

The long control is useful for detecting failures that occur even without a
service-group request. For short trials, first establish a fresh production
session with a Midea config-entry reload and verify its initial state, then
start the probe promptly. A separate diagnostic login may
invalidate the production cloud session. The operator should restore the
Midea config entry's runtime connection after each trial and verify a fresh
read; changing polling preferences is unnecessary. Only trials with valid
state controls can support a conclusion about that particular optional read
path. Do not interpret invalid-session errors as absence of device sensors.

## Upstream contributions

The fork's focused proposals remain open in the original repository: [#2 optional state fields](https://github.com/AndreiVasile96/midea-cloud-control/pull/2), [#4 cloud reliability](https://github.com/AndreiVasile96/midea-cloud-control/pull/4), [#5 read-only entities](https://github.com/AndreiVasile96/midea-cloud-control/pull/5) and [#6 Turbo/Sleep](https://github.com/AndreiVasile96/midea-cloud-control/pull/6). These branches remain separate; no claim of upstream acceptance.

The companion dashboard exposes Turbo and Sleep only on the tested installation; ECO/LED are omitted there. Optional switches remain model-dependent.

## Related project

[Home IoT Telemetry](https://github.com/petec999/home-iot-telemetry) provides complementary Home Assistant dashboard diagnostics.

## Protocol notes

For anyone extending this. The frame sent in the `order` parameter is:

1. A standard Midea `0xAA` protocol frame (built here with `msmart-ng`).
2. Wrapped in a **40-byte `0x5A5A` packet header**, with byte 4 set to the
   total packet length, followed by 16 trailing zero bytes.
3. Serialised as comma-separated **signed** integers (values ≥ 128 become
   negative).
4. AES-ECB encrypted with a key derived from the login access token:
   `aes_ecb_decrypt(access_token, md5(app_key)[:16])`.
5. Hex-encoded.

Replies come back the same way. The decrypted reply is zero-padded past the end
of the frame, so **truncate to the length declared in byte 1** before parsing —
otherwise the padding is read as payload and fails CRC.

## Credits

Builds on [`midea-local`](https://github.com/wuwentao/midea-local) for cloud
authentication and [`msmart-ng`](https://github.com/mill1000/midea-msmart) for
protocol frame encoding and decoding.

## License

MIT
