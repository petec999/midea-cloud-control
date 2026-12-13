#!/usr/bin/env node
// Offline Q18 A2/A5/A6 inspection, v0.2. No network, HA or appliance access.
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

function summarizeFrames(frames) {
  const groups = new Map();
  for (const frame of frames) {
    const key = `${frame.type}/${frame.protocol}/${frame.frame_bytes}`;
    let group = groups.get(key);
    if (!group) {
      group = {type:frame.type,protocol:frame.protocol,frame_bytes:frame.frame_bytes,
        unique_frames:0,payloads:new Set(),sequences:new Set(),
        offsets:frame.data_bytes.map(()=>new Set()),unequal_1_3:0};
      groups.set(key,group);
    }
    group.unique_frames++;
    group.payloads.add(frame.data_bytes.join(","));
    group.sequences.add(frame.possible_sequence);
    if (frame.equal_1_3 === false) group.unequal_1_3++;
    frame.data_bytes.forEach((v,i)=>group.offsets[i].add(v));
  }
  return [...groups.values()].map(g=>({
    type:g.type,protocol:g.protocol,frame_bytes:g.frame_bytes,
    unique_frames:g.unique_frames,
    distinct_data_without_candidate_sequence:g.payloads.size,
    distinct_candidate_sequences:g.sequences.size,
    ...(g.type==="a5"?{unequal_1_3:g.unequal_1_3}:{}),
    nonzero_offsets:g.offsets.flatMap((s,i)=>i>0&&[...s].some(v=>v!==0)?[i]:[]),
    variable_offsets:g.offsets.flatMap((s,i)=>s.size>1?[i]:[]),
    variable_values:g.offsets.flatMap((s,i)=>s.size>1?[{
      offset:i,distinct:s.size,min:Math.min(...s),max:Math.max(...s),
      values:[...s].sort((a,b)=>a-b).slice(0,16),values_truncated:s.size>16
    }]:[])
  })).sort((a,b)=>a.type.localeCompare(b.type)||a.protocol-b.protocol||a.frame_bytes-b.frame_bytes);
}

function reportCoverage(capture) {
  const keys=new Set();
  for(const key of Object.keys(capture.samples)) if(/^04:a[256]$/i.test(key))keys.add(key.toLowerCase());
  const counts=capture.counts;
  if(counts&&typeof counts==="object"&&!Array.isArray(counts))
    for(const key of Object.keys(counts))if(/^04:a[256]$/i.test(key))keys.add(key.toLowerCase());
  return [...keys].sort().map(key=>{
    const groups=Object.entries(capture.samples).filter(([k])=>k.toLowerCase()===key);
    const stored=groups.reduce((n,[,v])=>n+v.length,0);
    const counters=counts&&typeof counts==="object"&&!Array.isArray(counts)
      ?Object.entries(counts).filter(([k])=>k.toLowerCase()===key):[];
    const reported=counters.length===1&&Number.isSafeInteger(counters[0][1])&&counters[0][1]>=0
      ?counters[0][1]:null;
    return {key,stored_samples:stored,reported_count:reported,
      coverage:reported===null?"unknown":reported<stored?"inconsistent":reported>stored?"samples_only":"counts_equal"};
  });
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
  return {unique_valid:frames.length, selected_samples:selected, ignored_groups:ignored, rejected,
    coverage:reportCoverage(capture), groups:summarizeFrames(frames), frames,
    note:"Unique stored samples, not a time series. Candidate sequence is not a verified timestamp or pairing key."};
}

function summarySelfTest() {
  let checks=0; const check=(c,m)=>{if(!c)throw Error(m);checks++};
  const make=(type,protocol,len,seq,data)=>({type,protocol,frame_bytes:len,possible_sequence:seq,data_bytes:data,...(type==="a5"?{equal_1_3:data[1]===data[3]}:{})});
  let fs=[make("a5",2,44,1,[165,0,0,0,0,0,0,0,0,1]),make("a5",2,44,2,[165,0,0,0,0,0,0,0,0,1]),make("a5",2,44,3,[165,0,0,50,0,0,0,0,0,1]),make("a5",8,45,1,[165,0,0,0,0,1,0,0,0,1,0]),make("a6",2,44,1,[166,0,0,0,0,0,0,0,0,1]),make("a5",2,45,2,[165,0,0,0,0,0,0,0,0,1,0])];
  const s=summarizeFrames(fs),a=s.find(x=>x.type==="a5"&&x.protocol===2&&x.frame_bytes===44);
  check(s.length===4,"groups isolate protocol, size and type");
  check(a.unique_frames===3&&a.distinct_data_without_candidate_sequence===2&&a.distinct_candidate_sequences===3,"sequence separated");
  check(a.variable_offsets.join(",")==="3"&&a.nonzero_offsets.join(",")==="3,9","raw positions");
  check(a.unequal_1_3===1&&a.variable_values[0].values.join(",")==="0,50","unequal preserved");
  check(summarizeFrames([]).length===0,"empty group");
  check(summarizeFrames(Array.from({length:20},(_,i)=>make("a6",2,44,i,[166,i])))[0].variable_values[0].values_truncated,"value cap");
  const cv=reportCoverage({samples:{"04:A5":["x"],"04:a5":["y"],"04:a6":[],"03:c0":["redacted"]},counts:{"04:a5":9,"04:a6":1,"04:a2":4}});
  check(cv[1].stored_samples===2&&cv[1].reported_count===9&&cv[1].coverage==="samples_only","case-normalized coverage");
  check(cv[0].stored_samples===0&&cv[0].coverage==="samples_only","count-only group");
  check(cv[2].coverage==="samples_only","empty stored samples");
  check(reportCoverage({samples:{"04:a2":["x"]}})[0].coverage==="unknown","absent counts");
  check(reportCoverage({samples:{"04:a2":["x"]},counts:{"04:a2":0}})[0].coverage==="inconsistent","inconsistent count");
  check(reportCoverage({samples:{"04:a2":["x"]},counts:{"04:a2":1}})[0].coverage==="counts_equal","equal counts not time series");
  check(reportCoverage({samples:{"04:a2":["x"]},counts:{"04:A2":1,"04:a2":2}})[0].coverage==="unknown","duplicate case count");
  return checks;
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
  check(report.groups.length===1&&report.groups[0].unequal_1_3===1,"integrated group report");
  check(report.coverage.length===2&&report.coverage.every(x=>x.coverage==="unknown"),"integrated coverage");
  return checks+summarySelfTest();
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
