// layout.js: put parts on as few beds as it can find room for.
// Seen from above, everything is a grid of 1 mm squares. A part may be spun on the bed in
// quarter turns. It is never tipped: the face that was designed to lie on the bed stays there.
"use strict";

const LAYOUT = (() => {
  // A part's outline as a grid: rows of [from, to, from, to...]. Holes are filled, so nothing ends up inside a ring.
  function grid(rows, size) {
    const h = rows.length, w = Math.max(1, Math.ceil(size[0] - 0.05), ...rows.map((r) => r[r.length - 1] || 0)), cells = new Uint8Array(w * h);
    rows.forEach((r, y) => { for (let i = 0; i < r.length; i += 2) cells.fill(1, y * w + r[i], y * w + r[i + 1]); });
    const out = new Uint8Array(w * h), todo = [];
    const see = (x, y) => { const i = y * w + x; if (x >= 0 && y >= 0 && x < w && y < h && !cells[i] && !out[i]) { out[i] = 1; todo.push(x, y); } };
    for (let x = 0; x < w; x++) { see(x, 0); see(x, h - 1); }
    for (let y = 0; y < h; y++) { see(0, y); see(w - 1, y); }
    while (todo.length) { const y = todo.pop(), x = todo.pop(); see(x + 1, y); see(x - 1, y); see(x, y + 1); see(x, y - 1); }
    for (let i = 0; i < cells.length; i++) if (!out[i]) cells[i] = 1;
    return { w, h, cells };
  }
  const spin = ({ w, h, cells }) => {                                   // a quarter turn, counterclockwise
    const out = new Uint8Array(w * h);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (cells[y * w + x]) out[x * h + (h - 1 - y)] = 1;
    return { w: h, h: w, cells: out };
  };
  const runs = ({ w, h, cells }) => Array.from({ length: h }, (_, y) => {
    const r = []; for (let x = 0, was = 0; x <= w; x++) { const on = x < w ? cells[y * w + x] : 0; if (on !== was) { r.push(x); was = on; } } return r;
  });
  const inside = (pts, x, y) => { let n = false; for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) { const [a, b] = pts[i], [c, d] = pts[j]; if ((b > y) !== (d > y) && x < (c - a) * (y - b) / (d - b) + a) n = !n; } return n; };

  // An empty bed: 1 where nothing may go. bed.shape and bed.exclude are outlines in mm from the printer's profile.
  function empty(bed, edge) {
    const [w, h] = bed.size.map(Math.floor), taken = new Uint8Array(w * h), [ox, oy] = bed.low || [0, 0];
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const px = x + .5 + ox, py = y + .5 + oy;
      if (x < edge || y < edge || x >= w - edge || y >= h - edge || (bed.shape && !inside(bed.shape, px, py)) || (bed.exclude || []).some((e) => e.length > 2 && inside(e, px, py))) taken[y * w + x] = 1;
    }
    return { w, h, taken, next: null, parts: [] };
  }
  // For every square, where the next taken one to its right is. A look at one number then tells if a whole run is free.
  function scan(b) {
    b.next = new Uint16Array(b.w * b.h);
    for (let y = 0; y < b.h; y++) for (let x = b.w - 1, n = b.w; x >= 0; x--) { if (b.taken[y * b.w + x]) n = x; b.next[y * b.w + x] = n; }
  }
  function spot(b, t) {                                                // the lowest free place, then the one most to the left
    if (!b.next) scan(b);
    for (let y = 0; y + t.h <= b.h; y++) for (let x = 0; x + t.w <= b.w;) {
      let skip = 0;
      for (let r = 0; r < t.h && !skip; r++) {
        const line = t.runs[r], at = (y + r) * b.w;
        for (let i = 0; i < line.length; i += 2) if (b.next[at + x + line[i]] < x + line[i + 1]) { skip = Math.max(1, b.next[at + x + line[i]] - x - line[i] + 1); break; }
      }
      if (!skip) return [x, y];
      x += skip;
    }
    return null;
  }
  function put(b, t, x, y, gap) {
    for (let r = 0; r < t.h; r++) for (let d = -gap; d <= gap; d++) {
      const yy = y + r + d, wide = Math.ceil(Math.sqrt(gap * gap - d * d)); if (yy < 0 || yy >= b.h) continue;
      for (let i = 0; i < t.runs[r].length; i += 2) b.taken.fill(1, yy * b.w + Math.max(0, x + t.runs[r][i] - wide), yy * b.w + Math.min(b.w, x + t.runs[r][i + 1] + wide));
    }
    b.next = null;
  }

  function turns(part) {
    let g = grid(part.rows, part.size); const out = [];
    for (let q = 0; q < 4; q++) { out.push({ q, w: g.w, h: g.h, runs: runs(g), area: g.cells.reduce((a, c) => a + c, 0) }); g = spin(g); }
    return out;
  }
  const place = (b, t, [x, y], part, gap) => { put(b, t, x, y, gap); b.parts.push({ id: part.id, mirror: !!part.mirror, spin: t.q * 90, x, y, w: t.w, h: t.h, runs: t.runs }); };

  function onto(beds, part, bed, gap, edge, fresh) {                       // the first bed with room, or a new one
    for (const b of beds) {
      let best = null;
      for (const t of part.turns) { const at = spot(b, t); if (at && (!best || at[1] + t.h < best.at[1] + best.t.h)) best = { t, at }; }
      if (best) return place(b, best.t, best.at, part, gap), true;
    }
    const b = fresh();
    for (const t of part.turns) { const at = spot(b, t); if (at) { beds.push(b); return place(b, t, at, part, gap), true; } }
    const bare = empty(bed, 0);                                          // it only fits right up to the edge: alone, in the middle
    for (const t of part.turns) if (spot(bare, t)) { const at = [Math.floor((bare.w - t.w) / 2), Math.floor((bare.h - t.h) / 2)]; bare.taken.fill(1); beds.push(bare); return place(bare, t, at, part, gap), true; }
    return false;
  }

  // Everything on a bed moves to its middle together: the corners are the coldest spot, and a brim needs room.
  function middle(b, blank) {
    const lo = (k) => Math.min(...b.parts.map((p) => p[k])), hi = (k, s) => Math.max(...b.parts.map((p) => p[k] + p[s]));
    const dx = Math.floor((b.w - hi("x", "w") - lo("x")) / 2), dy = Math.floor((b.h - hi("y", "h") - lo("y")) / 2);
    const free = b.parts.every((p) => p.runs.every((line, r) => { for (let i = 0; i < line.length; i += 2) for (let x = line[i]; x < line[i + 1]; x++) if (blank.taken[(p.y + dy + r) * b.w + p.x + dx + x]) return false; return true; }));
    if (free) for (const p of b.parts) { p.x += dx; p.y += dy; }
  }

  /*
    parts: [{id, rows, size, count, mirrored, group, first, pack}]: count as it is and mirrored ones besides. Only parts of one group (the material) share a bed.
    "first" ones (test pieces) get the first bed to themselves; one without "pack" gets its own, with its copies.
    Gives {beds: [{group, first, w, h, parts: [{id, mirror, spin, x, y, w, h, runs}]}], out: [ids that fit nowhere]}.
  */
  function pack(parts, bed, gap, edge) {
    const beds = [], out = new Set(), blank = empty(bed, edge), fresh = () => ({ ...blank, taken: blank.taken.slice(), next: null, parts: [] });
    parts = parts.flatMap((p) => {
      const wide = Math.max(Math.ceil(p.size[0] - 0.05), ...p.rows.map((r) => r[r.length - 1] || 0)), flip = (r) => r.map((_, i) => wide - r[r.length - 1 - i]);
      return [p, { ...p, count: p.mirrored || 0, mirror: true, rows: p.rows.map(flip) }].filter((x) => x.count > 0).map((x) => ({ ...x, turns: turns(x) }));
    });
    const tries = [(p) => p.turns[0].area, (p) => Math.max(p.turns[0].w, p.turns[0].h), (p) => p.turns[0].w * p.turns[0].h];
    const some = (list, more) => {
      let best = null;
      for (const big of list.length > 1 ? tries : tries.slice(0, 1)) {       // biggest first, by three measures of big
        const mine = [], not = [];
        for (const p of [...list].sort((a, b) => big(b) - big(a))) for (let i = 0; i < p.count; i++) if (!onto(mine, p, bed, gap, edge, fresh)) { not.push(p.id); break; }
        if (!best || mine.length < best.mine.length) best = { mine, not };
      }
      if (!best) return;
      best.not.forEach((id) => out.add(id)); beds.push(...best.mine.map((b) => ({ ...more, parts: b.parts })));
    };
    for (const group of [...new Set(parts.map((p) => p.group))]) {
      const mine = parts.filter((p) => p.group === group), together = mine.filter((p) => p.pack);
      some(together.filter((p) => p.first), { group, first: true });
      some(together.filter((p) => !p.first), { group });
      for (const id of new Set(mine.filter((p) => !p.pack).map((p) => p.id))) { const own = mine.filter((p) => p.id === id); some(own, { group, first: own[0].first }); }
    }
    for (const b of beds) middle(Object.assign(b, { w: blank.w, h: blank.h }), blank);
    beds.sort((a, b) => (b.first ? 1 : 0) - (a.first ? 1 : 0));
    return { beds, out: [...out] };
  }
  return { pack };
})();
if (typeof module !== "undefined") module.exports = LAYOUT;               // for the tests
