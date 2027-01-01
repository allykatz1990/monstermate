// viewer.js: the 3D view of a sliced plate. Plain WebGL 2, no library.
//
// gcode-worker.js reads the file and hands back the printed lines. Here every line is one
// copy of the same small shape, a bead with four sides, which the graphics chip stretches
// between the line's two ends. That way a million lines are one drawing command.
// Nothing is drawn while nothing changes, so an open view doesn't drain a phone.
"use strict";

// --- a little matrix math (column by column, as WebGL wants it) -------------------------
const mul = (a, b) => { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k]; return o; };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot3 = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a) => { const n = Math.hypot(...a) || 1; return a.map((x) => x / n); };
function lens(deg, wide, near, far) {
  const f = 1 / Math.tan(deg * Math.PI / 360);
  return new Float32Array([f / wide, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0]);
}
function looking(eye, at, right, up) {
  const back = unit(eye.map((v, i) => v - at[i]));
  return new Float32Array([right[0], up[0], back[0], 0, right[1], up[1], back[1], 0, right[2], up[2], back[2], 0, -dot3(right, eye), -dot3(up, eye), -dot3(back, eye), 1]);
}

// --- what runs on the graphics chip ------------------------------------------------------
const BEADS = [`#version 300 es
  precision highp float; precision highp int;
  layout(location=0) in vec3 corner;     // which end (0 or 1), and where around the bead (side, up)
  layout(location=1) in vec4 ends;       // x, y of both ends
  layout(location=2) in vec2 level;      // z of the top, layer
  layout(location=3) in vec4 what;       // width, height, kind, part
  uniform mat4 cam; uniform vec3 pal[32]; uniform int by; uniform vec3 plain; uniform float top; uniform vec3 back; uniform float zoom;
  out vec3 shade; out vec3 facing; flat out vec3 overall; out float detail;
  void main() {
    vec4 e = ends / 50.0 - 100.0;
    vec2 way = e.zw - e.xy; float long_ = length(way); way = long_ > 0.0 ? way / long_ : vec2(1.0, 0.0);
    vec2 side = vec2(-way.y, way.x), size = what.xy / 100.0;
    vec2 p = mix(e.xy, e.zw, corner.x) + way * (corner.x * 2.0 - 1.0) * size.x * 0.3 + side * corner.y * size.x * 0.5;
    gl_Position = cam * vec4(p, level.x / 100.0 - size.y * 0.5 + corner.z * size.y * 0.5, 1.0);
    facing = vec3(side * corner.y, corner.z);
    // From far away a bead is smaller than a pixel, and its roundness would only be noise.
    // Then the whole surface it's part of is lit instead: a wall, or a top.
    bool lies = what.z > 2.5 && what.z < 9.5;
    overall = lies ? vec3(0.0, 0.0, back.z < 0.0 ? -1.0 : 1.0) : vec3(side * (dot(side, back.xy) < 0.0 ? -1.0 : 1.0), 0.0);
    detail = smoothstep(1.5, 6.0, size.y * zoom / gl_Position.w);
    int n = int((by == 1 ? what.w : what.z) + 0.5);
    shade = by == 2 ? plain : pal[n % 32];
    if (top >= 0.0 && level.y < top - 0.5) shade *= 0.72;      // at a cut, the layer you picked stands out
  }`, `#version 300 es
  precision mediump float;
  in vec3 shade; in vec3 facing; flat in vec3 overall; in float detail; out vec4 color;
  void main() {
    vec3 n = normalize(mix(overall, normalize(facing), 0.12 + 0.88 * detail));
    float light = 0.34 + (n.z < 0.0 ? -0.25 : 0.16) * n.z + 0.48 * max(dot(n, vec3(0.44, -0.62, 0.65)), 0.0) + 0.22 * max(dot(n, vec3(-0.80, 0.50, 0.33)), 0.0);
    color = vec4(shade * light * 1.18, 1.0);
  }`];
const GRID = [`#version 300 es
  layout(location=0) in vec3 at; uniform mat4 cam; out float strong;
  void main() { gl_Position = cam * vec4(at.xy, -0.02, 1.0); strong = at.z; }`, `#version 300 es
  precision mediump float; in float strong; out vec4 color;
  void main() { color = vec4(vec3(0.16, 0.19, 0.22) + strong * 0.16, 1.0); }`];

const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
// In the order of KINDS in gcode-worker.js, close to what the slicer's own preview uses.
const KIND_COLORS = ["#ff7d38", "#ffe64d", "#4a6bff", "#b03029", "#9654cc", "#f04040", "#6676e0", "#4d80ba", "#5f8fc0", "#f2f2f2", "#3fbf5a", "#2e9e8f", "#b0e0a0", "#b8c0c8"];
const PART_COLORS = ["#8a949e", "#6db3f2", "#ffb74d", "#3ddc84", "#e57ac0", "#f2e06d", "#9b8cff", "#ff8a70", "#5ad1c8", "#c5d86d", "#d9a679", "#8fb8de"];
const partColor = (n) => n ? PART_COLORS[1 + (n - 1) % (PART_COLORS.length - 1)] : PART_COLORS[0];

class PlateView {
  constructor(canvas) {
    const gl = canvas.getContext("webgl2", { antialias: true, alpha: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("This browser can't show 3D. Try another one, or turn on its graphics acceleration.");
    Object.assign(this, { canvas, gl, plate: null, upTo: 0, by: 0, plain: [0.85, 0.87, 0.9], moving: false, asked: false,
      small: matchMedia("(pointer: coarse)").matches });
    this.beads = this._program(BEADS); this.grid = this._program(GRID);
    // the bead: 4 corners around each of its 2 ends, 8 triangles
    this.corners = this._buffer(gl.ARRAY_BUFFER, new Float32Array([0, 1].flatMap((end) => [[1, 0], [0, 1], [-1, 0], [0, -1]].flatMap(([s, u]) => [end, s, u]))));
    this.faces = this._buffer(gl.ELEMENT_ARRAY_BUFFER, new Uint8Array([0, 1, 2, 3].flatMap((i) => { const j = (i + 1) % 4; return [i, j, i + 4, j, j + 4, i + 4]; })));
    gl.enable(gl.DEPTH_TEST);
    gl.clearColor(0.055, 0.065, 0.075, 1);
    new ResizeObserver(() => this.draw()).observe(canvas);
    canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); this.lost = true; if (this.onlost) this.onlost(); });
    this._hands();
  }

  _program([v, f]) {
    const gl = this.gl, p = gl.createProgram();
    for (const [type, text] of [[gl.VERTEX_SHADER, v], [gl.FRAGMENT_SHADER, f]]) { const s = gl.createShader(type); gl.shaderSource(s, text); gl.compileShader(s); gl.attachShader(p, s); }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(`The 3D view didn't start: ${gl.getProgramInfoLog(p)}`);
    return new Proxy({ p }, { get: (o, k) => k in o ? o[k] : (o[k] = gl.getUniformLocation(p, k)) });
  }
  _buffer(type, data) { const gl = this.gl, b = gl.createBuffer(); gl.bindBuffer(type, b); gl.bufferData(type, data, gl.STATIC_DRAW); return b; }

  show(plate) {
    const gl = this.gl;
    this.clear();
    for (const k of ["shell", "inside"]) { plate[k].buffer = this._buffer(gl.ARRAY_BUFFER, plate[k].bytes); plate[k].bytes = null; }     // it lives on the graphics chip now
    const [x0, y0, x1, y1] = plate.bed || [Math.min(0, plate.low[0]), Math.min(0, plate.low[1]), Math.max(plate.high[0], 100), Math.max(plate.high[1], 100)], lines = [];
    for (let x = Math.ceil(x0 / 10) * 10; x <= x1; x += 10) lines.push(x, y0, +(x % 50 === 0), x, y1, +(x % 50 === 0));
    for (let y = Math.ceil(y0 / 10) * 10; y <= y1; y += 10) lines.push(x0, y, +(y % 50 === 0), x1, y, +(y % 50 === 0));
    plate.middle = [(x0 + x1) / 2, (y0 + y1) / 2, plate.top / 2];          // a ball around the bed and everything on it
    plate.reach = Math.hypot(Math.max(x1, plate.high[0]) - Math.min(x0, plate.low[0]), Math.max(y1, plate.high[1]) - Math.min(y0, plate.low[1]), plate.top) / 2 + 1;
    plate.grid = { n: lines.length / 3, buffer: this._buffer(gl.ARRAY_BUFFER, new Float32Array(lines)) };
    this.plate = plate; this.upTo = plate.heights.length;
    this.home();
  }
  clear() {
    if (this.plate) for (const k of ["shell", "inside", "grid"]) this.gl.deleteBuffer(this.plate[k].buffer);
    this.plate = null; this.draw();
  }
  home() {
    const p = this.plate; if (!p) return;
    this.at = [(p.low[0] + p.high[0]) / 2, (p.low[1] + p.high[1]) / 2, p.top / 2];
    this.size = Math.max(10, Math.hypot(p.high[0] - p.low[0], p.high[1] - p.low[1], p.top));
    this.far = this.size * 1.85; this.turn = -0.6; this.tilt = 0.5;
    this.draw();
  }

  draw() {
    if (this.asked) return;
    this.asked = true;
    requestAnimationFrame(() => { this.asked = false; if (!this.lost) this._draw(); });
  }

  _axes() {
    const { turn, tilt } = this, back = [Math.sin(turn) * Math.cos(tilt), -Math.cos(turn) * Math.cos(tilt), Math.sin(tilt)];
    const right = [Math.cos(turn), Math.sin(turn), 0];
    return { back, right, up: cross(back, right) };
  }

  _draw() {
    const gl = this.gl, c = this.canvas, p = this.plate;
    const dense = Math.min(devicePixelRatio || 1, this.moving && this.small ? 1.5 : 2), W = Math.round(c.clientWidth * dense), H = Math.round(c.clientHeight * dense);
    if (!W || !H) return;                                   // the tab is hidden
    if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    gl.viewport(0, 0, W, H); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!p) return;
    const { back, right, up } = this._axes(), eye = this.at.map((v, i) => v + back[i] * this.far);
    // The nearest and farthest thing in sight. Kept tight, because depth is stored in steps and a layer is only 0.2 mm.
    const away = Math.hypot(...eye.map((v, i) => v - p.middle[i])), reach = away + p.reach, deg = Math.min(70, Math.max(35, 35 * H / W)), view = mul(lens(deg, W / H, Math.max(reach / 4000, away - p.reach), reach), looking(eye, this.at, right, up));

    for (const i of [1, 2, 3]) gl.disableVertexAttribArray(i);
    gl.useProgram(this.grid.p); gl.uniformMatrix4fv(this.grid.cam, false, view);
    gl.bindBuffer(gl.ARRAY_BUFFER, p.grid.buffer); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0); gl.enableVertexAttribArray(0); gl.vertexAttribDivisor(0, 0);
    gl.drawArrays(gl.LINES, 0, p.grid.n);

    const b = this.beads, last = this.upTo - 1;
    gl.useProgram(b.p); gl.uniformMatrix4fv(b.cam, false, view);
    gl.uniform3fv(b["pal"], new Float32Array(Array.from({ length: 32 }, (_, i) => rgb(this.by === 1 ? partColor(i) : KIND_COLORS[i] || "#b8c0c8")).flat()));
    gl.uniform3fv(b.back, back); gl.uniform1f(b.zoom, H / 2 / Math.tan(deg * Math.PI / 360));
    gl.uniform1i(b.by, this.by); gl.uniform3fv(b.plain, this.plain); gl.uniform1f(b.top, this.upTo < p.heights.length ? last : -1);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.corners); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.faces);
    this._lines(p.shell, 0, p.shell.ends[last]);
    // The inside is hidden except near the top: go down as many layers as this device draws smoothly.
    const most = (this.small ? 250000 : 900000) / (this.moving ? 3 : 1), end = p.inside.ends[last];
    let from = last;
    while (from > 0 && end - (from > 1 ? p.inside.ends[from - 2] : 0) <= most) from--;
    this._lines(p.inside, from ? p.inside.ends[from - 1] : 0, end);
  }
  _lines(list, from, to) {
    if (to <= from) return;
    const gl = this.gl, at = from * 16;
    gl.bindBuffer(gl.ARRAY_BUFFER, list.buffer);
    gl.vertexAttribPointer(1, 4, gl.UNSIGNED_SHORT, false, 16, at); gl.vertexAttribPointer(2, 2, gl.UNSIGNED_SHORT, false, 16, at + 8); gl.vertexAttribPointer(3, 4, gl.UNSIGNED_BYTE, false, 16, at + 12);
    for (const i of [1, 2, 3]) { gl.enableVertexAttribArray(i); gl.vertexAttribDivisor(i, 1); }
    gl.drawElementsInstanced(gl.TRIANGLES, 24, gl.UNSIGNED_BYTE, 0, to - from);
  }

  // One finger or the left button turns it. Two fingers, or the right button, move it. Pinch or wheel zooms.
  _hands() {
    const c = this.canvas, down = new Map();
    const rest = () => { clearTimeout(this.later); this.later = setTimeout(() => { this.moving = false; this.draw(); }, 180); };
    const slide = (dx, dy) => {
      const { right, up } = this._axes(), k = this.far * 2 * Math.tan(Math.PI * 17.5 / 180) / c.clientHeight;
      this.at = this.at.map((v, i) => v - right[i] * dx * k + up[i] * dy * k);
    };
    const zoom = (k) => { this.far = Math.min(this.size * 6, Math.max(this.size * 0.04, this.far * k)); };
    const middle = () => { const [a, b] = [...down.values()]; return b ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, d: Math.hypot(a.x - b.x, a.y - b.y) } : null; };
    c.addEventListener("pointerdown", (e) => { try { c.setPointerCapture(e.pointerId); } catch { /* a made-up event */ } down.set(e.pointerId, { x: e.clientX, y: e.clientY }); });
    c.addEventListener("pointermove", (e) => {
      const was = down.get(e.pointerId); if (!was || !this.plate) return;
      const two = down.size === 2 && middle(), dx = e.clientX - was.x, dy = e.clientY - was.y;
      was.x = e.clientX; was.y = e.clientY;
      if (two) { const now = middle(); slide(now.x - two.x, now.y - two.y); if (now.d > 10 && two.d > 10) zoom(two.d / now.d); }
      else if (e.buttons & 6 || e.shiftKey) slide(dx, dy);
      else { this.turn -= dx * 0.008; this.tilt = Math.min(1.55, Math.max(-1.55, this.tilt + dy * 0.008)); }
      this.moving = true; this.draw(); rest();
    });
    for (const end of ["pointerup", "pointercancel"]) c.addEventListener(end, (e) => down.delete(e.pointerId));
    c.addEventListener("wheel", (e) => { if (!this.plate) return; e.preventDefault(); zoom(Math.exp(e.deltaY * (e.deltaMode ? 0.05 : 0.0012))); this.moving = true; this.draw(); rest(); }, { passive: false });
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener("dblclick", () => this.home());
  }
}

// --- the "3D view" tab -----------------------------------------------------------------------

const SLICER = "(Pi Slicer)";                       // stands for its files in the project list; no project id has brackets
const view = { project: null, plate: null, shown: null, list: [], view: null, worker: null, colors: null };
try { Object.assign(view, JSON.parse(localStorage.getItem("mm-3d") || "{}")); } catch { /* no storage: it starts with the first plate */ }

/** From a plate's own "3D" button. */
function see3d(project, plate) { Object.assign(view, { project, plate }); show("view"); }

async function drawView(fresh) {
  const box = $("#view");
  if (!fresh && box.children.length) return;          // the 5 second refresh has nothing to do here
  const [{ projects }, { files }] = await Promise.all([api("/api/projects"), api("/api/state")]);
  const shelves = [...projects.filter((p) => p.files).map((p) => [p.id, p.name]), ...(files ? [[SLICER, "Pi Slicer's files"]] : [])];
  if (!shelves.length) {
    if (view.view) view.view.clear();
    view.view = view.shown = null;
    box.innerHTML = `<div class="card">No sliced plates yet. Add some on the Projects tab, and they can be seen here in 3D.</div>`;
    return;
  }
  if (!$("canvas", box)) buildView(box);
  if (!shelves.some(([id]) => id === view.project)) Object.assign(view, { project: shelves[0][0], plate: null });
  const pick = $(".project", box);
  pick.innerHTML = shelves.map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join(""); pick.value = view.project;
  pick.parentElement.hidden = shelves.length < 2;
  await fillPlates(box);
}

async function fillPlates(box) {
  const id = view.project, pick = $(".plate", box);
  let groups;
  if (id === SLICER) groups = [["", (await api("/api/files")).map((f) => ({ id: f.id, title: f.name, text: [f.time, f.grams && `${Math.round(f.grams)} g`, f.filament] }))]];
  else groups = (await api(`/api/projects/${id}`)).stages.map((s) => [s.name, s.items.map((f) => ({ id: f.id, title: f.title, text: [f.seconds && time(f.seconds), f.grams && `${Math.round(f.grams)} g`, f.material], open: !f.printed, color: f.color }))]);
  if (id !== view.project) return;                    // another one was picked meanwhile
  view.list = groups.flatMap(([, files]) => files);
  const option = (f) => `<option value="${esc(f.id)}">${esc(f.title)}</option>`;
  pick.innerHTML = groups.map(([name, files]) => name ? `<optgroup label="${esc(name)}">${files.map(option).join("")}</optgroup>` : files.map(option).join("")).join("");
  if (!view.list.length) { view.shown = null; if (view.view) view.view.clear(); return say("Nothing sliced yet."); }
  if (!view.list.some((f) => f.id === view.plate)) view.plate = (view.list.find((f) => f.open) || view.list[0]).id;
  load();
}

function say(text, share) {
  const m = $("#view .msg");
  m.hidden = !text; m.innerHTML = text ? `<div>${esc(text)}${share === undefined ? "" : bar(share)}</div>` : "";
}

function buildView(box) {
  box.innerHTML = `<div class="card viewer">
      <div class="picks"><label>Project<select class="project"></select></label>
      <div class="picker"><button class="b prev" aria-label="Plate before">&#9664;</button><select class="plate" aria-label="Plate"></select><button class="b next" aria-label="Next plate">&#9654;</button></div></div>
      <div class="dim about"></div>
      <div class="model"><canvas></canvas><div class="msg"></div></div>
      <div class="layers"><button class="b small less" aria-label="One layer down">&minus;</button><input type="range" min="1" max="1" value="1" aria-label="Layer"><button class="b small more" aria-label="One layer up">+</button></div>
      <div class="dim layer"></div>
      <div class="btns colors"><button class="b small" data-by="2">Plain</button><button class="b small" data-by="1">Parts</button><button class="b small" data-by="0">Line types</button><button class="b small link home">Reset view</button></div>
      <div class="legend dim"></div>
      <div class="dim">Drag to turn it, pinch or scroll to zoom. Two fingers or the right mouse button move it.</div></div>`;
  try { view.view = new PlateView($("canvas", box)); } catch (e) { view.view = null; say(e.message); }
  if (view.view) view.view.onlost = () => { view.shown = view.view = null; if (tab === "view") { box.replaceChildren(); drawView(true).catch((e) => toast(e.message)); } else box.replaceChildren(); };
  const step = (n) => { const i = view.list.findIndex((f) => f.id === view.plate) + n; if (view.list[i]) { view.plate = view.list[i].id; load(); } };
  $(".project", box).onchange = (e) => { Object.assign(view, { project: e.target.value, plate: null }); fillPlates(box).catch((x) => toast(x.message)); };
  $(".plate", box).onchange = (e) => { view.plate = e.target.value; load(); };
  $(".prev", box).onclick = () => step(-1); $(".next", box).onclick = () => step(1);
  const range = $("input", box), layer = (n) => { range.value = n; toLayer(+range.value); };
  range.oninput = () => layer(range.value); $(".less", box).onclick = () => layer(+range.value - 1); $(".more", box).onclick = () => layer(+range.value + 1);
  box.querySelectorAll("[data-by]").forEach((b) => { b.onclick = () => { view.colors = +b.dataset.by; colors(); }; });
  $(".home", box).onclick = () => view.view && view.view.home();
}

function toLayer(n) {
  const v = view.view, p = v && v.plate; if (!p) return;
  v.upTo = n; v.moving = true; v.draw();
  clearTimeout(v.later); v.later = setTimeout(() => { v.moving = false; v.draw(); }, 180);
  $("#view .layer").textContent = `Layer ${n} of ${p.heights.length}, ${p.heights[n - 1].toFixed(2)} mm up`;
}

function colors() {
  const v = view.view, p = v && v.plate; if (!p) return;
  const many = p.parts.filter(Boolean).length > 1;
  v.by = view.colors ?? (many ? 1 : 2); v.draw();
  document.querySelectorAll("#view [data-by]").forEach((b) => { b.classList.toggle("main", +b.dataset.by === v.by); });
  const key = v.by === 1 ? p.parts.map((n, i) => [n || "No part", partColor(i), p.usedParts.has(i)]) : v.by === 0 ? p.kinds.map((n, i) => [n, KIND_COLORS[i], p.usedKinds.has(i)]) : [];
  $("#view .legend").innerHTML = key.filter((k) => k[2]).map(([name, color]) => `<span>${dot(color.slice(1))}${esc(name)}</span>`).join("");
}

function load() {
  const f = view.list.find((x) => x.id === view.plate), v = view.view, key = `${view.project}/${view.plate}`, box = $("#view");
  $(".plate", box).value = f.id; $(".about", box).textContent = f.text.filter(Boolean).join(", ");
  const i = view.list.indexOf(f); $(".prev", box).disabled = !i; $(".next", box).disabled = i === view.list.length - 1;
  try { localStorage.setItem("mm-3d", JSON.stringify({ project: view.project, plate: view.plate, colors: view.colors })); } catch { /* no storage */ }
  if (!v || view.shown === key) return;
  if (view.worker) view.worker.terminate();
  view.shown = key; v.clear(); say("Getting the plate...", 0);
  box.querySelectorAll(".layers, .layer, .colors, .legend").forEach((el) => { el.style.visibility = "hidden"; });
  const w = view.worker = new Worker(`/static/gcode-worker.js${new URL(document.querySelector('script[src*="viewer.js"]').src).search}`);
  const stop = () => { w.terminate(); if (view.worker === w) view.worker = null; };
  const failed = (text) => { stop(); view.shown = null; say(text); };
  w.onerror = () => failed("This plate couldn't be read.");
  w.onmessage = ({ data }) => {
    if (view.worker !== w) return;
    if (data.error) return failed(data.error);
    if (!data.plate) return say(`Reading the plate, ${Math.round(data.got / 1e6)} MB`, data.share);
    const p = data.plate; stop();
    if (!p.heights.length) return failed("There are no printed lines in this file.");
    p.usedKinds = new Set(); p.usedParts = new Set();
    for (const list of [p.shell, p.inside]) { const b = new Uint8Array(list.bytes); for (let k = 14; k < b.length; k += 16) { p.usedKinds.add(b[k]); p.usedParts.add(b[k + 1]); } }
    say(""); v.plain = /^[0-9a-f]{6}$/i.test(f.color || "") ? rgb(`#${f.color}`).map((x) => 0.12 + x * 0.83) : [0.85, 0.87, 0.9];
    v.show(p);
    box.querySelectorAll(".layers, .layer, .colors, .legend").forEach((el) => { el.style.visibility = ""; });
    const range = $("input", box); range.max = p.heights.length; range.value = p.heights.length;
    toLayer(p.heights.length); colors();
  };
  w.postMessage({ url: view.project === SLICER ? `/api/files/${encodeURIComponent(view.plate)}/gcode` : `/api/projects/${view.project}/files/${view.plate}/gcode` });
}
