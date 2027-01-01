// shape-worker.js: does an STL have the shape that was printed, and was it mirrored?
//
// The G-code says "deck_1_side" for a left and for a right one alike, because the slicer
// mirrors a part without giving it a new name. Slicing the STL again would then make two
// left ones. So this looks at the shapes, in the browser, away from the page:
//   1. Seen from above, how is the outline turned? Every direction is tried, as it is and
//      mirrored, and the few that fit are kept.
//   2. For those, two height maps are compared, one from the printed lines and one from
//      the STL: how high the top is at every millimeter, and how low the bottom.
// Infill and walls don't matter for either, so it works for any slicer settings.
// What it can't see: a difference that is only inside the part.
"use strict";
if (typeof importScripts === "function") { self.borrowed = true; importScripts(`gcode-worker.js${self.location.search}`); }
const G = typeof module !== "undefined" ? require("./gcode-worker.js") : { Reader, KINDS, SCALE, SHIFT, modelOf };

const CELL = 1;                         // mm
const OUTLINE = 1.5;                    // mm an outline may be off; slicers simplify theirs
const HEIGHT = 0.75;                    // mm a height may be off; layers can be 0.3 mm
const same = (d) => d.share <= 0.03 || (d.bad <= 120 && d.share <= 0.08);    // a few cells always differ, most of all on small round parts
const NOT_PART = new Set(["Support", "Skirt and brim", "Prime tower"]);

// --- shapes ---------------------------------------------------------------------------------

/** An STL's triangles as x, y, z, x, y, z..., standing on the bed. */
function readStl(buffer) {
  const v = new DataView(buffer), n = buffer.byteLength >= 84 ? v.getUint32(80, true) : 0;
  let t;
  if (n && buffer.byteLength === 84 + 50 * n) {
    t = new Float32Array(n * 9);
    for (let i = 0; i < n; i++) for (let k = 0; k < 9; k++) t[i * 9 + k] = v.getFloat32(84 + i * 50 + 12 + k * 4, true);
  } else {
    const all = [...new TextDecoder().decode(buffer).matchAll(/vertex\s+(\S+)\s+(\S+)\s+(\S+)/gi)];
    if (!all.length || all.length % 3) throw new Error("This STL can't be read");
    t = new Float32Array(all.length * 3); all.forEach((m, i) => { t[i * 3] = +m[1]; t[i * 3 + 1] = +m[2]; t[i * 3 + 2] = +m[3]; });
  }
  let low = Infinity; for (let i = 2; i < t.length; i += 3) low = Math.min(low, t[i]);
  for (let i = 2; i < t.length; i += 3) t[i] -= low;
  return t;
}

/** The outline seen from above, as if a rubber band went around it. points: x, y, x, y... */
function hull(points) {
  const p = []; for (let i = 0; i < points.length; i += 2) p.push([points[i], points[i + 1]]);
  p.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const turn = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (list) => { const h = []; for (const q of list) { while (h.length > 1 && turn(h[h.length - 2], h[h.length - 1], q) <= 0) h.pop(); h.push(q); } h.pop(); return h; };
  return [...half(p), ...half(p.slice().reverse())];
}

/** How far the outline reaches in each of 360 directions, from its own middle (the middle of its area). */
function reach(h) {
  let A = 0, X = 0, Y = 0;
  h.forEach((a, i) => { const b = h[(i + 1) % h.length], c = a[0] * b[1] - b[0] * a[1]; A += c; X += (a[0] + b[0]) * c; Y += (a[1] + b[1]) * c; });
  const mx = X / (3 * A), my = Y / (3 * A), r = new Float32Array(360);
  for (let d = 0; d < 360; d++) { const c = Math.cos(d * Math.PI / 180), s = Math.sin(d * Math.PI / 180); let m = -Infinity; for (const [x, y] of h) m = Math.max(m, (x - mx) * c + (y - my) * s); r[d] = m; }
  return { r, mx, my };
}

/** The turns, in degrees, that bring outline b onto outline a. */
function turns(a, b) {
  const off = new Float32Array(360);
  for (let t = 0; t < 360; t++) { let m = 0; for (let d = 0; d < 360; d += 3) m = Math.max(m, Math.abs(a.r[d] - b.r[(d - t + 360) % 360])); off[t] = m; }
  return [...off.keys()].filter((t) => off[t] <= OUTLINE && off[t] <= off[(t + 1) % 360] && off[t] < off[(t + 359) % 360]).sort((x, y) => off[x] - off[y]).slice(0, 8);
}

// --- height maps --------------------------------------------------------------------------------

/** A square map around a middle point: the highest top and the lowest bottom in every cell. NaN where there's nothing. */
function empty(half) { const n = Math.ceil(half / CELL) * 2 + 3, t = new Float32Array(n * n).fill(NaN); return { n, top: t, low: t.slice() }; }

function printedMap(lines, mx, my, half) {
  const m = empty(half), o = (m.n - 1) / 2;
  for (const { x0, y0, x1, y1, z, h } of lines) {
    const steps = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / (CELL / 2)));
    for (let s = 0; s <= steps; s++) {
      const i = Math.round((x0 + (x1 - x0) * s / steps - mx) / CELL + o) + m.n * Math.round((y0 + (y1 - y0) * s / steps - my) / CELL + o);
      if (!(m.top[i] >= z)) m.top[i] = z;
      if (!(m.low[i] <= z - h)) m.low[i] = z - h;
    }
  }
  return m;
}

function stlMap(t, mx, my, half, turn, flip) {
  const m = empty(half), o = (m.n - 1) / 2, c = Math.cos(turn * Math.PI / 180), s = Math.sin(turn * Math.PI / 180), P = new Float64Array(9);
  for (let i = 0; i < t.length; i += 9) {
    for (let k = 0; k < 9; k += 3) { const x = (flip ? -t[i + k] : t[i + k]) - mx, y = t[i + k + 1] - my; P[k] = (x * c - y * s) / CELL + o; P[k + 1] = (x * s + y * c) / CELL + o; P[k + 2] = t[i + k + 2]; }
    const [ax, ay, az, bx, by, bz, cx, cy, cz] = P, area = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
    if (Math.abs(area) < 1e-6) continue;                                            // an upright wall: seen from above it's a line
    for (let y = Math.max(0, Math.ceil(Math.min(ay, by, cy))); y <= Math.min(m.n - 1, Math.max(ay, by, cy)); y++)
      for (let x = Math.max(0, Math.ceil(Math.min(ax, bx, cx))); x <= Math.min(m.n - 1, Math.max(ax, bx, cx)); x++) {
        const u = ((x - ax) * (cy - ay) - (y - ay) * (cx - ax)) / area, v = ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / area;
        if (u < -1e-9 || v < -1e-9 || u + v > 1 + 1e-9) continue;
        const z = az + u * (bz - az) + v * (cz - az), j = x + m.n * y;
        if (!(m.top[j] >= z)) m.top[j] = z;
        if (!(m.low[j] <= z)) m.low[j] = z;
      }
  }
  return m;
}

/**
 * In how many cells the two differ. The heights in a cell of one may lie anywhere between those
 * around the same spot in the other: edges never fall exactly alike, and on a steep side the
 * height changes a lot within one millimeter.
 */
function differ(a, b) {
  const n = a.n, around = [0, 1, -1, n, -n, n + 1, n - 1, 1 - n, -n - 1]; let bad = 0, all = 0;
  const near = (p, q, i) => {
    let lo = Infinity, hi = -Infinity, gap = false;
    for (const d of around) { const w = q[i + d]; if (Number.isNaN(w)) gap = true; else { if (w < lo) lo = w; if (w > hi) hi = w; } }
    return Number.isNaN(p[i]) ? gap : p[i] >= lo - HEIGHT && p[i] <= hi + HEIGHT;
  };
  for (let y = 1; y < n - 1; y++) for (let x = 1; x < n - 1; x++) {
    const i = x + n * y; if (Number.isNaN(a.top[i]) && Number.isNaN(b.top[i])) continue;
    all++;
    if (!near(a.top, b.top, i) || !near(b.top, a.top, i) || !near(a.low, b.low, i) || !near(b.low, a.low, i)) bad++;
  }
  return { bad, share: all ? bad / all : 1 };
}

// --- putting it together ---------------------------------------------------------------------------

/** The printed lines of every single part on the plate: [{model, lines, hull}] */
function printed(plate) {
  const out = plate.parts.map((name) => ({ model: G.modelOf(name), lines: [] }));
  for (const list of [plate.shell, plate.inside]) for (let i = 0; i < list.n; i++) {
    const w = i * 8, b = i * 16 + 12, part = list.bytes[b + 3], W = list.words;
    if (!part || NOT_PART.has(plate.kinds[list.bytes[b + 2]])) continue;
    out[part].lines.push({ x0: W[w] / G.SCALE - G.SHIFT, y0: W[w + 1] / G.SCALE - G.SHIFT, x1: W[w + 2] / G.SCALE - G.SHIFT, y1: W[w + 3] / G.SCALE - G.SHIFT, z: W[w + 4] / 100, h: list.bytes[b + 1] / 100 });
  }
  return out.filter((o) => o.lines.length && !/wipe.?tower/i.test(o.model));
}

/** One printed part against one STL: {as_is, mirrored}, each the best {bad, share} or null when no turn fits. */
function compare(part, stl) {
  if (!part.reach) {
    const xy = new Float32Array(part.lines.length * 4); part.lines.forEach((l, i) => xy.set([l.x0, l.y0, l.x1, l.y1], i * 4));
    part.reach = reach(hull(xy)); for (let d = 0; d < 360; d++) part.reach.r[d] += 0.2;                // the middle of a line is half its width inside the edge
    part.half = Math.max(...part.reach.r) + 2; part.map = printedMap(part.lines, part.reach.mx, part.reach.my, part.half); part.lines = null;
  }
  const out = {};
  for (const [key, flip] of [["as_is", false], ["mirrored", true]]) {
    const side = stl[key] ||= (() => { const xy = new Float32Array(stl.t.length / 3 * 2); for (let i = 0; i < xy.length / 2; i++) { xy[i * 2] = flip ? -stl.t[i * 3] : stl.t[i * 3]; xy[i * 2 + 1] = stl.t[i * 3 + 1]; } return reach(hull(xy)); })();
    out[key] = null;
    for (const t of turns(part.reach, side)) {
      const d = differ(part.map, stlMap(stl.t, side.mx, side.my, part.half, t, flip));
      if (!out[key] || d.bad < out[key].bad) out[key] = d;
    }
  }
  return out;
}

/**
 * For every single part printed: {model, stl, mirrored, fits, sure}
 *   stl     the one of its STLs that fits best (they share a name)
 *   fits    the shape is the one that was printed
 *   sure    one way fits clearly better than the other. Not sure and fits: it's the same both ways
 */
function judge(plate, stls) {
  return printed(plate).map((part) => {
    let best = null;
    for (const id of stls.for[part.model] || []) {
      const c = compare(part, stls.all[id]), a = c.as_is || { bad: Infinity, share: 1 }, m = c.mirrored || { bad: Infinity, share: 1 };
      const less = (x, y) => x.bad + Math.max(25, x.bad * 0.2) < y.bad, mirrored = less(m, a), low = mirrored ? m : a;
      if (!best || low.share < best.share) best = { model: part.model, stl: id, mirrored, share: low.share, fits: same(low), sure: mirrored || less(a, m) };
    }
    return best || { model: part.model, stl: null, mirrored: false, fits: false, sure: false, share: 1 };
  });
}

// --- as a worker: {gcode, stls: {id: url}, for: {model: [ids]}} comes in, {parts} or {error} goes out ---
if (typeof self !== "undefined" && self.postMessage && !self.document) self.onmessage = async ({ data }) => {
  const get = async (url) => { const r = await fetch(url); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Error ${r.status}`); return r.arrayBuffer(); };
  try {
    const reader = new G.Reader({ apart: true }), all = {};
    reader.feed(new Uint8Array(await get(data.gcode)));
    for (const [id, url] of Object.entries(data.stls)) all[id] = { t: readStl(await get(url)) };
    self.postMessage({ parts: judge(reader.end(), { all, for: data.for }) });
  } catch (e) { self.postMessage({ error: e.message || String(e) }); }
};
if (typeof module !== "undefined") module.exports = { readStl, judge, compare, printed };
