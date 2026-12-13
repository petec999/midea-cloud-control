#!/usr/bin/env node
// Offline Q18 A2/A5/A6 inspection. No network, HA or appliance access.
// Usage: node tools/q18-notification-audit.mjs --self-test
//        node tools/q18-notification-audit.mjs <capture.json>
// Reads Capture v0.2.0 samples, NOT chronological events or full counts.
// Never treats raw bytes as verified Hz, watts or temperatures.
// The possible sequence byte is a hypothesis; no automatic pairing.
// Public sources: wuwentao/midea_ac_lan issues 345, 346 and 49.
// Model identity must be established separately by the operator.
import { readFileSync, statSync } from "node:fs";
function crc8(bytes) {
  let crc = 0;
  for (const byte of bytes) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++)
      crc = (crc & 1) ? ((crc >>> 1) ^ 0x8c) : (crc >>> 1);
  }
  return crc;
}

function inspectFrame(hex) {
  if (typeof hex !== "string" || hex.length > 512 || hex.length % 2 !== 0 || !/^[0-9a-f]+$/i.test(hex))
    return {valid:false, reason:"invalid_hex"};
  const a = hex.match(/../g).map(x => parseInt(x, 16));
  if (a.length < 14 || a[0] !== 0xaa || a[2] !== 0xac || a[9] !== 4)
    return {valid:false, reason:"not_ac_notification"};
  if (a[1] + 1 !== a.length)
    return {valid:false, reason:"length"};
  if ((a.slice(1).reduce((s,x)=>s+x,0)&255) !== 0)
    return {valid:false, reason:"checksum"};
  const body=a.slice(10,-1);
  if (![0xa2,0xa5,0xa6].includes(body[0]))
    return {valid:false,reason:"not_a2_a5_a6"};
  if (crc8(body.slice(0,-1))!==body.at(-1))
    return {valid:false,reason:"crc8"};
  // This tail layout is an observed candidate, not an established specification.
  const data=body.slice(0,-2);
  if (data.length < 2)
    return {valid:false,reason:"short_data"};
  return {
    valid:true, protocol:a[8], frame_bytes:a.length,
    type:body[0].toString(16), possible_sequence:body.at(-2),
    data_bytes:data,
    ...(body[0]===0xa5 && data.length>=26 ? {
      raw_1:data[1],raw_3:data[3],equal_1_3:data[1]===data[3],
      raw_le_5_6:data[5]+256*data[6],
      raw_le_8_9:data[8]+256*data[9],
      raw_19:data[19],raw_23:data[23],raw_24:data[24],raw_25:data[25]
    }:{}),
  };
}

function inspectCapture(capture) {
  if (!capture || typeof capture !== "object" || !capture.samples || typeof capture.samples !== "object" || Array.isArray(capture.samples))
    throw new Error("expected capture JSON with samples object");
  const frames=[], rejected={};
  let ignored=0, selected=0;
  const seen=new Set();
  for (const [key, values] of Object.entries(capture.samples)) {
    if (!/^04:a[256]$/i.test(key)) { ignored++; continue; }
    if (!Array.isArray(values)) throw new Error("sample group must be an array");
    for (const value of values) {
      if (++selected>100000) throw new Error("sample limit exceeded");
      const frame=inspectFrame(value);
      if (!frame.valid) {
        rejected[frame.reason]=(rejected[frame.reason]||0)+1;
        continue;
      }
      if (frame.type!==key.slice(3).toLowerCase()) {
        rejected.group_mismatch=(rejected.group_mismatch||0)+1;
        continue;
      }
      const normalized=value.toLowerCase();
      if (seen.has(normalized)) continue;
      seen.add(normalized);
      frames.push(frame);
    }
  }
  return {unique_valid:frames.length, selected_samples:selected, ignored_groups:ignored, rejected, frames};
}

function selfTest() {
  // Synthetic fixtures: no claim of device measurements.
  function frame(type,protocol,data,seq) {
    const body=[type,...data,seq];
    body.push(crc8(body));
    const a=[0xaa,10+body.length,0xac,0,0,0,0,0,protocol,4,...body];
    a.push((-a.slice(1).reduce((s,x)=>s+x,0))&255);
    return a.map(x=>x.toString(16).padStart(2,"0")).join("");
  }
  const assert=(cond,label)=>{if(!cond)throw new Error(label)};
  let checks=0;
  const check=(c,m)=>{assert(c,m);checks++};
  const d=Array(30).fill(0);d[0]=63;d[2]=33;d[7]=0xe3;d[8]=1;
  const f=frame(0xa5,2,d,103);
  const a=inspectFrame(f);
  check(a.valid&&a.raw_1===63&&a.raw_3===33&&!a.equal_1_3,"unequal fields preserved");
  check(a.raw_le_8_9===483&&a.possible_sequence===103,"raw values");
  check(inspectFrame(frame(0xa6,8,Array(31).fill(0),11)).valid,"A6");
  check(inspectFrame(frame(0xa2,2,Array(30).fill(0),103)).valid,"A2");
  check(inspectFrame(f.slice(0,-2)).reason==="length","truncation");
  check(inspectFrame(f.slice(0,-2)+"00").reason==="checksum","outer checksum");
  let bad=f.match(/../g).map(x=>parseInt(x,16));bad[12]^=1;bad[bad.length-1]=(-bad.slice(1,-1).reduce((s,x)=>s+x,0))&255;
  check(inspectFrame(bad.map(x=>x.toString(16).padStart(2,"0")).join("")).reason==="crc8","inner CRC");
  check(!inspectFrame("zz").valid,"hex validation");
  check(!inspectFrame(null).valid,"non-string");
  check(!inspectFrame(frame(0xc0,2,d,1)).valid,"non-target notification");
  const report=inspectCapture({samples:{"04:a5":[f,f.toUpperCase(),"zz"],"04:a6":[f],"03:c0":["redacted"]}});
  check(report.unique_valid===1&&report.selected_samples===4,"deduplication");
  check(report.rejected.group_mismatch===1&&report.rejected.invalid_hex===1&&report.ignored_groups===1,"group mismatch and ignore");
  let threw=false;try{inspectCapture({samples:{"04:a5":"bad"}})}catch{threw=true}
  check(threw,"malformed capture");
  return checks;
}
try {
  const arg=process.argv[2];
  if (process.argv.length!==3) throw new Error("supply exactly one file or --self-test");
  if (arg==="--self-test") {
    console.log(JSON.stringify({passed:selfTest()}));
  } else {
    const s=statSync(arg);
    if (!s.isFile() || s.size>16*1024*1024) throw new Error("input must be a regular file <=16 MiB");
    console.log(JSON.stringify(inspectCapture(JSON.parse(readFileSync(arg,"utf8"))),null,2));
  }
} catch (error) {
  console.error(error.message);
  process.exitCode=1;
}
