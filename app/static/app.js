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
  return h;
}

async function drawPrinters() {
  const box = $("#printers"), { printers } = await api("/api/state");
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
    + `<label class="tick"><input type="checkbox" data-k="timelapse" ${p.timelapse !== false ? "checked" : ""}>Time lapse of every print</label>
       <div class="btns"><button class="b rm">Remove printer</button></div>
       ${p.id ? `<div class="dim" style="margin-top:10px">Camera address for FDM Monster:<br><span class="file">${location.origin}/cam/${p.id}/stream</span></div>` : ""}`;
  $(".rm", el).onclick = () => el.remove();
  return el;
}

async function drawSettings() {
  const s = await api("/api/settings"), box = $("#settings");
  box.innerHTML = `<div id="plist" style="display:grid;gap:16px"></div><div class="btns"><button class="b" id="addp">Add a printer</button><button class="b main" id="save">Save</button></div>`;
  $("#plist").append(...s.printers.map(printerForm));
  $("#addp").onclick = () => $("#plist").append(printerForm({}));
  $("#save").onclick = async () => {
    const read = (el) => Object.fromEntries([...el.querySelectorAll("[data-k]")].map((i) => [i.dataset.k, i.type === "checkbox" ? i.checked : i.value]));
    try {
      await api("/api/settings", { ...s, printers: [...document.querySelectorAll(".printer")].map((el) => ({ ...read(el), id: el.dataset.id })) });
      toast("Saved"); drawSettings();
    } catch (e) { toast(e.message); }
  };
}

// --- Tabs and refresh --------------------------------------------------------------------

const draw = { printers: drawPrinters, lapses: drawLapses, settings: drawSettings };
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
