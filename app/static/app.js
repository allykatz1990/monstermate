// app.js: the whole page. Plain JavaScript, no build step.
// It asks this server for its state every few seconds. The server answers from
// what it saw last, so leaving the page open never adds load to the printer.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
let tab = "printers";

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("on");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on"), 3500);
}

// Every call that changes something carries X-MonsterMate (see main.py for why).
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-MonsterMate": "1" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `Error ${r.status}`);
  return j;
}

const time = (s) => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? `${h} h ${m} min` : `${m} min`; };
const STATES = { printing: ["Printing", "go"], paused: ["Paused", "warn"], complete: ["Finished", ""], cancelled: ["Cancelled", ""],
  standby: ["Ready", ""], error: ["Error", "bad"], offline: ["Off or not answering", "bad"], starting: ["Checking", ""] };
const tag = ([text, cls]) => `<span class="tag ${cls}">${esc(text)}</span>`;

// --- Printers ------------------------------------------------------------------
// Cards are built once and then only their text is updated, so the live picture
// isn't torn down and reconnected every few seconds.

function printerCard(p) {
  const el = document.createElement("div");
  el.className = "card"; el.dataset.id = p.id;
  el.innerHTML = `<div class="row"><h2>${esc(p.name)}</h2><span class="st"></span></div>
    <div class="cam"></div><div class="info"></div>`;
  if (p.camera) showCam(p.id, $(".cam", el));
  else $(".cam", el).innerHTML = `<div class="pic nopic">No camera set. Add one in Settings.</div>`;
  return el;
}

function showCam(id, box) {
  box.innerHTML = `<img class="pic" alt="Live camera" src="/cam/${id}/stream?t=${Date.now()}">`;
  $("img", box).onerror = () => {
    box.innerHTML = `<button class="pic nopic b">The camera isn't answering. Tap to try again.</button>`;
    $("button", box).onclick = () => showCam(id, box);
  };
}

function printerInfo(p) {
  if (!p.online) return "";
  const busy = p.state === "printing" || p.state === "paused";
  let h = "";
  if (busy) {
    const pct = Math.round(p.progress * 100);
    h += `<div class="file">${esc(p.file)}</div><div class="bar"><i style="width:${pct}%"></i></div>
      <div class="dim">${pct}%${p.layer ? `, layer ${p.layer}${p.layers ? ` of ${p.layers}` : ""}` : ""}, ${time(p.seconds)} so far</div>`;
  }
  const r = p.recording;
  if (r) h += `<div class="dim">Time lapse: ${r.frames} still${r.frames === 1 ? "" : "s"}${r.missed ? `, ${r.missed} missed` : ""}</div>`;
  else if (p.camera && !p.timelapse) h += `<div class="dim">Time lapse is off for this printer</div>`;
  if (r && r.problem) h += `<div class="note">${esc(r.problem)}</div>`;
  return h + aceInfo(p.ace);
}

// --- The ACE: what's in each slot, its spool, and a warning when it drops out ---
const dot = (hex) => /^[0-9a-f]{6}$/i.test(hex || "") ? `<span class="dot" style="background:#${hex}"></span> ` : "";
const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function aceInfo(a) {
  if (!a) return "";
  let h = "";
  const d = a.drop;
  if (d && !d.back) h += `<div class="note bad"><b>The ACE dropped out at ${clock(d.at)}${d.printing ? `, during the print${d.layer ? ` (layer ${d.layer})` : ""}` : ""}.</b> Check its cable. The slots below are from before.</div>`;
  else if (d) h += `<div class="note">The ACE dropped out at ${clock(d.at)} and came back at ${clock(d.back)}.</div>`;
  else if (!a.connected) return `<div class="dim">The ACE isn't connected</div>`;
  h += `<div class="slots">${a.gates.map((g) => {
    if (g.status === 0) return `<div class="slot dim">${g.slot}<br>Empty</div>`;
    const s = g.spool, left = s && s.left_g !== null ? `<br>${s.left_g} g left` : "";
    return `<div class="slot ${g.loaded ? "on" : ""}">${g.slot} ${dot(g.color)}<br><b>${esc(g.material || "Unknown")}</b>${s ? `<br>${esc([s.vendor, s.name].filter(Boolean).join(" "))}${left}` : `<br><span class="dim">No spool tagged</span>`}</div>`;
  }).join("")}</div>`;
  const y = a.dryer;
  if (y && y.on) h += `<div class="dim" style="margin-top:8px">Drying at ${y.target}°C (now ${y.temp}°C), ${time(y.minutes_left * 60)} left</div>`;
  if (y && y.fault) h += `<div class="note bad">The ACE reports a heater fault in its dryer</div>`;
  return h;
}

async function drawPrinters() {
  const box = $("#printers"), { printers, files } = await api("/api/state");
  $('[data-tab="files"]').hidden = !files;           // only with Pi Slicer
  const want = printers.map((p) => `${p.id}|${p.camera}`).join();
  if (box.dataset.want !== want) {
    box.dataset.want = want;
    box.replaceChildren(...printers.map(printerCard));
    if (!printers.length) box.innerHTML = `<div class="card">No printers yet. Add one in Settings.</div>`;
  }
  for (const p of printers) {
    const el = box.querySelector(`[data-id="${p.id}"]`);
    $(".st", el).innerHTML = tag(STATES[p.state] || [p.state, ""]);
    $(".info", el).innerHTML = printerInfo(p);
  }
}

// --- Files: Pi Slicer's finished files, and the send screen ----------------------------

async function drawFiles() {
  const box = $("#files");
  if (box.querySelector(".sendbox")) return;         // don't redraw under someone's fingers
  const list = await api("/api/files"), now = JSON.stringify(list);
  if (box.dataset.now === now && box.children.length) return;
  box.dataset.now = now;
  box.innerHTML = list.length ? "" : `<div class="card">Nothing sliced yet. Files from Pi Slicer show up here.</div>`;
  for (const f of list) {
    const el = document.createElement("div"); el.className = "card";
    el.innerHTML = `${f.preview ? `<img class="pic" loading="lazy" alt="Picture of the plate" src="/api/files/${f.id}/preview.png">` : ""}
      <div class="file"><b>${esc(f.name)}</b></div>
      <div class="dim">${esc([f.time, f.grams && `${Math.round(f.grams)} g`, f.filament].filter(Boolean).join(", "))}</div>
      <div class="dim">${esc(f.machine || "")}</div><div class="btns"><button class="b">Send to a printer</button></div><div class="s"></div>`;
    $("button", el).onclick = () => pickPrinter(f, $(".s", el)).catch((e) => toast(e.message));
    box.append(el);
  }
}

async function pickPrinter(f, box) {
  const { printers } = await api("/api/state");
  if (!printers.length) return toast("Add a printer in Settings first");
  const free = printers.find((p) => ["standby", "complete", "cancelled"].includes(p.state)) || printers[0];
  box.className = "s sendbox";
  box.innerHTML = `<label>Printer<select class="p">${printers.map((p) =>
    `<option value="${p.id}" ${p === free ? "selected" : ""}>${esc(p.name)}: ${esc((STATES[p.state] || [p.state])[0])}</option>`).join("")}</select></label><div class="o"></div>`;
  const go = () => sendScreen(f, $(".p", box).value, box).catch((e) => { $(".o", box).innerHTML = `<div class="note bad">${esc(e.message)}</div>`; closeButton(box); });
  $(".p", box).onchange = go;
  await go();
}

function closeButton(box) {
  const b = document.createElement("button"); b.className = "b"; b.textContent = "Close"; b.style.marginTop = "10px";
  b.onclick = () => { box.className = "s"; box.innerHTML = ""; };
  $(".o", box).append(b);
}

const tick = (k, text, on) => `<label class="tick"><input type="checkbox" data-o="${k}" ${on ? "checked" : ""}><span>${text}</span></label>`;

async function sendScreen(f, printer, box) {
  const o = $(".o", box);
  o.innerHTML = `<div class="dim" style="margin-top:10px">Asking the printer...</div>`;
  const s = await api(`/api/send/${printer}/${f.id}`);
  if ($(".p", box).value !== printer) return;        // another printer was picked meanwhile
  if (s.refused) { o.innerHTML = `<div class="note">${esc(s.refused)}</div>`; return closeButton(box); }
  const had = s.saved, d = s.dry;
  let h = "";
  if (s.kobra) {
    if (s.slots.length) h += `<label>Feed from<select data-o="slot">${s.slot === null ? `<option value="">Pick a slot</option>` : ""}${s.slots.map((t) =>
      `<option value="${t.index}" ${t.index === s.slot ? "selected" : ""}>Slot ${t.index + 1}: ${esc(t.type || "unknown")}${t.spool ? `, ${esc([t.spool.vendor, t.spool.name].filter(Boolean).join(" "))}${t.spool.left_g !== null ? `, ${t.spool.left_g} g left` : ""}` : ""}</option>`).join("")}</select></label><div class="w"></div>`;
    else h += `<div class="note">${esc(s.ace_error || "Every ACE slot is empty")}. It would print with what's loaded in the printer.</div>`;
    h += tick("level", "Level the bed first", had.level) + tick("flow", "Flow calibration first (not confirmed on a real printer yet)", had.flow);
    if (d && d.already) h += `<div class="dim" style="margin-top:10px">The ACE is already drying</div>`;
    else if (d) {
      const asPrint = had.minutes === undefined || had.minutes === "print";
      h += tick("dry", "Dry the filament while it prints", had.dry) + `<div class="d two" ${had.dry ? "" : "hidden"}>
        <label>Temperature (${d.min} to ${d.max}°C)<input type="number" data-o="temp" min="${d.min}" max="${d.max}" value="${Math.min((had.temps || {})[d.max] || d.max, d.max)}"></label>
        <label>Hours<input type="number" data-o="hours" min="0.5" max="24" step="0.5" value="${(asPrint ? s.print_minutes : had.minutes) / 60}"></label>
        <div class="dim" style="grid-column:1/-1">${asPrint ? "The time is the length of this print. " : ""}${d.why ? `The limit is ${d.max}°C because ${esc(d.why)}, and all slots share the heat.` : ""}</div></div>`;
    }
  }
  h += tick("bed_clear", "<b>The bed is clear</b>", false) + `<div class="btns"><button class="b main go" disabled>Send and print</button><button class="b only">Send only</button></div>`;
  o.innerHTML = h; closeButton(box);
  const get = (k) => $(`[data-o="${k}"]`, o), on = (k) => !!(get(k) || {}).checked;
  const check = () => {
    const slot = get("slot"), t = slot && s.slots.find((x) => String(x.index) === slot.value), warn = [];
    if (t && s.material && t.type.toUpperCase() !== s.material) warn.push(`This file was sliced for ${s.material}, and slot ${t.index + 1} holds ${t.type || "an unknown filament"}.`);
    if (t && t.spool && t.spool.left_g !== null && s.grams > t.spool.left_g) warn.push(`This print needs ${Math.round(s.grams)} g, and the spool has ${t.spool.left_g} g left.`);
    if ($(".w", o)) $(".w", o).innerHTML = warn.map((x) => `<div class="note">${esc(x)}</div>`).join("");
    if ($(".d", o)) $(".d", o).hidden = !on("dry");
    $(".go", o).disabled = !on("bed_clear") || (slot && slot.value === "");
  };
  o.oninput = check; check();
  const post = async (start) => {
    const buttons = o.querySelectorAll("button"); buttons.forEach((b) => { b.disabled = true; });
    const slot = get("slot"), minutes = d && !d.already ? Math.round(+get("hours").value * 60) : 0;
    try {
      const r = await api(`/api/send/${printer}/${f.id}`, { start, bed_clear: on("bed_clear"), level: on("level"), flow: on("flow"),
        slot: slot && slot.value !== "" ? +slot.value : null,
        dry: on("dry") ? { temp: +get("temp").value, minutes, as_print: minutes === s.print_minutes } : null });
      o.innerHTML = `<div class="note go">${esc(r.message)}</div>${r.dry_error ? `<div class="note bad">${esc(r.dry_error)}</div>` : ""}`; closeButton(box);
    } catch (e) { toast(e.message); buttons.forEach((b) => { b.disabled = false; }); check(); }
  };
  $(".go", o).onclick = () => post(true);
  $(".only", o).onclick = () => post(false);
}

// --- Time lapses ------------------------------------------------------------------

const ENDED = { recording: ["Recording", "go"], complete: ["Finished", "go"], cancelled: ["Cancelled", "warn"], failed: ["Failed", "bad"], stopped: ["Stopped", "warn"] };
const VIDEO = { none: "", waiting: "Video is waiting its turn", making: "Making the video", ready: "", short: "Too few stills for a video", error: "The video failed" };

async function drawLapses() {
  const box = $("#lapses"), list = await api("/api/lapses"), now = JSON.stringify(list);
  if (box.dataset.now === now) return;               // nothing new: leave a playing video alone
  if (box.querySelector("video") && !list.some((l) => l.video_state === "ready" && !box.dataset.now.includes(`"${l.id}"`))) return;
  box.dataset.now = now;
  box.innerHTML = list.length ? "" : `<div class="card">No time lapses yet. The next print makes one by itself.</div>`;
  for (const l of list) {
    const base = `/api/lapses/${l.printer}/${l.id}`, el = document.createElement("div");
    el.className = "card";
    el.innerHTML = `<div class="row"><span class="dim">${esc(new Date(l.started).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }))}</span>${tag(ENDED[l.status] || [l.status, ""])}</div>
      <div class="v"><img class="pic" loading="lazy" alt="Last still" src="${base}/last.jpg?n=${l.frames}"></div>
      <div class="file">${esc(l.file)}</div>
      <div class="dim">${l.frames} stills${l.missed ? `, ${l.missed} missed` : ""}, ${time(l.seconds)}${l.layers ? `, layer ${l.layer || 0} of ${l.layers}` : ""}</div>
      ${VIDEO[l.video_state] ? `<div class="dim">${VIDEO[l.video_state]}</div>` : ""}
      ${l.video_error ? `<div class="note">${esc(l.video_error)}</div>` : ""}<div class="btns"></div>`;
    const btns = $(".btns", el);
    if (l.video_state === "ready") {
      btns.innerHTML = `<button class="b main">Play</button><a class="b" href="${base}/video?download=1">Download</a>`;
      $("button", btns).onclick = () => { $(".v", el).innerHTML = `<video class="pic" controls autoplay playsinline src="${base}/video"></video>`; };
    }
    if (["ready", "error"].includes(l.video_state)) {
      const b = document.createElement("button"); b.className = "b"; b.textContent = "Make it again";
      b.onclick = async () => { try { await api(`${base}/remake`, {}); toast("Making the video again"); drawLapses(); } catch (e) { toast(e.message); } };
      btns.append(b);
    }
    box.append(el);
  }
}

// --- Settings ------------------------------------------------------------------------

const field = (key, name, val, hint = "") => `<label>${name}<input type="text" data-k="${key}" value="${esc(val)}" placeholder="${esc(hint)}" autocapitalize="off" autocorrect="off" spellcheck="false"></label>`;

function printerForm(p) {
  const el = document.createElement("div"); el.className = "card printer"; el.dataset.id = p.id || "";
  el.innerHTML = field("name", "Name", p.name || "", "Kobra S1") + field("url", "Printer address (Moonraker)", p.url || "", "http://192.168.1.20:7125")
    + field("stream_url", "Camera live address", p.stream_url || "", "http://192.168.1.30:8080") + field("snapshot_url", "Camera still address", p.snapshot_url || "", "http://192.168.1.30:8081")
    + field("api_key", "Moonraker API key (most printers need none)", p.api_key || "")
    + field("accepts", "Takes files sliced for (part of the slicer's printer name)", p.accepts || "", "Kobra S1")
    + `<label class="tick"><input type="checkbox" data-k="timelapse" ${p.timelapse !== false ? "checked" : ""}>Time lapse of every print</label>
       <div class="btns"><button class="b rm">Remove printer</button></div>
       ${p.id ? `<div class="dim" style="margin-top:10px">Camera address for FDM Monster:<br><span class="file">${location.origin}/cam/${p.id}/stream</span></div>` : ""}`;
  $(".rm", el).onclick = () => el.remove();
  return el;
}

async function drawSettings() {
  const s = await api("/api/settings"), box = $("#settings");
  box.innerHTML = `<div id="plist" style="display:grid;gap:16px"></div><div class="btns"><button class="b" id="addp">Add a printer</button></div>
    <div class="card addons"><h2>Add-ons</h2>${field("pislicer_url", "Pi Slicer address", s.pislicer_url, "http://localhost:8090")}
      <label>Pi Slicer password (only if you set one)<input type="password" data-k="pislicer_password" value="${esc(s.pislicer_password)}" autocomplete="off"></label>
      ${field("spoolman_url", "Spoolman address", s.spoolman_url, "http://localhost:7912")}</div>
    <div class="btns"><button class="b main" id="save">Save</button></div>`;
  $("#plist").append(...s.printers.map(printerForm));
  $("#addp").onclick = () => $("#plist").append(printerForm({}));
  $("#save").onclick = async () => {
    const read = (el) => Object.fromEntries([...el.querySelectorAll("[data-k]")].map((i) => [i.dataset.k, i.type === "checkbox" ? i.checked : i.value]));
    try {
      await api("/api/settings", { ...s, ...read($(".addons")), printers: [...document.querySelectorAll(".printer")].map((el) => ({ ...read(el), id: el.dataset.id })) });
      toast("Saved"); drawSettings();
    } catch (e) { toast(e.message); }
  };
}

// --- Tabs and refresh --------------------------------------------------------------------

const draw = { printers: drawPrinters, files: drawFiles, lapses: drawLapses, settings: drawSettings };
function show(name) {
  tab = name;
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  document.querySelectorAll("main section").forEach((s) => { s.hidden = s.id !== name; });
  if (name !== "printers") { $("#printers").dataset.want = ""; $("#printers").replaceChildren(); }   // lets the camera rest
  draw[name]().catch((e) => toast(e.message));
}
document.querySelectorAll("nav button").forEach((b) => { b.onclick = () => show(b.dataset.tab); });
setInterval(() => { if (!document.hidden && tab !== "settings") draw[tab]().catch(() => {}); }, 5000);
show("printers");
