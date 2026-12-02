# Q18 cloud relay response options — 2026-12-02

## Evidence

- Public report [homeassistant-midea-air-appliances-lan #192](https://github.com/nbogojevic/homeassistant-midea-air-appliances-lan/issues/192) shows a backend request-model error listing waitResp and isFull among its accepted field names. It concerns a different backend/schema and does not prove that the /new NetHome relay supports the same options.
- [veghadam/midea-cloud-cli](https://github.com/veghadam/midea-cloud-cli) implements /new with isFull=false, funId=0008 and timestamp=true, matching our working C0 transport. [SmartHome report #21](https://github.com/tgenov/ha-iletcomfort/issues/21) also shows isFull=false on a different MAS relay.
- Offline SDK audits [46904201769](https://github.com/petec999/midea-cloud-control/actions/runs/46904201769) and [46904551189](https://github.com/petec999/midea-cloud-control/actions/runs/46904551189) located a Boolean parameter passed as waitResp in com/midea/iot/msmart/control/s.java, together with applianceCode, order and timestamp. The recovered d0.l builder uses funId=0008. No recovered isFull assignment or meaning of true was established. The waitResp call site uses applianceCode, not the current /new applianceId form. These are source-backed hypotheses, not confirmed alternate telemetry paths.

## Bounded differential experiment

Four fixed cloud-only options reuse the exact existing msmart-ng state/group1 read constructors; only one outer request option changes:
- state_full_relay / group1_full_relay: isFull=true instead of false.
- state_wait_relay / group1_wait_relay: waitResp=true added; isFull remains false.

The existing control C0 requests on both sides are unchanged. Test state for each profile first; proceed to its group1 experiment only if the corresponding state returns a valid C0. No automatic retries or new commands, no local authorization attempt, no account/pairing changes. Strict frame validation is unchanged; different response envelopes are not assumed valid. The flags' semantics for this exact route remain unverified. A valid group1 result would still require physical measurement validation. Negative results close these particular hypotheses rather than justify more arbitrary flags.

The prior schema-6 managed HA configuration is recognized exactly by the installer and can be upgraded with rollback; ordinary production integration files are not changed. All initial tests are synthetic. No live result or Hz measurement has been obtained from this change yet.
