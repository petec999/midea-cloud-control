# NetHome Plus 5.27.0 — Check group trace (2026-12-02)

Static analysis of the hash-verified archive. No appliance or cloud service was contacted during these audits.

## Evidence

- [CheckHelper call graph](https://github.com/petec999/midea-cloud-control/actions/runs/46812570044), completed successfully.
- [Group request construction](https://github.com/petec999/midea-cloud-control/actions/runs/46812936064), completed successfully.

`CheckHelper.fetchGroupList` invokes `RequestUtils.request` and uses `applianceId`; the response model exposes `groupList`. The single-group request lambda contains the field names `appId`, `userId`, `lang`, `applianceId`, `groupId`. `GroupResponse` exposes `runtimeItem`, `checkResult`, `normalCount`, `faultCount`, and `groupId`. `DeviceCheckDetailsActivity` reads `checkResult` from the group response to populate its detail view.

The Carrier technical assistance screen independently uses the GroupFirstStatus getters for compressor frequency, indoor/outdoor and both coil temperatures, and outdoor discharge temperature, and GroupSeventhStatus for suction temperature. Carrier functionality is not evidence that these measurements are returned for Airwell Q18.

The exact CheckHelper group-list and single-group route arguments have not yet been resolved. Do not equate these requests with classic transparent/send, or with the separately identified iCheck history endpoints, without evidence. Presence of runtimeItem is not proof of numeric live telemetry, and the static trace does not establish whether retrieving a group triggers an appliance diagnostic. Do not invoke unknown or active check routes. The existing transparent/send B1/C1/B5 failures remain unchanged.

## Next evidence

[Route-argument extraction](https://github.com/petec999/midea-cloud-control/actions/runs/46813272617), commit 51b92209. This offline audit is intended to resolve concrete route strings and transport references without publishing APK contents, decompiled source, credentials, or account details.
