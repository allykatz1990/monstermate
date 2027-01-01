// gcode-worker.js: turns G-code into lines to draw, in the browser, away from the page.
//
// A plate can be 50 MB and a million moves, so the Pi only hands over the file and this
// reads it byte by byte as it arrives. Each printed line becomes 16 bytes:
//   start x, y, end x, y, z of its top, layer   six 16-bit numbers
//   width, height, kind, part                   four 8-bit numbers
// Lines go into one of two lists, each in printing order:
//   shell   what you can see from outside (outer walls, top and bottom, supports, the whole first layer)
//   inside  what you only see at a cut (inner walls, infill)
// so the page can draw the whole shell, but the inside only near the layer you look at.
"use strict";

const SCALE = 50, SHIFT = 100;         // a stored x is (mm + 100) * 50: steps of 0.02 mm, from -100 to 1210 mm
const BEND = 0.04;                     // mm; a curve's tiny steps become one line if none of them is further off than this

// What slicers call each kind of line: Orca family and PrusaSlicer, then Cura.
const KINDS = [
  { name: "Outer wall", shell: 1, says: ["outer wall", "external perimeter", "thin wall", "wall-outer"] },
  { name: "Inner wall", shell: 0, says: ["inner wall", "perimeter", "wall-inner"] },
  { name: "Overhang", shell: 1, says: ["overhang wall", "overhang perimeter"] },
  { name: "Infill", shell: 0, says: ["sparse infill", "internal infill", "fill"] },
  { name: "Solid infill", shell: 0, says: ["internal solid infill", "solid infill", "floating vertical shell"] },
  { name: "Top surface", shell: 1, says: ["top surface", "top solid infill", "ironing", "skin"] },
  { name: "Bottom surface", shell: 1, says: ["bottom surface"] },
  { name: "Bridge", shell: 1, says: ["bridge", "bridge infill", "external bridge"] },
  { name: "Inside bridge", shell: 0, says: ["internal bridge", "internal bridge infill"] },
  { name: "Gap fill", shell: 0, says: ["gap infill", "gap fill"] },
  { name: "Support", shell: 1, says: ["support", "support interface", "support transition", "support material", "support material interface", "support-interface"] },
  { name: "Skirt and brim", shell: 1, says: ["skirt", "brim", "skirt/brim"] },
  { name: "Prime tower", shell: 1, says: ["prime tower", "wipe tower", "prime-tower"] },
  { name: "Other", shell: 1, says: [] },
];
const OTHER = KINDS.length - 1, SKIP = 255;      // SKIP: purge lines and the slicer's own start and end moves
const KIND = new Map(KINDS.flatMap((k, i) => k.says.map((s) => [s, i])));
KIND.set("custom", SKIP); KIND.set("flush", SKIP);

/** A list that grows by doubling. */
class Lines {
  constructor() { this.n = 0; this.ends = []; this._room(1 << 14); }
  _room(n) {
    const old = this.bytes; this.room = n; this.bytes = new Uint8Array(n * 16); this.words = new Uint16Array(this.bytes.buffer);
    if (old) this.bytes.set(old);
  }
  add(x0, y0, x1, y1, z, layer, w, h, kind, part) {
    if (this.n === this.room) this._room(this.room * 2);
    const i = this.n * 8, j = this.n * 16 + 12, W = this.words, B = this.bytes;
    W[i] = (x0 + SHIFT) * SCALE + 0.5; W[i + 1] = (y0 + SHIFT) * SCALE + 0.5; W[i + 2] = (x1 + SHIFT) * SCALE + 0.5; W[i + 3] = (y1 + SHIFT) * SCALE + 0.5;
    W[i + 4] = z * 100 + 0.5; W[i + 5] = layer;
    B[j] = Math.min(255, w * 100 + 0.5); B[j + 1] = Math.min(255, h * 100 + 0.5); B[j + 2] = kind; B[j + 3] = part;
    this.n++;
  }
}

/** "hull_3.stl_id_1_copy_0" -> hull_3, the same way app/gcode.py does it */
const modelOf = (name) => name.replace(/_id_\d+_copy_\d+$/i, "").replace(/[._](stl|3mf|step|stp|obj|amf)$/i, "");

class Reader {
  /** apart: keep every copy of a model on its own, under the slicer's full name for it (shape-worker.js needs that). */
  constructor({ apart = false } = {}) {
    this.apart = apart; this.rest = new Uint8Array(0); this.text = new TextDecoder();
    this.x = this.y = this.z = this.e = 0; this.relative = false; this.relativeE = false;
    this.width = 0; this.height = 0; this.kind = OTHER; this.typed = false; this.marked = false; this.bed = null;
    this.parts = [""]; this.part = 0;                // part 0: a line that belongs to no part
    this._restart();
  }
  _restart() {
    this.shell = new Lines(); this.inside = new Lines(); this.heights = []; this.open = false;
    this.low = [1e9, 1e9]; this.high = [-1e9, -1e9]; this.top = 0;
  }

  feed(chunk) {
    let b = chunk;
    if (this.rest.length) { b = new Uint8Array(this.rest.length + chunk.length); b.set(this.rest); b.set(chunk, this.rest.length); }
    let i = 0, j;
    while ((j = b.indexOf(10, i)) >= 0) { this._line(b, i, j); i = j + 1; }
    this.rest = b.slice(i);
  }

  end() {
    if (this.rest.length) this._line(this.rest, 0, this.rest.length);
    this._close();
    if (this.heights.length) this._ends();
    return { shell: this.shell, inside: this.inside, heights: this.heights, parts: this.parts, bed: this.bed,
      low: this.low, high: this.high, top: this.top, kinds: KINDS.map((k) => k.name) };
  }

  _line(b, i, j) {
    while (i < j && b[i] <= 32) i++;
    const c = b[i];
    if (c === 71) this._g(b, i + 1, j);                                              // G
    else if (c === 59) this._comment(this.text.decode(b.subarray(i + 1, j)).trim());  // ;
    else if (c === 77 && b[i + 1] === 56) { if (b[i + 2] === 50) this.relativeE = false; else if (b[i + 2] === 51) this.relativeE = true; }   // M82, M83
    else if (c === 69 && j - i > 18 && b[i + 1] === 88) {                            // EXCLUDE_OBJECT_START NAME=..., EXCLUDE_OBJECT_END
      const m = /^EXCLUDE_OBJECT_(START|END)(?:.*?NAME=(\S+))?/.exec(this.text.decode(b.subarray(i, j)));
      if (m) this._onto(m[1] === "START" ? m[2] : "");
    }
  }

  _comment(t) {
    let m;
    if (/^(LAYER_CHANGE|CHANGE_LAYER|LAYER:\s*-?\d+)/.test(t)) {
      this._close();
      if (!this.marked) { this.marked = true; this._restart(); }                     // all before the first layer was the purge line
      this._layer();
    } else if ((m = /^(?:TYPE|FEATURE)\s*:\s*(.+)$/.exec(t))) {
      const k = KIND.get(m[1].trim().toLowerCase());
      this.kind = k === undefined ? OTHER : k;
      if (!this.typed) { this.typed = true; if (!this.marked) { this._close(); this._restart(); } }
    } else if ((m = /^(?:LINE_)?WIDTH\s*:\s*([\d.]+)/.exec(t))) this.width = +m[1];
    else if ((m = /^(?:LAYER_)?HEIGHT\s*:\s*([\d.]+)/.exec(t))) this.height = +m[1];
    else if ((m = /^(start |stop )?printing object (.+?) id:\s*(\d+)(?: copy (\d+))?/.exec(t))) this._onto(m[1] === "stop " ? "" : `${m[2]}_id_${m[3]}_copy_${m[4] || 0}`);
    else if ((m = /^(?:printable_area|bed_shape)\s*=\s*(.+)$/.exec(t))) {
      const p = m[1].split(",").map((s) => s.split("x").map(Number)).filter((s) => s.length === 2 && s.every(Number.isFinite));
      if (p.length > 2) this.bed = [Math.min(...p.map((s) => s[0])), Math.min(...p.map((s) => s[1])), Math.max(...p.map((s) => s[0])), Math.max(...p.map((s) => s[1]))];
    }
  }

  _onto(name) {
    name = (name || "").trim().replace(/^['"]+|['"]+$/g, "");
    if (!this.apart) name = modelOf(name);
    let n = this.parts.indexOf(name);
    if (n < 0) { n = Math.min(this.parts.length, 255); this.parts[n] = name; }
    this.part = n;
  }

  _g(b, i, j) {
    let code = 0, c;
    while (i < j && (c = b[i]) >= 48 && c <= 57) { code = code * 10 + c - 48; i++; }
    if (code === 90) { this.relative = false; this.relativeE = false; return; }
    if (code === 91) { this.relative = true; this.relativeE = true; return; }
    if (code !== 92 && code > 3) return;
    let x = NaN, y = NaN, z = NaN, e = NaN, I = 0, J = 0;
    while (i < j) {
      c = b[i++];
      if (c === 59) break;                                                            // a comment after the move
      if (c < 65) continue;
      let sign = 1, v = 0, some = false;
      if (b[i] === 45) { sign = -1; i++; } else if (b[i] === 43) i++;
      while (i < j && b[i] >= 48 && b[i] <= 57) { v = v * 10 + b[i++] - 48; some = true; }
      if (b[i] === 46) { i++; let d = 0.1; while (i < j && b[i] >= 48 && b[i] <= 57) { v += (b[i++] - 48) * d; d /= 10; some = true; } }
      if (!some) continue;
      v *= sign;
      if (c === 88) x = v; else if (c === 89) y = v; else if (c === 90) z = v; else if (c === 69) e = v; else if (c === 73) I = v; else if (c === 74) J = v;
    }
    if (code === 92) { if (x === x) this.x = x; if (y === y) this.y = y; if (z === z) this.z = z; if (e === e) this.e = e; return; }
    const r = this.relative, x0 = this.x, y0 = this.y;
    const x1 = x === x ? (r ? x0 + x : x) : x0, y1 = y === y ? (r ? y0 + y : y) : y0;
    if (z === z) { const was = this.z; this.z = r ? was + z : z; if (this.z !== was) this._close(); }
    let push = 0;
    if (e === e) { if (this.relativeE) push = e; else { push = e - this.e; this.e = e; } }
    this.x = x1; this.y = y1;
    if (push <= 0 || (x1 === x0 && y1 === y0 && code < 2) || this.kind === SKIP) { if (x1 !== x0 || y1 !== y0) this._close(); return; }
    if (!this.marked && (!this.heights.length || Math.abs(this.z - this.heights[this.heights.length - 1]) > 0.045)) { this._close(); this._layer(); }
    if (code < 2) return this._to(x0, y0, x1, y1);
    // G2 and G3: a piece of a circle around (x0 + I, y0 + J)
    const cx = x0 + I, cy = y0 + J, R = Math.hypot(I, J), a = Math.atan2(y0 - cy, x0 - cx);
    if (R < 0.01) return this._to(x0, y0, x1, y1);
    let turn = Math.atan2(y1 - cy, x1 - cx) - a;
    if (code === 2) { if (turn >= -1e-6) turn -= 2 * Math.PI; } else if (turn <= 1e-6) turn += 2 * Math.PI;
    const n = Math.min(360, Math.max(1, Math.ceil(Math.abs(turn) / (2 * Math.acos(Math.max(0, 1 - 0.03 / R))))));
    let px = x0, py = y0;
    for (let k = 1; k <= n; k++) {
      const last = k === n, qx = last ? x1 : cx + R * Math.cos(a + turn * k / n), qy = last ? y1 : cy + R * Math.sin(a + turn * k / n);
      this._to(px, py, qx, qy); px = qx; py = qy;
    }
  }

  // One printed move. It joins the line before it while every point so far stays within
  // BEND of the longer line: lo and hi are the directions that still allow that.
  _to(x0, y0, x1, y1) {
    const w = this.width || 0.45, h = this.height || 0.2;
    if (!this.open || this.k !== this.kind || this.p !== this.part || Math.abs(this.w - w) > 0.04 || this.h !== h) {
      this._close();
      this.open = true; this.k = this.kind; this.p = this.part; this.w = w; this.h = h; this.at = this.z;
      this._first(x0, y0, x1, y1);
      return;
    }
    const dx = x1 - this.sx, dy = y1 - this.sy, d = Math.hypot(dx, dy);
    if (d > this.d) {
      let a = Math.atan2(dy, dx) - this.a;
      if (a > Math.PI) a -= 2 * Math.PI; else if (a < -Math.PI) a += 2 * Math.PI;
      if (a >= this.lo && a <= this.hi) {
        const s = Math.asin(Math.min(1, BEND / d));
        this.lo = Math.max(this.lo, a - s); this.hi = Math.min(this.hi, a + s); this.lx = x1; this.ly = y1; this.d = d;
        return;
      }
    }
    const fx = this.lx, fy = this.ly;
    this._write();
    this._first(fx, fy, x1, y1);
  }
  _first(x0, y0, x1, y1) {
    this.sx = x0; this.sy = y0; this.lx = x1; this.ly = y1; this.d = Math.hypot(x1 - x0, y1 - y0);
    this.a = Math.atan2(y1 - y0, x1 - x0); this.hi = Math.asin(Math.min(1, BEND / (this.d || 1))); this.lo = -this.hi;
  }
  _close() { if (this.open) { this._write(); this.open = false; } }
  _write() {
    const { sx, sy, lx, ly, low, high } = this, layer = this.heights.length - 1;
    if (this.fresh) { this.heights[layer] = this.at; this.fresh = false; }        // "new layer" is said before the head goes up
    this.top = Math.max(this.top, this.at);
    (KINDS[this.k].shell || !layer ? this.shell : this.inside).add(sx, sy, lx, ly, this.at, layer, this.w, this.h, this.k, this.p);
    if (sx < low[0]) low[0] = sx; if (lx < low[0]) low[0] = lx; if (sy < low[1]) low[1] = sy; if (ly < low[1]) low[1] = ly;
    if (sx > high[0]) high[0] = sx; if (lx > high[0]) high[0] = lx; if (sy > high[1]) high[1] = sy; if (ly > high[1]) high[1] = ly;
  }

  _layer() { if (this.heights.length) this._ends(); this.heights.push(this.z); this.fresh = true; }
  _ends() { this.shell.ends.push(this.shell.n); this.inside.ends.push(this.inside.n); }
}

// --- as a worker: {url} comes in, {share} goes out while it reads, then {plate} or {error} ---
if (typeof self !== "undefined" && self.postMessage && !self.document && !self.borrowed) self.onmessage = async ({ data }) => {
  try {
    const r = await fetch(data.url);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Error ${r.status}`);
    const size = +r.headers.get("content-length") || 0, from = r.body.getReader(), reader = new Reader();
    let got = 0, told = 0;
    for (;;) {
      const { done, value } = await from.read();
      if (done) break;
      reader.feed(value); got += value.length;
      if (got - told > 1e6) { told = got; self.postMessage({ share: size ? got / size : 0, got }); }
    }
    const p = reader.end();
    for (const k of ["shell", "inside"]) p[k] = { n: p[k].n, ends: p[k].ends, bytes: p[k].bytes.slice(0, p[k].n * 16).buffer };
    self.postMessage({ plate: p }, [p.shell.bytes, p.inside.bytes]);
  } catch (e) { self.postMessage({ error: e.message || String(e) }); }
};
if (typeof module !== "undefined") module.exports = { Reader, KINDS, SCALE, SHIFT, modelOf };      // for the tests
