# NetHome Plus Check / SmartHome iCheck protocol investigation — 2026-12-01

## Key new technical distinction

The vendor's **Check / Detail** feature is a genuine diagnostic workflow; old official app manuals explicitly show *compressor frequency, compressor current, evaporator/condenser/exhaust temperatures, outdoor voltage* on its Detail screen. This is **not the same protocol path as ordinary C0 and C1 queries over transparent-send**.

Sources:
- [NetHome Plus manual (Airo, detail screen p. 23)](https://www.airo-hvac.com/fichas-tecnicas/NETHOME-PLUS.pdf#page=23).
- [Midea Wi-Fi app manual (p. 13)](https://www.midea.bg/img/cms/uputvane-za-upotreba/pdf/upatvane-za-upotreba-na-wi-fi-upravlenie-midea.pdf#page=13).
- [Rotenso Polish NetHome Plus manual (§6.4, p. 18)](https://thermosilesia.pl/assets/default/system_object_files/fee0cc77e3b6e1f5213e0843611c1596.pdf#page=18).
- [NetHome Plus App Store version history](https://apps.apple.com/pl/app/nethome-plus/id1008001920), version 5.27.0 (2025-01-09): “Optimize the Check function”.

Crucial limit: these manuals describe *possible* supported screen data; they do not prove that our `00000Q18/0` exposes the Check menu or that its numeric values can be read automatically.

## Actual code for a DIFFERENT account family: SmartHome app ID 1010

[ashevchuk/midea-ac, ac-check.pl](https://github.com/ashevchuk/midea-ac/blob/main/ac-check.pl) implements **SmartHome/MSmartLife overseas** iCheck, not the existing Jaśminowa **NetHome Plus ID 1017** cloud login. Its transport uses:

- SmartHome MAS `/mas/v5/app/proxy?alias=/v1/app2base/data/transmit`
- inner `param.serviceUrl=/orac-check/icheck/...`
- AES-CBC session keys belonging to the **SmartHome app/account**, not the NetHome access token or classic `/v1/appliance/transparent/send`.

The inspected code names these services:
- `/orac-check/icheck/history/list` — list previous checks; read existing history.
- `/orac-check/icheck/history/detail` — details/faults for a known history ID.
- `/orac-check/icheck/checkSummary` — counts and fault list.
- `/orac-check/icheck/checkMore` — normal/fault catalog (requires history ID).
- `/orac-check/icheck/check/hand` — creates/starts or polls a diagnostic workflow using an order ID.

**Safety caveat:** the `--start` option actually starts a diagnostic, not a passive read. The `--history` route is structurally read-only for that account/service, but has **not** been confirmed to return compressor Hz or coil temperatures instead of generic pass/fail records. None of these SmartHome endpoint paths has been demonstrated on NetHome Plus `mapp.appsmb.com`, and transplanting a different app's credentials/cryptography is not justified.

## Cross-check with working NetHome Plus integration

[lucaauletta/midea-cloud-homey README](https://github.com/lucaauletta/midea-cloud-homey/blob/main/README.md) independently confirms NetHome Plus app ID 1017 login/list and `/v1/appliance/transparent/send` functioning while `/v1/iot/secure/getToken` returns 9999 since late August 2026. Its supported Homey sensor list contains **indoor/outdoor temperature only**, not compressor Hz, coil temperature or Check/Detail. It is not a second known way to get that data.

[Current midea_ac_lan README](https://github.com/wuwentao/midea_ac_lan) also warns that NetHome Plus cannot retrieve V3 local tokens, despite functioning cloud control.

The owner's actual Q18/0 LAN V3 discovery worked, but the only credential lookup returned 9999 **before any TCP auth or local query**. No old cache exists in the current HA config at `/config/.storage/midea_ac_lan/` or as `midea-devices.json` in the searched `/config` tree. Backup archives were not investigated. The available cloud C0 has 19 bytes and no observed Fr/T2/T3. Existing C1/B1/B5 cloud probes got 3176, even with working C0 controls. Do not retry those unchanged frames.

## Most useful zero-hardware next observation

On the already bound *official NetHome Plus mobile app*, inspect the existing unit page and its **Function > Check > Detail** option **without pairing changes or pressing Delete/Reset**. Note whether Check exists and whether it merely scans/starts an active test or can show previous recorded diagnostics. If numeric measured fields are actually present, this establishes a valid device-specific high-value path; only then should the account-specific data flow be studied.

If **no Check** appears, a manual from another product family is not evidence that a hidden endpoint works for this Q18 firmware. The old SmartHome code is a *protocol research lead*, not a proven compatible NetHome Plus API. There is currently **no documented, tested zero-hardware remote endpoint** for actual Fr/T2/T3/defrost for this NetHome Plus account. Never claim these measurements as collected until returned in a real response.

This document is purely offline-source research. No new cloud calls, account logins, device writes, LAN handshake or re-pairing were performed.
