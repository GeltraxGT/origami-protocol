"use strict";
/* Origami Protocol demo — a browser SIMULATION of the Python library's
   concept: pattern-guided folding, one checksummed segment per top-level
   branch (so partial unfold materialises only that branch), CRC32 integrity,
   explicit UnfoldError on corruption. Not the Python code; byte counters
   here are simulation counters. Zero external resources. */

const DATASETS = {
  order: {
    label: "order pattern",
    data: {
      customer: { id: 1042, name: "Ada Lovelace", tier: "gold", tags: ["beta", "eu"] },
      order: { id: "A-881", total: 259.5, paid: true,
               items: [{ sku: "BK-1", qty: 2 }, { sku: "PN-7", qty: 1 }] },
      meta: { source: "web", attempts: 3, note: null }
    },
    pattern: { type: "object", fields: {
      customer: { type: "object", fields: { id: "int", name: "str", tier: "str",
        tags: { type: "array", items: "str" } } },
      order: { type: "object", fields: { id: "str", total: "float", paid: "bool",
        items: { type: "array", items: { type: "object",
          fields: { sku: "str", qty: "int" } } } } },
      meta: { type: "object", fields: { source: "str", attempts: "int", note: "null" } }
    } }
  },
  telemetry: {
    label: "telemetry pattern",
    data: {
      device: { id: "sensor-9", firmware: "2.4.1", online: true },
      readings: [
        { t: 1718000000, temp: 21.5, humidity: 44 },
        { t: 1718000060, temp: 21.7, humidity: 45 },
        { t: 1718000120, temp: 22.1, humidity: 47 }
      ],
      alerts: { count: 1, last: "humidity spike" }
    },
    pattern: { type: "object", fields: {
      device: { type: "object", fields: { id: "str", firmware: "str", online: "bool" } },
      readings: { type: "array", items: { type: "object",
        fields: { t: "int", temp: "float", humidity: "int" } } },
      alerts: { type: "object", fields: { count: "int", last: "str" } }
    } }
  }
};

/* ---------- CRC32 ---------- */
const CRC_TABLE = (() => {
  const t = new Int32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c;
  }
  return t;
})();
function crc32(bytes) {
  let c = 0xffffffff;
  for (const b of bytes) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/* ---------- byte writer / reader ---------- */
class Writer {
  constructor() { this.bytes = []; }
  u8(v) { this.bytes.push(v & 0xff); }
  varint(v) { // unsigned
    let n = v;
    do { let b = n % 128; n = Math.floor(n / 128);
         this.u8(n ? b | 0x80 : b); } while (n);
  }
  zigzag(v) { this.varint(v >= 0 ? v * 2 : -v * 2 - 1); }
  f64(v) {
    const buf = new DataView(new ArrayBuffer(8));
    buf.setFloat64(0, v, false);
    for (let i = 0; i < 8; i++) this.u8(buf.getUint8(i));
  }
  str(s) {
    const enc = new TextEncoder().encode(s);
    this.varint(enc.length);
    for (const b of enc) this.u8(b);
  }
  done() { return Uint8Array.from(this.bytes); }
}
class Reader {
  constructor(bytes) { this.bytes = bytes; this.pos = 0; }
  u8() {
    if (this.pos >= this.bytes.length)
      throw new Error("UnfoldError: truncated data — ran out of bytes mid-value; nothing returned.");
    return this.bytes[this.pos++];
  }
  varint() {
    let result = 0, shift = 1, b;
    do { b = this.u8(); result += (b & 0x7f) * shift; shift *= 128; } while (b & 0x80);
    return result;
  }
  zigzag() { const n = this.varint(); return n % 2 ? -(n + 1) / 2 : n / 2; }
  f64() {
    const buf = new DataView(new ArrayBuffer(8));
    for (let i = 0; i < 8; i++) buf.setUint8(i, this.u8());
    return buf.getFloat64(0, false);
  }
  str() {
    const len = this.varint();
    const slice = this.bytes.subarray(this.pos, this.pos + len);
    if (slice.length < len)
      throw new Error("UnfoldError: truncated string in folded data; nothing returned.");
    this.pos += len;
    return new TextDecoder().decode(slice);
  }
}

/* ---------- fold / unfold (simulation of the contract) ---------- */
function typeName(v) {
  if (v === null) return "null";
  if (Array.isArray(v)) return "array";
  return { string: "str", boolean: "bool", object: "object",
           number: Number.isInteger(v) ? "int" : "float" }[typeof v] || typeof v;
}
function encodeWithPattern(w, value, pat, path) {
  if (typeof pat === "string") {
    if (typeName(value) !== pat && !(pat === "float" && typeName(value) === "int"))
      throw new Error("FoldError: pattern mismatch at " + path +
        " — pattern expects " + pat + ", data has " + typeName(value) + ".");
    if (pat === "int") w.zigzag(value);
    else if (pat === "float") w.f64(value);
    else if (pat === "str") w.str(value);
    else if (pat === "bool") w.u8(value ? 1 : 0);
    // "null" stores nothing: the pattern already says it.
    return;
  }
  if (pat.type === "object") {
    for (const key of Object.keys(pat.fields)) {
      if (!(key in value))
        throw new Error("FoldError: pattern mismatch at " + path +
          " — field '" + key + "' missing from data.");
      encodeWithPattern(w, value[key], pat.fields[key], path + "." + key);
    }
  } else if (pat.type === "array") {
    w.varint(value.length);
    value.forEach((item, i) =>
      encodeWithPattern(w, item, pat.items, path + "[" + i + "]"));
  }
}
function decodeWithPattern(r, pat) {
  if (typeof pat === "string") {
    if (pat === "int") return r.zigzag();
    if (pat === "float") return r.f64();
    if (pat === "str") return r.str();
    if (pat === "bool") return r.u8() === 1;
    return null;
  }
  if (pat.type === "object") {
    const out = {};
    for (const key of Object.keys(pat.fields)) out[key] = decodeWithPattern(r, pat.fields[key]);
    return out;
  }
  const len = r.varint(), out = [];
  for (let i = 0; i < len; i++) out.push(decodeWithPattern(r, pat.items));
  return out;
}
const TAGS = { null: 0, bool: 1, int: 2, float: 3, str: 4, array: 5, object: 6 };
function encodeSelfDescribing(w, value) {
  const t = typeName(value);
  w.u8(TAGS[t]);
  if (t === "bool") w.u8(value ? 1 : 0);
  else if (t === "int") w.zigzag(value);
  else if (t === "float") w.f64(value);
  else if (t === "str") w.str(value);
  else if (t === "array") { w.varint(value.length); value.forEach(v => encodeSelfDescribing(w, v)); }
  else if (t === "object") {
    const keys = Object.keys(value);
    w.varint(keys.length);
    for (const k of keys) { w.str(k); encodeSelfDescribing(w, value[k]); }
  }
}
function decodeSelfDescribing(r) {
  const tag = r.u8();
  if (tag === 0) return null;
  if (tag === 1) return r.u8() === 1;
  if (tag === 2) return r.zigzag();
  if (tag === 3) return r.f64();
  if (tag === 4) return r.str();
  if (tag === 5) { const n = r.varint(), a = [];
    for (let i = 0; i < n; i++) a.push(decodeSelfDescribing(r)); return a; }
  if (tag === 6) { const n = r.varint(), o = {};
    for (let i = 0; i < n; i++) { const k = r.str(); o[k] = decodeSelfDescribing(r); } return o; }
  throw new Error("UnfoldError: unknown type tag " + tag + " in folded data; nothing returned.");
}

/* One segment per top-level branch: magic + pattern flag + payload + CRC32.
   Partial unfold decodes only that branch's segment. */
function foldSegment(key, value, branchPattern) {
  const w = new Writer();
  for (const ch of "ORG1") w.u8(ch.charCodeAt(0));
  w.u8(branchPattern ? 1 : 0);
  if (branchPattern) encodeWithPattern(w, value, branchPattern, key);
  else { w.str(key); encodeSelfDescribing(w, value); }
  const body = w.done();
  const crc = crc32(body);
  const out = new Uint8Array(body.length + 4);
  out.set(body);
  new DataView(out.buffer).setUint32(body.length, crc, false);
  return out;
}
function unfoldSegment(key, bytes, branchPattern) {
  if (bytes.length < 9 || String.fromCharCode(...bytes.subarray(0, 4)) !== "ORG1")
    throw new Error("UnfoldError: segment '" + key +
      "' has no valid Origami header — not folded data, or wrong pattern. Nothing returned.");
  const body = bytes.subarray(0, bytes.length - 4);
  const stored = new DataView(bytes.buffer, bytes.byteOffset + bytes.length - 4, 4)
    .getUint32(0, false);
  if (crc32(body) !== stored)
    throw new Error("UnfoldError: checksum mismatch in segment '" + key +
      "' — the folded bytes are corrupt, so unfolding is refused. " +
      "No partial or guessed data is returned; fold errors are explicit, never silent wrong data.");
  const r = new Reader(body);
  r.pos = 5; // magic + pattern flag
  if (branchPattern) return decodeWithPattern(r, branchPattern);
  r.str(); // branch key, stored in self-describing mode
  return decodeSelfDescribing(r);
}

/* ---------- UI ---------- */
const $ = id => document.getElementById(id);
const reducedMotion = () =>
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;
let segments = null;      // [{key, bytes, corrupt}]
let state = "unfolded";   // unfolded | folded | partial | refused

function current() {
  const ds = DATASETS[$("dataset").value];
  const usePattern = $("pattern").value === "matching";
  return { ds, usePattern,
           pattern: usePattern ? ds.pattern : null };
}
function log(msg) {
  const li = document.createElement("li");
  li.textContent = msg;
  $("log").appendChild(li);
}
function setStatus(msg) { $("status").textContent = "Status: " + msg; }
function showError(msg) {
  const e = $("error");
  e.hidden = !msg;
  e.textContent = msg || "";
}
function hex(bytes) {
  return [...bytes].map(b => b.toString(16).padStart(2, "0")).join(" ");
}
function facet(key, value) {
  const div = document.createElement("div");
  div.className = "facet";
  const k = document.createElement("span");
  k.className = "key"; k.textContent = key;
  div.appendChild(k);
  if (value !== null && typeof value === "object") {
    const entries = Array.isArray(value)
      ? value.map((v, i) => ["[" + i + "]", v])
      : Object.entries(value);
    if (!entries.length) div.appendChild(document.createTextNode("  (empty)"));
    for (const [ck, cv] of entries) div.appendChild(facet(ck, cv));
  } else {
    const v = document.createElement("span");
    v.className = "val";
    v.textContent = " = " + JSON.stringify(value);
    div.appendChild(v);
  }
  return div;
}
function renderShape(data, onlyBranch) {
  const shape = $("shape");
  shape.innerHTML = "";
  shape.classList.remove("folded", "partial");
  for (const [key, value] of Object.entries(data)) {
    if (onlyBranch && key !== onlyBranch) {
      const f = facet(key, "— still folded flat (not materialised)");
      f.classList.add("dim");
      shape.appendChild(f);
    } else {
      shape.appendChild(facet(key, value));
    }
  }
  if (onlyBranch) shape.classList.add("partial");
}
function renderFlat() {
  const flat = $("flat");
  flat.innerHTML = "";
  if (!segments) {
    flat.innerHTML = '<p class="empty">Not folded yet — the shape above is unfolded.</p>';
    return;
  }
  for (const seg of segments) {
    const div = document.createElement("div");
    div.className = "segment" + (seg.corrupt ? " corrupt" : "");
    const head = document.createElement("div");
    head.className = "seg-head";
    head.innerHTML = "";
    const name = document.createElement("span");
    name.textContent = "segment '" + seg.key + "'" +
      (seg.corrupt ? " — CORRUPT (one byte flipped)" : "");
    const size = document.createElement("span");
    size.textContent = seg.bytes.length + " bytes";
    head.append(name, size);
    const hx = document.createElement("div");
    hx.className = "hex";
    hx.textContent = hex(seg.bytes);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "Partial unfold: only '" + seg.key + "'";
    btn.addEventListener("click", () => partialUnfold(seg.key));
    div.append(head, hx, btn);
    flat.appendChild(div);
  }
}
function updateCounters() {
  const { ds, usePattern } = current();
  const json = new TextEncoder().encode(JSON.stringify(ds.data)).length;
  let folded = 0;
  for (const [key, value] of Object.entries(ds.data))
    folded += foldSegment(key, value,
      usePattern ? ds.pattern.fields[key] : null).length;
  $("jsonBytes").textContent = json;
  $("foldedBytes").textContent = folded;
  $("ratio").textContent = (folded / json).toFixed(2) + "×";
  $("patternNote").textContent = usePattern ? ds.label : "none";
  return { json, folded };
}
function setButtons() {
  $("foldBtn").disabled = state === "folded";
  $("unfoldBtn").disabled = !(state === "folded" || state === "partial");
  $("corruptBtn").disabled = state !== "folded";
  $("restoreBtn").disabled = state !== "refused";
}
function reset(message) {
  segments = null;
  state = "unfolded";
  showError("");
  renderShape(current().ds.data);
  renderFlat();
  updateCounters();
  setButtons();
  setStatus(message || "unfolded — the structure is in shape.");
}
function fold() {
  const { ds, usePattern } = current();
  try {
    segments = Object.entries(ds.data).map(([key, value]) => ({
      key, corrupt: false,
      bytes: foldSegment(key, value, usePattern ? ds.pattern.fields[key] : null)
    }));
  } catch (err) {
    showError(err.message);
    setStatus("fold refused — see the error above; nothing was folded.");
    log(err.message);
    return;
  }
  showError("");
  const { json, folded } = updateCounters();
  const shape = $("shape");
  shape.classList.add("folded");
  setStatus("folding along the creases…");
  const finish = () => {
    state = "folded";
    renderFlat();
    setButtons();
    setStatus("folded flat — " + folded + " bytes in " + segments.length +
      " segments, vs " + json + " bytes of JSON (simulation counters). " +
      (usePattern
        ? "Crease pattern '" + ds.label + "' in use: field names and types are not stored."
        : "No pattern: every field name and type is stored in the fold."));
    log("Folded " + Object.keys(ds.data).join(", ") + " → " + folded +
        " bytes (" + (usePattern ? "pattern: " + ds.label : "self-describing") + ").");
  };
  if (reducedMotion()) finish(); else setTimeout(finish, 680);
}
function unfoldAll() {
  if (!segments) return;
  const { ds, usePattern } = current();
  try {
    const out = {};
    for (const seg of segments)
      out[seg.key] = unfoldSegment(seg.key, seg.bytes,
        usePattern ? ds.pattern.fields[seg.key] : null);
    const exact = JSON.stringify(out) === JSON.stringify(ds.data);
    state = "unfolded";
    segments = null;
    showError("");
    renderShape(out);
    renderFlat();
    setButtons();
    setStatus("unfolded fully — round-trip " +
      (exact ? "exact: the shape matches the original value for value."
             : "MISMATCH — this should never happen."));
    log("Unfolded all segments; round-trip exact = " + exact + ".");
  } catch (err) {
    state = "refused";
    showError(err.message);
    renderFlat();
    setButtons();
    setStatus("unfold refused — corrupt folded data; no data returned. " +
      "Restore the clean bytes to continue.");
    log(err.message);
  }
}
function partialUnfold(key) {
  if (!segments) return;
  const { ds, usePattern } = current();
  const seg = segments.find(s => s.key === key);
  try {
    const value = unfoldSegment(key, seg.bytes,
      usePattern ? ds.pattern.fields[key] : null);
    const view = {};
    for (const k of Object.keys(ds.data)) view[k] = k === key ? value : null;
    state = "partial";
    showError("");
    renderShape(view, key);
    setButtons();
    setStatus("partially unfolded — only branch '" + key +
      "' was materialised (" + seg.bytes.length +
      " bytes decoded); the other branches stayed folded flat.");
    log("Partial unfold of '" + key + "' only; other segments untouched.");
  } catch (err) {
    state = "refused";
    showError(err.message);
    setButtons();
    setStatus("partial unfold refused — segment '" + key +
      "' is corrupt; no data returned.");
    log(err.message);
  }
}
function corruptThenUnfold() {
  if (!segments || state !== "folded") return;
  const seg = segments[1] || segments[0];
  const bytes = Uint8Array.from(seg.bytes);
  bytes[7] ^= 0xff; // flip one payload byte
  seg.bytes = bytes;
  seg.corrupt = true;
  renderFlat();
  log("Flipped one byte in segment '" + seg.key + "', then attempted a full unfold.");
  unfoldAll();
}
function restore() {
  const { ds, usePattern } = current();
  segments = Object.entries(ds.data).map(([key, value]) => ({
    key, corrupt: false,
    bytes: foldSegment(key, value, usePattern ? ds.pattern.fields[key] : null)
  }));
  state = "folded";
  showError("");
  renderFlat();
  setButtons();
  setStatus("clean bytes restored — folded flat again, checksums valid. " +
    "Unfold fully or pick one branch.");
  log("Restored clean folded bytes (re-folded from the original structure).");
}

$("foldBtn").addEventListener("click", fold);
$("unfoldBtn").addEventListener("click", unfoldAll);
$("corruptBtn").addEventListener("click", corruptThenUnfold);
$("restoreBtn").addEventListener("click", restore);
$("dataset").addEventListener("change", () => {
  log("Dataset changed; reset to unfolded shape.");
  reset("unfolded — new dataset in shape; fold it when ready.");
});
$("pattern").addEventListener("change", () => {
  const { usePattern, ds } = current();
  log("Crease pattern " + (usePattern
    ? "'" + ds.label + "' selected — field names/types leave the fold."
    : "removed — the fold becomes self-describing."));
  reset(usePattern
    ? "unfolded — crease pattern '" + ds.label + "' selected; fold to see it shrink."
    : "unfolded — no crease pattern; the fold will carry every field name.");
});
document.addEventListener("keydown", e => {
  if (/SELECT|INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
  if (e.key === "f" || e.key === "F") { if (!$("foldBtn").disabled) fold(); }
  if (e.key === "u" || e.key === "U") { if (!$("unfoldBtn").disabled) unfoldAll(); }
});

reset();
log("Demo ready (simulation). Fold the structure, unfold one branch, " +
    "then corrupt a byte and watch the refusal.");
document.getElementById("loading").classList.add("done");
