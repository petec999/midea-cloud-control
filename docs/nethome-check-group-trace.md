# NetHome Plus 5.27.0 — Check group trace (2026-12-02)

Static analysis of the hash-verified archive. No appliance or cloud service was contacted during these audits.

## Evidence

- [CheckHelper call graph](https://github.com/petec999/midea-cloud-control/actions/runs/46812570044), completed successfully.
- [Group request construction](https://github.com/petec999/midea-cloud-control/actions/runs/46812936064), completed successfully.

`CheckHelper.fetchGroupList` invokes `RequestUtils.request` and uses `applianceId`; the response model exposes `groupList`. The single-group request lambda contains the field names `appId`, `userId`, `lang`, `applianceId`, `groupId`. `GroupResponse` exposes `runtimeItem`, `checkResult`, `normalCount`, `faultCount`, and `groupId`. `DeviceCheckDetailsActivity` reads `checkResult` from the group response to populate its detail view.

The Carrier technical assistance screen independently uses the GroupFirstStatus getters for compressor frequency, indoor/outdoor and both coil temperatures, and outdoor discharge temperature, and GroupSeventhStatus for suction temperature. Carrier functionality is not evidence that these measurements are returned for Airwell Q18.

The route-argument audit resolved the CheckHelper group-list and single-group paths: `/orac-check/gcheck/gid/list` and `/orac-check/gcheck/check/singleGroup`. Do not equate these requests with classic transparent/send, or with the separately identified iCheck history endpoints, without evidence. Presence of runtimeItem is not proof of numeric live telemetry, and the static trace does not establish whether retrieving a group triggers an appliance diagnostic. Do not invoke unknown or active check routes. The existing transparent/send B1/C1/B5 failures remain unchanged.

## Route evidence

[Route-argument extraction](https://github.com/petec999/midea-cloud-control/actions/runs/46813272617), commit 51b92209, completed successfully. Two CheckHelper request sites reference `URL_QUERY_GROUP_LIST` and `URL_QUERY_SINGLE_GROUP`; the class contains the two gcheck route strings above. The transport trace also identifies `sendDataToBaseServer`, but does not yet establish a compatible authenticated transport from the running HA client. No live request or numeric Q18 telemetry was verified. The next step is to establish whether the group-list operation is passive and whether the existing authorized NetHome Plus session supports its transport, before testing it.

## Cross-check and transport limits (2026-12-02)

The preceding [group construction audit](https://github.com/petec999/midea-cloud-control/actions/runs/46812936064) and the [route extraction](https://github.com/petec999/midea-cloud-control/actions/runs/46813272617) identify two different request wrappers in the APK. CheckHelper calls RequestUtils.request, while TransportManager.executeRequest calls sendDataToBaseServer. The logs do not directly link those two wrappers, and therefore do not establish the authentication, outer HTTP path, or envelope for gcheck. The current [HA client](https://github.com/petec999/midea-cloud-control/blob/main/custom_components/midea_cloud_control/client.py) uses midealocal login and transparent_send for appliance commands; this does not demonstrate support for gcheck. The post-documentation [client regression tests](https://github.com/petec999/midea-cloud-control/actions/runs/46816342037) pass but are not an end-to-end gcheck test.

The earlier CheckHelper audit (46812570044) also shows that the same APK's iCheck history/list request uses appId, userId, lang, applianceId, page and pageSize; history/detail uses historyId instead of pagination. These are structurally history retrieval operations, distinct from check/hand (active diagnostic start/poll workflow) and check/hand/cancel. The separate gcheck singleGroup operation is called by the Check workflow, not demonstrated as a passive history read. Do not execute it until its effects are established. See [the transport review](nethome-check-icheck-transport-review.md) for the separate SmartHome transport and previous live Q18 limitations.

No new runtimeItem values, units or Q18 support were established by the route audit. The next offline extraction is prepared in workflow commit [21d71d1](https://github.com/petec999/midea-cloud-control/commit/21d71d17442be03a4973753800e7e58ecb9cab68) to check exact model field types and consumers, route constant assignment and SDK wrapper method identifiers. Its results are pending at the time of this note. No appliance or account operations are part of that workflow.

## Model type evidence (46816597541)

[Completed model classification audit](https://github.com/petec999/midea-cloud-control/actions/runs/46816597541): `groupList` is declared as `List<Integer>`, `runtimeItem` as `List<String>`, and `checkResult` as `String`. The observed consumers of checkResult are CheckHelper and DeviceCheckDetailsActivity. The scan found no external getRuntimeItem consumer beyond the response model's accessor. Therefore runtimeItem cannot yet be identified as a numeric telemetry map or confirmed as live compressor data.

The trace identifies RequestUtils imports of BaseRequest and MSmartDataCallback, but not a proven link to TransportManager.sendDataToBaseServer. The focused [SDK routing audit](https://github.com/petec999/midea-cloud-control/actions/runs/46816649591) at commit 99a9ec9d is intended to resolve that relationship and the actual transport. It overlaps the wrapper inventory but extends it with call arguments and SDK routing references; the completed model audit need not be repeated. No authenticated diagnostic request or new Q18 measurement has been obtained.
