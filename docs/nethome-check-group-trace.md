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

## SDK model and delegate evidence (46816876930, 2026-12-02)

[Focused SDK routing](https://github.com/petec999/midea-cloud-control/actions/runs/46816649591) and [request-model/delegate audit](https://github.com/petec999/midea-cloud-control/actions/runs/46816876930) both completed successfully. The latter resolves the following facts:

- `RequestUtils` extends `BaseRequestUtils`. Its request overload accepts a route String, an Object and a callback; the trace includes JSON serialization of the object and a `BasePath`. `BasePath.serviceUrl` is a String, assigned through its constructor/setter. `BaseRequest.applianceId` is a String, assigned by its constructor or setter. The exact branch and default argument values still require confirmation.
- The inherited `BaseRequestUtils.request` overloads lead to `MSmartSDK.getSDKManager` and `sendDataToBaseServer`, passing three String arguments and a callback (optionally a timeout). This is distinct from the binary `sendDeviceData` method.
- User/family manager proxies delegate `sendDataToBaseServer` to an underlying manager. The concrete SDK component `com.midea.iot.sdk.t3` also implements this method and schedules asynchronous tasks (with and without timeout). The tasks retain the three String arguments, call `n3.a`, and use `u2.a` in constructing a response Bundle. The separate u2 trace shows AES decoding among its overloads; this is not yet a complete description of the transport, key source, or proof of a specific decryption overload.
- No outer HTTP route was resolved by this run. In particular, the SmartHome MAS proxy and the classic NetHome transparent-send must not be assumed interchangeable. No live call, Q18 data, runtimeItem contents, or passive behavior of singleGroup was established.

The [regression run](https://github.com/petec999/midea-cloud-control/actions/runs/46816877121) passed. This is a static protocol discovery result, not a live integration test. The next narrow offline investigation is the exact SDK task-to-n3 call and n3 request construction, including the argument positions and explicitly matched public route constants. Do not retry the already exhausted C0/B1/C1/B5 probes.

## Outer route audit (46818266040)

[Completed n3 routing audit](https://github.com/petec999/midea-cloud-control/actions/runs/46818266040) establishes that `n3.a` is used for conversion of an SDK response/error object, not as the network request builder. The t3 task calls it with `f6VarE.b()`. The wrapper trace shows that the inherited three-argument BaseRequestUtils method supplies `SeverCons.SERVER_TYPE` as the first argument to its four-argument overload. RequestUtils constructs serialized BasePath and request data before calling that overload. The audit found neither the literal SmartHome MAS route nor the expected app2base route in the searched Java sources. It does not exclude other route names or strings not recovered by the decompiler.

The next [focused f6 and raw DEX string-table audit](https://github.com/petec999/midea-cloud-control/actions/runs/46820116664) at commit d9f3df19 traces the task's f6 object and nearby request builders rather than n3, and independently searches route-shaped DEX strings. No source dumps, account data, cloud calls or HA changes are part of this audit. Actual numeric Q18 telemetry remains unverified.

## DEX route evidence (46820116664)

[Completed f6 / DEX audit](https://github.com/petec999/midea-cloud-control/actions/runs/46820116664) finds that f6 is an asynchronous result wrapper, not the HTTP builder: f6.b obtains a d6 result from AsyncTask.get. The t3 task first invokes the three-argument a method on its member b, declared as type d0. This is the next concrete request-path target.

The independent DEX string-table inventory finds `app2base/data/transmit` and `app2base/data/transmit/new` (without leading slashes) in classes3.dex; the two gcheck routes are in classes2.dex. The earlier exact Java search missed these relative strings. The presence of these strings alone does not establish which path d0 selects, the base URL, authentication compatibility, or whether the Q18 returns numeric telemetry. No live cloud request or device changes were made.

## d0 request builder (46820599485)

The [completed d0 trace](https://github.com/petec999/midea-cloud-control/actions/runs/46820599485) identifies the three-String overload `d0.a(str, str2, str3)` as the entry point returning `AppToBaseDataTransmitResult`. Its builder `d0.b(str, str2, str3)` constructs a c6 request using route constant `d.a.h`, adds a field whose value is str2, and puts the result of `u2.b(str3, this.u.g(...), this.u.f(...))` in the `data` field. The first field's name, key/IV roles, route constant's runtime selection and complete outer HTTP/session envelope remain unresolved in this trace. The relative app2base route strings also occur in SDK class d.java.

The [focused envelope audit](https://github.com/petec999/midea-cloud-control/actions/runs/46821031941) (commit b2e3d220) is now submitted to resolve these specific remaining details. This is offline inspection of the vendor APK, not a successful live gcheck request. The SmartHome implementation is an independent reference, not proof of NetHome Plus session compatibility.

## App2base envelope evidence (46821031941)

[Completed envelope audit](https://github.com/petec999/midea-cloud-control/actions/runs/46821031941): d.a.h selects between relative app2base/data/transmit and app2base/data/transmit/new using a Boolean SDK setting. The d0 three-String builder supplies proType from its second argument and encrypted data from its third argument via u2.b. BasePath.serviceUrl and BaseRequest.applianceId are String fields; AppToBaseDataTransmitResult.returnData is a String. The c0 layer also builds common request fields and performs parameter/signature processing. The audit does not establish the Boolean setting's value for NetHome Plus, the exact proType argument, final field placement, cipher/key compatibility or the effect of calling gcheck remotely.

The existing /new client has an independently implemented AES-CBC/session transport, which is a candidate for comparison, not proof of gcheck compatibility. The new offline module tools/gcheck_group_list.py models only the known inner applianceId and serviceUrl JSON parts, a synthetic CBC candidate, and the typed groupList response; it has no HTTP method, login or active check functionality. Tests are in tests/test_gcheck_group_list.py. Do not equate passing synthetic tests with actual Q18 support. Next: resolve the SDK flag, parameter placement and cipher/session variant before considering a real authenticated group-list call; do not retry failed binary telemetry probes.

## Envelope mapping evidence (46821792284)

The [completed mapping audit](https://github.com/petec999/midea-cloud-control/actions/runs/46821792284) confirms that RequestUtils serializes BasePath into jSONString and the request object into string, then passes both through BaseRequestUtils. The SDK's flag a.e is initialized to true, and d.a.h selects the /new variant when that flag is true. An assignment to a.e also exists in com/midea/iot/msmart/g/c.java; its value on the NetHome Plus application path remains unresolved. The SDK contains AES/CBC/PKCS5Padding, AES/ECB/PKCS5Padding and AES/CBC/NoPadding implementations; existence alone does not establish which one is selected by u2.b or the matching response decoder.

The offline group-list tests and regression suites completed successfully ([46821410885](https://github.com/petec999/midea-cloud-control/actions/runs/46821410885), [46821792307](https://github.com/petec999/midea-cloud-control/actions/runs/46821792307)). They validate our local models only. The remaining transport questions are the app-specific flag initialization, actual parameter mapping into the common request envelope, and cipher/session compatibility. No real gcheck response has been obtained from Q18.

## Final transport trace (46822181448)

[Completed trace](https://github.com/petec999/midea-cloud-control/actions/runs/46822181448) establishes that the d0 request is constructed with HTTP POST and the three SDK arguments flow into its builder. Together with the wrapper evidence, this supports mapping serialized BasePath to proType and the serialized request object to encrypted data. The common request builder also parses JSON into a map and adds common signing fields. The precise final HTTP envelope and applicable session/cipher branch are not yet proven. The previously reported flag-write match in com/midea/iot/msmart/g/c.java was a false positive: it refers to an instance Bluetooth callback field rather than the SDK's static route flag. The SDK default remains true; runtime selection is not confirmed.

The offline candidate now models both proType and data (commits 848168d3 and 903dbc5b). No HTTP sender or live login was added. Synthetic tests verify field mapping and round-trip data decoding, not actual Q18 support. Do not retry failed binary telemetry probes or start an active check.

## First live gcheck group-list attempt (2026-12-02)

The operator ran the isolated probe at revision b308be56. Login and appliance membership both succeeded. Exactly one app2base group-list request was attempted (four HTTP requests total including authentication and listing); it returned a transport timeout, not a decoded vendor error or a group list. No new measurement was validated. The previous 20-second timeout does not distinguish failure before sending from delayed response headers or a stalled response body. The follow-up revision adds a bounded 75-second option and a redacted HTTP phase trace limited to that fixed endpoint; it does not change the candidate payload, initiate an active Check, or retry automatically. No claim is made that the server received or accepted the request. Stop repeated identical requests if the follow-up is inconclusive.

## Second live gcheck attempt: HTTP 504 (2026-12-02)

Operator ran revision 65bc0f039af3b2239f408c46d03a966fea4a3e80 with a 75-second request limit. Login and appliance membership succeeded again. The fixed /v1/app2base/data/transmit/new attempt reused an established connection; request headers and the first body chunk were sent at 0.001 s. HTTP response headers arrived after 60.031 s with status 504. Four HTTP requests total were attempted, including authentication and listing. No decoded gcheck response, group IDs, or measurements were obtained.

This confirms a remote HTTP gateway timeout for the candidate request, not the probe's original 20-second timeout. It does not establish that the upstream service accepted the envelope or that gcheck is unavailable for all NetHome Plus accounts. Do not retry this unchanged route/payload or extend its timeout. Any next live experiment must have independently verified evidence for a materially different transport or request envelope. A public SmartHome iCheck implementation uses a MAS proxy with a different app identity and param.serviceUrl mapping; it is not evidence that those credentials or transport are interchangeable with NetHome Plus.

## Passive history audit (46828320681)

The [completed passive history audit](https://github.com/petec999/midea-cloud-control/actions/runs/46828320681) confirms that getLastICheckData requests history/list with page=1 and pageSize=1, and getICheckDetilas requests history/detail with historyId. Both include appId, userId, lang, applianceId and an additional redacted request field; the trace does not establish that field's role or value. Both use the same RequestUtils wrapper as gcheck. Thus changing the inner route to history/list alone does not establish a different HTTP transport or resolve the observed gateway timeout. No history response or numeric telemetry was obtained. The audit also confirms the SDK HTTP path is assembled from a configuration-supplied prefix and relative route. The precise deployed prefix and session compatibility remain unverified.

Do not start active iCheck, replay the unchanged failed gcheck request, or claim that a history route is an independent network transport. The most useful discriminating observation is whether Check/Detail is actually offered and returns values in the already paired official NetHome Plus application. No pairing change is necessary for that observation.

## SDK host audit (46829009841)

[Completed host and prefix audit](https://github.com/petec999/midea-cloud-control/actions/runs/46829009841) found the production default mapp.appsmb.com in OemServerDomainHelper and mapp.appsmb.com:443 in MSmartSDK. The APK scan did not identify mapp-eu.appsmb.com. Other vendor domains occur in unrelated UI, provisioning or OEM components; none is demonstrated as the live gcheck backend. The c0 path format is /%s/%s; its SDK configuration getters j and k return fields f and g respectively. The actual runtime configuration values for the paired account are not captured. This supports retaining the existing production host rather than guessing another region or testing nonproduction servers.

The observed gateway timeout remains unexplained. An important unresolved request difference is the exact f0 constructor overload used by d0.a, and whether the common c0.a request builder merges BasePath.serviceUrl into an additional form or query parameter. A successful synthetic CBC round trip does not verify the actual HTTP envelope. Do not retry the unchanged HTTP 504 probe, start active diagnostics, or send account data to unrelated hosts.

## Final HTTP envelope audit (46830129748)

The [audit log](https://github.com/petec999/midea-cloud-control/actions/runs/46830129748) contains useful partial evidence despite the final assertion failure: d0.a returns a new f0 constructed with the request builder, typed response converter and HTTP POST method (three arguments). The recovered three-argument f0 constructor delegates to its four-argument overload with a null fourth argument. That overload calls c0.a with this additional argument, and c0.a guards its optional JSON map merging with TextUtils.isEmpty. Consequently the available static evidence argues against a separate serviceUrl parameter injected by this optional merge in app2base. The initial hypothesis that it must be added is not supported. The scanner failed because its call enumerator skipped the outer constructor inside a return expression; the independent return-expression summary still shows the three arguments. The EncodeAndDecodeUtils trace also confirms a null-IV conditional with ECB and CBC cipher implementations. This does not independently prove which session material the live app receives.

The common c0 request builder and exact d0 inheritance path still require comparison with the existing client's fields/signature handling. The successful regression run 46830129731 does not imply a functioning gcheck backend. No live retries or new telemetry.

## SDK common request fields audit (46833420359)

[Completed audit](https://github.com/petec999/midea-cloud-control/actions/runs/46833420359) confirms that d0 extends c0 and its app2base builder calls c0.a(String). This calls the common base builder (format, stamp, language) and adds src and sessionId, followed by proType and encrypted data. The separate c0.c(String) builder adds appId and src instead. f0 adds the final signature. Our generic /new client adds appId, clientType and deviceId to all requests; these fields are absent from the observed app2base builder. The opt-in SDK-field profile removes these three fields only from the fixed gcheck metadata route and recomputes the signature with the existing client's algorithm. Login and appliance listing remain unchanged. The signing algorithm and runtime language/session values are still compatibility assumptions. This is a source-supported differential experiment, not evidence that the remote backend works. If it returns another 504, discontinue equivalent retries.

## SDK-field differential live result (2026-12-02)

Operator ran commit 218d92480947a56412515739bedb5d50df49dc3b with --sdk-fields --group-timeout 75. Authentication and appliance membership succeeded. The SDK-derived eight-field form was sent at 0.001 s and returned HTTP 504 at 60.032 s, versus 60.031 s for the generic form. Four HTTP requests total, one metadata attempt, no active Check, no decoded measurements. Removing appId/clientType/deviceId from the authenticated metadata request and recomputing the existing client signature did not change the result. Close this experimental route until materially new independently verified evidence appears. Do not retry merely by changing timeouts, regional hosts, diagnostic groups, or unrelated payload fields. This is a negative observation for the tested transport, not proof that the hardware lacks diagnostic capability.
