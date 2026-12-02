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

## Live results after schema-7 deployment (2026-12-02)

The initial state_full_relay invocation returned code 2 with no device reads attempted (cause not retained in the abbreviated observation); a subsequent invocation completed. Four differential sequences completed between 14:44:37 and 14:45:42 UTC. All eight surrounding default C0 controls succeeded. Both modified C0 queries also returned the same 19-byte decoded C0 body, AA frame length 31, protocol version 0, message type 3. The waitResp=true middle C0 took 0.594 s; the isFull=true middle C0 took 0.590 s. Both group1 queries failed with cloud error 3176 after 9.550 s and 9.552 s, respectively. Neither returned any decoded group1 values. The unit reported power off during all four completed sequences, with no error code and no changes to settings made by the probe. These results rule out a benefit from either tested relay option in this observed state; they do not prove the server interpreted the options or that every powered-on state would behave identically. No automatic retries of failed group1 requests. No new Fr/FT data. Preserve current pairing and stop equivalent cloud flag experiments absent new evidence.
