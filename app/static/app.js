// app.js: the page, except a project's guides and 3MF files (docs.js) and the 3D view
// (viewer.js). Plain JavaScript, no build step.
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

// How far something is, as an orbit: the little planet goes once around, starting at the top.
const orbit = (share, text, small) => { const a = 2 * Math.PI * Math.min(1, Math.max(0, share)), full = 2 * Math.PI * 44;
  return `<div class="orbit"><svg viewBox="0 0 104 104" aria-hidden="true"><circle cx="52" cy="52" r="44"/><circle class="way" cx="52" cy="52" r="44" stroke-dasharray="${(full * Math.min(1, share)).toFixed(1)} ${full.toFixed(1)}" transform="rotate(-90 52 52)"/>
    <circle class="ball" cx="${(52 + 44 * Math.sin(a)).toFixed(1)}" cy="${(52 - 44 * Math.cos(a)).toFixed(1)}" r="7"/></svg><div><b>${esc(text)}</b>${small ? `<span>${esc(small)}</span>` : ""}</div></div>`; };

// --- Printers ------------------------------------------------------------------
// Cards are built once and then only their text is updated, so the live picture
// isn't torn down and reconnected every few seconds.

function printerCard(p) {
  const el = document.createElement("div");
  el.className = "card"; el.dataset.id = p.id;
  el.innerHTML = `<div class="row"><h2>${esc(p.name)}</h2><span class="st"></span></div>
    <div class="cam"></div><div class="info"></div><div class="dryer" hidden><div class="row"><h3>Dryer</h3><span class="is"></span></div><div class="dim says"></div><div class="btns do"></div><div class="s"></div><div class="oops"></div></div>`;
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
    h += `<div class="now">${orbit(p.progress, `${pct}%`)}<div><div class="file">${esc(p.file)}</div>
      <div class="dim">${p.layer ? `Layer ${p.layer}${p.layers ? ` of ${p.layers}` : ""}<br>` : ""}${time(p.seconds + ((p.recording || {}).seconds_before || 0))} so far</div></div></div>`;
  }
  const r = p.recording;
  if (r) h += `<div class="dim">Time lapse: ${r.frames} still${r.frames === 1 ? "" : "s"}${r.missed ? `, ${r.missed} missed` : ""}</div>`;
  else if (p.camera && !p.timelapse) h += `<div class="dim">Time lapse is off for this printer</div>`;
  if (r && r.problem) h += `<div class="note">${esc(r.problem)}</div>`;
  return h + aceInfo(p.ace);
}

// --- The ACE: what's in each slot, its spool, and a warning when it drops out ---
const dot = (hex) => isHex(hex) ? `<span class="dot" style="--c:#${hex}"></span>` : "";
const isHex = (c) => /^[0-9a-f]{6}$/i.test(c || "");

// A spool from the side. filled: how much is on it, 0 to 100; it stands in the picture like
// water in a glass. null: nobody knows, so only its rim shows the color.
function reel(colors, filled) {
  const c = colors.filter(isHex), part = 2 * Math.PI * 13 / Math.max(1, c.length);
  const wound = c.map((x, i) => `<circle cx="22" cy="22" r="13" stroke="#${x}" stroke-width="12" ${c.length > 1 ? `stroke-dasharray="${part + .4} 99" stroke-dashoffset="${-part * i}"` : ""}/>`).join("");
  const top = 41 - .38 * (filled || 0), half = Math.sqrt(Math.max(0, 19 * 19 - (top - 22) ** 2));
  return `<svg class="reel" viewBox="0 0 44 44" aria-hidden="true"><circle class="bare" cx="22" cy="22" r="13" stroke-width="12"/>
    ${filled && c.length ? `<svg y="${top}" width="44" height="${44 - top}" viewBox="0 ${top} 44 ${44 - top}">${wound}<circle class="turns" cx="22" cy="22" r="11"/><circle class="turns" cx="22" cy="22" r="15"/></svg>` : ""}
    ${filled && filled < 100 ? `<path class="level" d="M${22 - half} ${top}h${2 * half}"/>` : ""}
    <circle class="rim" cx="22" cy="22" r="20.300" ${filled === null && c.length ? `style="stroke:#${c[0]}"` : ""}/><circle class="hub" cx="22" cy="22" r="6.500"/></svg>`;
}
const spoolReel = (s) => reel(s.colors && s.colors.length ? s.colors : [s.color], s.filled);
const grams = (s) => s.left_g === null ? "Not weighed" : `${s.left_g} g`;
const about = (s) => [s.vendor, s.name].filter(Boolean).join(" ");
// When a project file came in, in the time of whoever looks. "Replaced": it took the place of an older one with the same name.
const dated = (f) => { const t = new Date(f.added), now = new Date();
  return `${f.replaced ? "replaced" : "uploaded"} ${t.toDateString() === now.toDateString() ? "today" : t.toLocaleDateString([], { month: "short", day: "numeric", ...(t.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) })}, ${t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`; };
const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function aceInfo(a) {
  if (!a) return "";
  let h = "";
  const d = a.drop;
  if (d && !d.back) h += `<div class="note bad"><b>The ACE dropped out at ${clock(d.at)}${d.printing ? `, during the print${d.layer ? ` (layer ${d.layer})` : ""}` : ""}.</b> Check its cable. The slots below are from before.</div>`;
  else if (d) h += `<div class="note">The ACE dropped out at ${clock(d.at)} and came back at ${clock(d.back)}.</div>`;
  else if (!a.connected) return `<div class="dim">The ACE isn't connected</div>`;
  h += `<div class="slots">${a.gates.map((g) => {
    if (g.status === 0) return `<div class="slot dim"><i>${g.slot}</i><svg class="reel none" viewBox="0 0 44 44" aria-hidden="true"><circle class="rim" cx="22" cy="22" r="20.300"/></svg>Empty</div>`;
    const s = g.spool;                     // the color comes from the printer, the amount from Spoolman
    return `<div class="slot ${g.loaded ? "on" : ""}"><i>${g.slot}</i>${s ? spoolReel(s) : reel([g.color], null)}<b>${esc(g.material || "Unknown")}</b>${s ? `<br>${esc(about(s))}${s.left_g !== null ? `<br>${grams(s)}` : ""}` : `<br><span class="dim">No spool tagged</span>`}</div>`;
  }).join("")}</div>`;
  return h;
}

// --- The dryer: its own part of the card, because a form in it has to survive the refresh ---

function until(minutes) {
  const t = new Date(Date.now() + minutes * 60000), clock = t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return t.toDateString() === new Date().toDateString() ? clock : `${t.toLocaleDateString([], { weekday: "long" })}, ${clock}`;
}

function showDryer(p, el) {
  const box = $(".dryer", el), y = p.online && p.ace && p.ace.connected && p.ace.dryer;
  box.hidden = !y;
  if (!y) return;
  $(".is", box).innerHTML = tag(y.fault ? ["Heater fault", "bad"] : y.on ? ["Drying", "go"] : ["Off", ""]);
  $(".says", box).innerHTML = y.fault ? "The ACE reports a heater fault in its dryer. Look at the printer's screen."
    : (y.on ? `<b>${y.target}°C</b> for another <b>${time(y.minutes_left * 60)}</b>, until ${until(y.minutes_left)}<br>` : "") + [y.temp && `${y.temp}°C inside now`, y.humidity && `${y.humidity}% humidity`].filter(Boolean).join(", ");
  const want = `${y.on}`, form = $(".s", box), does = $(".do", box);
  if (does.dataset.want === want) return;
  does.dataset.want = want;
  does.innerHTML = y.on ? `<button class="b small set">Change</button><button class="b small off">Stop drying</button>` : `<button class="b small set">Dry the filament</button>`;
  $(".set", does).onclick = () => dryerForm(p.id, form).catch((e) => { form.innerHTML = ""; $(".oops", box).innerHTML = `<div class="note bad">${esc(e.message)}</div>`; });
  if (y.on) $(".off", does).onclick = (e) => dryerSend(p.id, { on: false }, box, e.target, "Stopping...");
}

async function dryerForm(printer, form) {
  $(".oops", form.parentElement).innerHTML = "";
  form.innerHTML = `<div class="dim" style="margin-top:10px">Asking the ACE...</div>`;
  const d = await api(`/api/dryer/${printer}`);
  form.innerHTML = `<div class="two"><label>Temperature (${d.min} to ${d.max}°C)<input type="number" inputmode="numeric" class="t" min="${d.min}" max="${d.max}" value="${d.temp}"></label>
      <label>Hours (up to 24)<input type="number" inputmode="decimal" class="h" min="0.5" max="24" step="0.5" value="${d.minutes / 60}"></label></div>
    ${d.why ? `<div class="dim" style="margin-top:8px">The limit is ${d.max}°C because ${esc(d.why)}, and all slots share the heat.</div>` : ""}
    <div class="btns"><button class="b small main">${d.on ? "Save" : "Start drying"}</button><button class="b small link no">Cancel</button></div>`;
  $(".no", form).onclick = () => { form.innerHTML = ""; };
  $(".main", form).onclick = (e) => dryerSend(printer, { on: true, temp: +$(".t", form).value, minutes: Math.round(+$(".h", form).value * 60) }, form.parentElement, e.target, d.on ? "Changing..." : "Starting...");
}

async function dryerSend(printer, want, box, button, busy) {
  const all = box.querySelectorAll("button"), said = button.textContent;
  all.forEach((b) => { b.disabled = true; }); button.textContent = busy; $(".oops", box).innerHTML = "";
  try { toast((await api(`/api/dryer/${printer}`, want)).message); $(".s", box).innerHTML = ""; }
  catch (e) { $(".oops", box).innerHTML = `<div class="note bad">${esc(e.message)}</div>`; }          // stays: it may say to look at the printer
  all.forEach((b) => { b.disabled = false; }); button.textContent = said;
  if (tab === "printers") drawPrinters().catch(() => {});
}

// --- The shelf: Spoolman's spools that are in no printer -----------------------------------

// The air in the storage box, from a sensor that Home Assistant passes on (storage.py).
const DROP = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11z"/></svg>`;
function air(a) {
  if (!a) return "";
  const hours = (Date.now() / 1000 - a.at) / 3600;
  const reads = [a.temperature !== null && `<b>${Math.round(a.temperature)}°${a.unit}</b>`, a.humidity !== null && `<b>${Math.round(a.humidity)}%</b> humidity`].filter(Boolean).join(", ");
  return `<div class="air ${a.old ? "old" : ""}">${DROP}<span>${reads} in the storage box</span></div>
    ${a.old ? `<div class="note">That reading is ${hours < 48 ? `${Math.floor(hours)} hours` : `${Math.floor(hours / 24)} days`} old. Check the sensor in the box, and Home Assistant.</div>`
      : a.battery !== null && a.battery <= 15 ? `<div class="note">The sensor in the storage box is down to ${Math.round(a.battery)}% battery</div>` : ""}`;
}

function showShelf(known, storage, box) {
  let el = $("#shelf", box);
  if (!known && !storage) { if (el) el.remove(); return; }
  const shelf = known || { spools: [], error: "" };        // a sensor, but no Spoolman
  if (!el) { el = document.createElement("aside"); el.id = "shelf"; el.className = "card"; box.append(el); }
  const now = JSON.stringify([shelf, storage, storage && storage.old && Math.floor(Date.now() / 3600000)]);      // the hour: an old reading gets older
  if (el.dataset.now === now) return;
  el.dataset.now = now;
  const places = {}, all = shelf.spools, kg = (list) => `${(list.reduce((n, s) => n + (s.left_g || 0), 0) / 1000).toFixed(1)} kg`;
  const many = (n) => `${n} spool${n === 1 ? "" : "s"}`;
  // By the location each spool has in Spoolman, whatever you named it there, and then by material.
  for (const s of all) { const kinds = places[s.place] = places[s.place] || {}, k = s.material || "Other"; (kinds[k] = kinds[k] || []).push(s); }
  const words = (s, n) => `<b>${esc(s.name || "No name")}</b><span class="dim">${esc(s.vendor)}</span><span>${n ? `${n} x ` : ""}${grams(s)}</span>`;
  const says = (s) => esc(`Spool ${s.id}${s.filled === null ? "" : `, about ${s.filled}% left`}`);
  const spool = (same) => { const s = same[0];
    return same.length > 2 ? `<div class="spool same"><div>${same.map((x) => `<i title="${says(x)}">${spoolReel(x)}</i>`).join("")}</div>${words(s, same.length)}</div>`
      : same.map((x) => `<div class="spool" title="${says(x)}">${spoolReel(x)}${words(x)}</div>`).join(""); };
  const alike = (list) => { const m = new Map();             // a stack of the same spool gets one caption, and still one picture each
    for (const s of list) { const k = JSON.stringify([s.name, s.vendor, s.color, s.colors, s.left_g]); if (!m.has(k)) m.set(k, []); m.get(k).push(s); }
    return [...m.values()]; };
  const kind = (k, list) => `<div class="kind"><h4>${esc(k)}<span>${list.length > 1 ? `${list.length}, ${kg(list)}` : ""}</span></h4><div class="reels">${
    alike(list.sort((a, b) => a.name.localeCompare(b.name) || (b.left_g || 0) - (a.left_g || 0))).map(spool).join("")}</div></div>`;
  const place = (p) => { const kinds = places[p], n = Object.values(kinds).flat();
    return `${p || Object.keys(places).length > 1 ? `<div class="row place"><h3>${esc(p || "Unassigned")}</h3><span class="dim">${many(n.length)}, ${kg(n)}</span></div>` : ""}
      <div class="kinds">${Object.keys(kinds).sort().map((k) => kind(k, kinds[k])).join("")}</div>`; };
  el.innerHTML = `<div class="row"><h2>Spools in storage</h2><span class="dim">${all.length ? `${many(all.length)}, ${kg(all)}` : ""}</span></div>
    ${air(storage)}
    ${shelf.error ? `<div class="note">${esc(shelf.error)}.${all.length ? " These are from the last time it did." : ""}</div>` : all.length || !known ? "" : `<div class="dim" style="margin-top:8px">Every spool in Spoolman is in a printer</div>`}
    ${Object.keys(places).sort((a, b) => !a - !b || a.localeCompare(b)).map(place).join("")}`;
}

async function drawPrinters() {
  const box = $("#printers"), { printers, files, shelf, storage } = await api("/api/state");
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
    showDryer(p, el);
  }
  showShelf(shelf, storage, box);
}

// --- Files: Pi Slicer's finished files, and the send screen ----------------------------

/**
 * Puts one of Pi Slicer's finished files in a project: as a new plate, or in the place of one.
 * Pi Slicer's own page opens this too, with a link that ends in #slicer=<the file's number>.
 */
async function intoProject(f, box) {
  const { projects } = await api("/api/projects");
  if (!projects.length) return toast("Make a project first, under Projects");
  const last = remembered("mm-into"), first = projects.find((p) => p.id === last) || projects[0];
  box.className = "s sendbox";
  box.innerHTML = `<label>Project<select class="p">${projects.map((p) => `<option value="${p.id}" ${p === first ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
    <label>Replaces<select class="old"></select></label><label class="in">Folder<input type="text" class="stage" maxlength="80" list="stages" autocomplete="off" placeholder="None"><datalist id="stages"></datalist></label><div class="w"></div>
    <div class="btns"><button class="b main go">Put it in the project</button><button class="b no">Close</button></div>`;
  let p = null;
  const old = () => p.stages.flatMap((s) => s.items).find((x) => x.id === $(".old", box).value);
  const check = () => {
    const o = old(); $(".in", box).hidden = !!o; $(".go", box).textContent = o ? "Replace this plate" : "Put it in the project";
    const warn = !o ? [] : [o.printed && "That plate is marked as printed. The new file starts without that mark."].filter(Boolean);
    $(".w", box).innerHTML = warn.map((t) => `<div class="note">${esc(t)}</div>`).join("");
  };
  const pick = async () => {
    $(".go", box).disabled = true; p = await api(`/api/projects/${$(".p", box).value}`);
    $(".old", box).innerHTML = `<option value="">Nothing, it's a new plate</option>${p.stages.map((s) => `<optgroup label="${esc(s.name || "No folder")}">${s.items.map((x) => `<option value="${x.id}">${esc(x.title)}</option>`).join("")}</optgroup>`).join("")}`;
    $("datalist", box).innerHTML = p.stages.filter((s) => s.name).map((s) => `<option value="${esc(s.name)}">`).join("");
    $(".go", box).disabled = false; check();
  };
  $(".p", box).onchange = () => pick().catch((e) => toast(e.message)); $(".old", box).onchange = check;
  $(".no", box).onclick = () => { box.className = "s"; box.innerHTML = ""; };
  $(".go", box).onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Copying the file...";
    try {
      const o = old(), r = await api(`/api/files/${f.id}/project`, { project: p.id, plate: o ? o.id : null, stage: $(".stage", box).value });
      remembered("mm-into", p.id);
      box.innerHTML = `<div class="note go">${o ? "Replaced" : "Added"} ${esc(r.title)} in ${esc(p.name)}${r.stage ? `, ${esc(r.stage)}` : ""}.</div>${o && o.material && r.material && o.material !== r.material ? `<div class="note">The old one was sliced for ${esc(o.material)}, and this one is for ${esc(r.material)}.</div>` : ""}<div class="btns"><button class="b main see">Open the project</button><button class="b no">Close</button></div>`;
      $(".see", box).onclick = () => { box.className = "s"; project = p.id; part = "plates"; show("projects"); };
      $(".no", box).onclick = () => { box.className = "s"; box.innerHTML = ""; };
    } catch (x) { toast(x.message); e.target.disabled = false; check(); }
  };
  await pick();
}
// The link from Pi Slicer's page: show that file, with the question which project it goes in.
async function fromSlicer() {
  const id = (location.hash.match(/^#slicer=([\w-]{1,64})$/) || [])[1]; if (!id) return;
  history.replaceState(null, "", location.pathname);               // so a reload doesn't ask again
  show("files"); await drawFiles();
  const el = document.querySelector(`#files [data-id="${CSS.escape(id)}"]`); if (!el) return toast("Pi Slicer doesn't have this file anymore");
  $(".into", el).click(); el.scrollIntoView({ block: "center" });
}
window.addEventListener("hashchange", () => fromSlicer().catch((e) => toast(e.message)));

async function drawFiles() {
  const box = $("#files");
  if (box.querySelector(".sendbox")) return;         // don't redraw under someone's fingers
  const list = await api("/api/files"), now = JSON.stringify(list);
  if (box.dataset.now === now && box.children.length) return;
  box.dataset.now = now;
  box.innerHTML = list.length ? "" : `<div class="card">Nothing sliced yet. Files from Pi Slicer show up here.</div>`;
  for (const f of list) {
    const el = document.createElement("div"); el.className = "card"; el.dataset.id = f.id;
    el.innerHTML = `${f.preview ? `<img class="pic" loading="lazy" alt="Picture of the plate" src="/api/files/${f.id}/preview.png">` : ""}
      <div class="file"><b>${esc(f.name)}</b></div>
      <div class="dim">${esc([f.time, f.grams && `${Math.round(f.grams)} g`, f.filament].filter(Boolean).join(", "))}</div>
      <div class="dim">${esc(f.machine || "")}</div><div class="btns"><button class="b">Send to a printer</button><button class="b into">Put in a project</button></div><div class="s"></div>`;
    $(".into", el).onclick = () => intoProject(f, $(".s", el)).catch((e) => toast(e.message));
    $("button", el).onclick = () => pickPrinter(f.id, $(".s", el)).catch((e) => toast(e.message));
    box.append(el);
  }
}

// The send screen, for a Pi Slicer job ("job1") or a project file ("file/boat/1a2b").
async function pickPrinter(what, box) {
  const { printers } = await api("/api/state");
  if (!printers.length) return toast("Add a printer in Settings first");
  const free = printers.find((p) => ["standby", "complete", "cancelled"].includes(p.state)) || printers[0];
  box.className = "s sendbox";
  box.innerHTML = `<label>Printer<select class="p">${printers.map((p) =>
    `<option value="${p.id}" ${p === free ? "selected" : ""}>${esc(p.name)}: ${esc((STATES[p.state] || [p.state])[0])}</option>`).join("")}</select></label><div class="o"></div>`;
  const go = () => sendScreen(what, $(".p", box).value, box).catch((e) => { $(".o", box).innerHTML = `<div class="note bad">${esc(e.message)}</div>`; closeButton(box); });
  $(".p", box).onchange = go;
  await go();
}

function closeButton(box) {
  const b = document.createElement("button"); b.className = "b"; b.textContent = "Close"; b.style.marginTop = "10px";
  b.onclick = () => { box.className = "s"; box.innerHTML = ""; };
  $(".o", box).append(b);
}

const tick = (k, text, on) => `<label class="tick"><input type="checkbox" data-o="${k}" ${on ? "checked" : ""}><span>${text}</span></label>`;

async function sendScreen(what, printer, box) {
  const o = $(".o", box);
  o.innerHTML = `<div class="dim" style="margin-top:10px">Asking the printer...</div>`;
  const s = await api(`/api/send/${printer}/${what}`);
  if ($(".p", box).value !== printer) return;        // another printer was picked meanwhile
  if (s.refused) { o.innerHTML = `<div class="note">${esc(s.refused)}</div>`; return closeButton(box); }
  const had = s.saved, d = s.dry;
  let h = "";
  if (s.kobra) {
    if (s.slots.length) h += `<label>Feed from<select data-o="slot">${s.slot === null ? `<option value="">Pick a slot</option>` : ""}${s.slots.map((t) =>
      `<option value="${t.index}" ${t.index === s.slot ? "selected" : ""}>Slot ${t.index + 1}: ${esc(t.type || "unknown")}${t.spool ? `, ${esc([t.spool.vendor, t.spool.name].filter(Boolean).join(" "))}${t.spool.left_g !== null ? `, ${t.spool.left_g} g left` : ""}` : ""}</option>`).join("")}</select></label><div class="w"></div>`;
    else if (!s.no_start) h += `<div class="note">${esc(s.ace_error || "Every ACE slot is empty")}. It would print with what's loaded in the printer.</div>`;
    if (s.no_start) h += `<div class="note">${esc(s.no_start)}</div>`;
    else h += tick("level", "Level the bed first", had.level) + tick("flow", "Flow calibration first (not confirmed on a real printer yet)", had.flow);
    if (d && d.already) h += `<div class="dim" style="margin-top:10px">The ACE is already drying</div>`;
    else if (d && !s.no_start) {
      const asPrint = had.minutes === undefined || had.minutes === "print";
      h += tick("dry", "Dry the filament while it prints", had.dry) + `<div class="d two" ${had.dry ? "" : "hidden"}>
        <label>Temperature (${d.min} to ${d.max}°C)<input type="number" data-o="temp" min="${d.min}" max="${d.max}" value="${Math.min((had.temps || {})[d.max] || d.max, d.max)}"></label>
        <label>Hours<input type="number" data-o="hours" min="0.5" max="24" step="0.5" value="${(asPrint ? s.print_minutes : had.minutes) / 60}"></label>
        <div class="dim" style="grid-column:1/-1">${asPrint ? "The time is the length of this print. " : ""}${d.why ? `The limit is ${d.max}°C because ${esc(d.why)}, and all slots share the heat.` : ""}</div></div>`;
    }
  }
  const hold = `The print starts ${s.wait} seconds after you press Send and print, so the charging can turn down first.`;
  h += tick("bed_clear", "<b>The bed is clear</b>", false) + `<div class="btns"><button class="b main go" disabled>Send and print</button><button class="b only">Send only</button></div>`;
  o.innerHTML = h + (s.wait ? `<div class="dim hold" style="margin-top:10px">${hold}</div>` : ""); closeButton(box);
  const get = (k) => $(`[data-o="${k}"]`, o), on = (k) => !!(get(k) || {}).checked;
  const check = () => {
    const slot = get("slot"), t = slot && s.slots.find((x) => String(x.index) === slot.value), warn = [];
    if (t && s.material && t.type.toUpperCase() !== s.material) warn.push(`This file was sliced for ${s.material}, and slot ${t.index + 1} holds ${t.type || "an unknown filament"}.`);
    if (t && t.spool && t.spool.left_g !== null && s.grams > t.spool.left_g) warn.push(`This print needs ${Math.round(s.grams)} g, and the spool has ${t.spool.left_g} g left.`);
    if ($(".w", o)) $(".w", o).innerHTML = warn.map((x) => `<div class="note">${esc(x)}</div>`).join("");
    if ($(".d", o)) $(".d", o).hidden = !on("dry");
    $(".go", o).disabled = !!s.no_start || !on("bed_clear") || (slot && slot.value === "");
  };
  o.oninput = check; check();
  const post = async (start) => {
    const buttons = o.querySelectorAll("button"); buttons.forEach((b) => { b.disabled = true; });
    if (start && s.wait) $(".hold", o).innerHTML = `<b>Waiting ${s.wait} seconds for the charging to turn down. Then the print starts.</b>`;
    const slot = get("slot"), minutes = d && !d.already ? Math.round(+get("hours").value * 60) : 0;
    try {
      const r = await api(`/api/send/${printer}/${what}`, { start, bed_clear: on("bed_clear"), level: on("level"), flow: on("flow"),
        slot: slot && slot.value !== "" ? +slot.value : null,
        dry: on("dry") ? { temp: +get("temp").value, minutes, as_print: minutes === s.print_minutes } : null });
      o.innerHTML = `<div class="note go">${esc(r.message)}</div>${r.dry_error ? `<div class="note bad">${esc(r.dry_error)}</div>` : ""}`; closeButton(box);
    } catch (e) {
      toast(e.message); buttons.forEach((b) => { b.disabled = false; }); check();
      if (s.wait && $(".hold", o)) $(".hold", o).textContent = hold;
    }
  };
  $(".go", o).onclick = () => post(true);
  $(".only", o).onclick = () => post(false);
}

// --- Projects: files from this computer, in stages -------------------------------------------

let project = null;                        // the one that is open, or null for the list
const upload = { now: null, said: null };  // now: {text, share} while files are on their way from this browser. said: {pid, lines}, what became of the last ones
const PARTS = [["plates", "Plates"], ["overview", "Overview"], ["bases", "3MF files"], ["models", "STL files"]];      // what an open project can show
let part = remembered("mm-part") || "plates";
const closed = new Set();                  // stages folded shut by hand
const left = (t) => t.files === 0 ? "No files yet" : t.printed === t.files ? "All printed"
  : `${t.files - t.printed} of ${t.files} left, ${time(t.seconds_left)}, ${t.grams_left} g`;
const bar = (part) => `<div class="bar"><i style="width:${Math.round(part * 100)}%"></i></div>`;

async function drawProjects() {
  const box = $("#projects");
  if (box.querySelector(".sendbox, input[type=text]:focus")) return;      // don't redraw under someone's fingers
  const data = project ? await api(`/api/projects/${project}`) : await api("/api/projects");
  const now = JSON.stringify([project, part, data, upload.now && upload.now.text, upload.said]);
  if (box.dataset.now === now && box.children.length) return;
  box.dataset.now = now;
  box.className = project ? "one" : "";
  if (project) drawProject(box, data); else drawProjectList(box, data);
}

function addButtons(el, open) {
  // open(): the project to add to, made first if need be. Three ways in, one after the other.
  el.innerHTML = `<div class="btns"><button class="b main" data-k="zip">Add a zip</button><button class="b" data-k="folder">Add a folder</button><button class="b" data-k="files">Add files</button></div>`;
  el.querySelectorAll("button").forEach((b) => {
    b.disabled = !!upload.now;
    b.onclick = () => {
      const i = document.createElement("input"); i.type = "file";
      if (b.dataset.k === "zip") i.accept = ".zip"; else i.multiple = true;
      if (b.dataset.k === "folder") i.webkitdirectory = true;
      i.onchange = async () => {
        const files = [...i.files]; if (!files.length) return;
        try {
          const top = b.dataset.k === "folder" ? files[0].webkitRelativePath.split("/")[0] : b.dataset.k === "zip" ? files[0].name.replace(/\.zip$/i, "") : "";
          project = await open(top);
          await (b.dataset.k === "zip" ? sendZip(files[0]) : sendFiles(files, project));
        } catch (e) { toast(e.message); }
        upload.now = null; redraw();
      };
      i.click();
    };
  });
}
const redraw = () => { $("#projects").dataset.now = ""; if (tab === "projects") drawProjects().catch((e) => toast(e.message)); };

// fetch() can't tell how far an upload is, the older XMLHttpRequest can.
function put(path, body, moved) {
  return new Promise((ok, no) => {
    const x = new XMLHttpRequest(); x.open("PUT", path); x.setRequestHeader("X-MonsterMate", "1");
    x.upload.onprogress = (e) => moved(e.loaded);
    x.onerror = () => no(new Error("The upload was cut off. Add it again, and it goes on with what's missing."));
    x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch { /* not JSON */ } x.status < 400 ? ok(j) : no(new Error(j.detail || `Error ${x.status}`)); };
    x.send(body);
  });
}

function progress(text, share) {
  upload.now = { text, share };
  if (tab === "projects" && !$("#up")) redraw();
  const el = $("#up"); if (el) el.innerHTML = `<div>${esc(text)}</div>${bar(share)}<div class="dim">Keep this page open until it's done.</div>`;
}

async function sendFiles(files, pid) {
  const sizes = files.map((f) => ({ path: f.webkitRelativePath || f.name, size: f.size }));
  const plan = await api(`/api/projects/${pid}/plan`, sizes);      // the Pi decides on stages and skips what it has
  const todo = files.map((f, i) => [f, plan[i]]).filter(([, p]) => !p.skip), total = todo.reduce((n, [f]) => n + f.size, 0) || 1;
  const became = { new: [], replaced: [], same: files.filter((f, i) => plan[i].path && plan[i].skip).map((f) => f.name) };
  if (!todo.length) { upload.said = became.same.length ? { pid, lines: said(became) } : null; return became.same.length ? null : toast("There are no G-code, 3MF, STL or .md files in there"); }
  let done = 0;
  for (const [n, [f, p]] of todo.entries()) {
    const show = (b) => progress(`Sending file ${n + 1} of ${todo.length}: ${f.name}`, (done + b) / total);
    show(0);
    became[(await put(`/api/projects/${pid}/file?path=${encodeURIComponent(p.path)}`, f, show)).what].push(f.name);
    done += f.size;
    upload.said = { pid, lines: said(became) };                        // also right when a later file fails
  }
}

// "Replaced: hull_1_stern.stl", so you don't have to look for it in the list.
const said = (b) => [["replaced", "Replaced the old one"], ["new", "New here"], ["same", "Exactly the same as the one here"]].filter(([k]) => b[k].length)
  .map(([k, text]) => `<b>${text}:</b> ${b[k].slice(0, 6).map(esc).join(", ")}${b[k].length > 6 ? ` and ${b[k].length - 6} more` : ""}`);

async function sendZip(f) {
  upload.said = null; progress(`Sending ${f.name}`, 0);
  await put(`/api/projects/${project}/zip?name=${encodeURIComponent(f.name)}`, f, (b) => progress(b < f.size ? `Sending ${f.name}` : "Checking the zip", b / f.size));
}

function drawProjectList(box, { projects, free_gb }) {
  box.innerHTML = `<div class="card"><h2>New project</h2><label>Name<input type="text" id="pname" placeholder="Leave empty to use the zip's or folder's name" autocomplete="off"></label><div class="add"></div>
    <div class="dim" style="margin-top:10px">Folders become stages. 3MF, STL and .md files are sorted out by themselves. ${free_gb} GB free for files.</div></div>`;
  addButtons($(".add", box), async (top) => (await api("/api/projects", { name: $("#pname").value.trim() || top || "New project" })).id);
  for (const p of projects) {
    const el = document.createElement("div"); el.className = "card";
    el.innerHTML = `<div class="now">${orbit(p.files ? p.printed / p.files : 0, `${p.printed}`, `of ${p.files}`)}<div><h2>${esc(p.name)}</h2><div class="dim">${left(p)}</div></div></div><div class="btns"><button class="b">Open</button></div>`;
    $("button", el).onclick = () => { if (mayLeave()) { project = p.id; redraw(); } };
    el.append(noteBox(p.id, null, p.note, redraw));
    box.append(el);
  }
}

function drawProject(box, p) {
  const w = p.work, post = (path, body = {}) => api(`/api/projects/${p.id}/${path}`, body).then(redraw).catch((e) => toast(e.message));
  box.innerHTML = `<div class="card"><button class="b small back">All projects</button><div class="now">${orbit(p.files ? p.printed / p.files : 0, `${p.printed}`, `of ${p.files}`)}<div><h2>${esc(p.name)}</h2><div class="dim">${left(p)}</div></div></div>${upload.now ? `<div id="up" class="note go"></div>` : ""}
      ${w && !w.finished ? `<div class="note go">Unpacking ${w.done + 1} of ${w.total}: ${esc(w.name)}${bar(w.done / w.total)}<span class="dim">You can close this page.</span></div>` : ""}
      ${w && w.finished && w.error ? `<div class="note bad">${esc(w.error)}</div>` : ""}${upload.said && upload.said.pid === p.id && !upload.now ? `<div class="note go said">${upload.said.lines.join("<br>")}</div>` : ""}
      ${w && w.finished && !w.error && "replaced" in w ? `<div class="dim" style="margin-top:8px">The last zip: ${w.added} new, ${w.replaced} replaced, ${w.skipped} the same as here</div>` : ""}<div class="add"></div>
      <div class="parts">${PARTS.map(([k, name]) => `<button data-part="${k}" class="${k === part ? "on" : ""}">${name.replace(" files", "<i> files</i>")}${k !== "plates" && p[k === "overview" ? "docs" : k].length ? ` (${p[k === "overview" ? "docs" : k].length})` : ""}</button>`).join("")}</div></div>`;
  if (upload.now) progress(upload.now.text, upload.now.share);
  $(".back", box).onclick = () => { if (mayLeave()) { project = null; redraw(); } };
  box.querySelectorAll("[data-part]").forEach((b) => { b.onclick = () => { if (mayLeave()) { part = b.dataset.part; remembered("mm-part", part); redraw(); } }; });
  addButtons($(".add", box), async () => p.id);
  if (p.batch) box.append(batchCard(p, post));
  if (part === "overview") return drawOverview(box, p, post);
  if (part === "bases") return drawBases(box, p, post);
  if (part === "models") return drawModels(box, p, post);
  if (p.plan) box.append(planCard(p));
  p.stages.forEach((s, n) => {
    const el = document.createElement("details"), key = `${p.id}/${s.name}`; el.className = "card stage";
    el.open = !closed.has(key); el.ontoggle = () => { el.open ? closed.delete(key) : closed.add(key); };
    el.innerHTML = `<summary><div class="row"><h2>${esc(s.name || "No stage")}</h2>${tag(s.printed === s.files ? ["Done", "go"] : [`${s.printed} of ${s.files}`, ""])}</div><div class="dim">${left(s)}</div></summary>`;
    el.append(noteBox(p.id, s.name, s.note, redraw));
    for (const f of s.items) el.append(fileLine(p, f, post));
    if (p.stages.length > 1) {
      const b = document.createElement("div"); b.className = "btns";
      b.innerHTML = `<button class="b small link" ${n ? "" : "disabled"}>Move up</button><button class="b small link" ${n < p.stages.length - 1 ? "" : "disabled"}>Move down</button>`;
      const [up, down] = b.children; up.onclick = () => post("order", { stage: s.name, by: -1 }); down.onclick = () => post("order", { stage: s.name, by: 1 });
      el.append(b);
    }
    box.append(el);
  });
  const del = document.createElement("div"); del.className = "btns";
  del.innerHTML = `<button class="b small all">Name plates by their parts</button><button class="b small out">Share this project</button><button class="b small link rm">Delete this project</button>`;
  $(".all", del).onclick = async (e) => {
    if (!confirm("Name every plate after the parts on it, like \"Plate 11: hull_3, lid_1\"? Plates you named yourself stay as they are.")) return;
    e.target.disabled = true; e.target.textContent = "Reading the plates...";
    try {
      const r = await api(`/api/projects/${p.id}/name-by-parts`, {});
      toast(`${r.named} named${r.kept ? `, ${r.kept} kept your name` : ""}${r.unknown ? `, ${r.unknown} don't say what's on them` : ""}`);
    } catch (x) { toast(x.message); }
    redraw();
  };
  $(".out", del).onclick = () => openShare(p, box).catch((e) => toast(e.message));
  $(".rm", del).onclick = () => { if (confirm(`Delete "${p.name}" and its ${[[p.files, "plate"], [p.bases.length, "3MF file"], [p.models.length, "STL file"], [p.docs.length, "guide"]].filter(([n], i) => n || !i).map(([n, w]) => `${n} ${w}${n === 1 ? "" : "s"}`).join(", ")} from the Pi? This can't be undone. The files on your computer stay.`)) api(`/api/projects/${p.id}/delete`, {}).then(() => { project = null; redraw(); }).catch((e) => toast(e.message)); };
  box.append(del);
}

function fileLine(p, f, post) {
  const el = document.createElement("div"); el.className = `line ${f.printed ? "done" : ""}`;
  const day = (t) => new Date(t).toLocaleDateString([], { month: "short", day: "numeric" });
  el.innerHTML = `<input type="checkbox" aria-label="Printed" ${f.printed ? "checked" : ""}>
    ${f.thumb ? `<img loading="lazy" alt="" src="/api/projects/${p.id}/files/${f.id}/picture?${f.size}">` : `<span class="none"></span>`}
    <div><div class="file" title="${esc(f.name)}">${esc(f.title)}</div>${f.title !== f.slicer_title ? `<div class="dim file">${esc(f.slicer_title)}</div>` : ""}<div class="dim">${esc([f.seconds && time(f.seconds), f.grams && `${Math.round(f.grams)} g`, f.material].filter(Boolean).join(", "))}</div><div class="dim">${esc(dated(f).replace(/^./, (c) => c.toUpperCase()))}</div>
      ${f.printed ? `<div class="dim">Printed ${day(f.printed.at)}</div>` : f.last ? `<div class="dim">The last try was ${f.last.result === "cancelled" ? "cancelled" : "a failed print"}, ${day(f.last.at)}</div>` : ""}</div>
    <div class="btns"><button class="b small send">Send</button><button class="b small see">3D</button>${f.bases.map((b) => `<a class="b small" title="Download the slicer project of this plate" href="/api/projects/${p.id}/bases/${b}/file" download>3MF</a>`).join("")}${p.models.length && f.parts.length ? `<button class="b small slice" title="Slice the parts of this plate again">Slice</button>` : ""}<button class="b small link name">Rename</button><button class="b small link del">Delete</button></div><div class="s"></div>`;
  $("input", el).onchange = (e) => post(`files/${f.id}/printed`, { printed: e.target.checked });
  $(".send", el).onclick = () => pickPrinter(`file/${p.id}/${f.id}`, $(".s", el)).catch((e) => toast(e.message));
  $(".see", el).onclick = () => see3d(p.id, f.id);
  if ($(".slice", el)) $(".slice", el).onclick = () => sliceBox(p, f, $(".s", el));
  $(".name", el).onclick = () => renameBox(p, f, $(".s", el), post);
  $(".del", el).onclick = () => { if (confirm(`Delete ${f.title} from the Pi? The file on your computer stays.`)) post(`files/${f.id}/delete`); };
  return el;
}
// Your own name for a plate, or one made from the parts that are on it.
function renameBox(p, f, box, post) {
  const path = `files/${f.id}`, close = () => { box.className = "s"; box.innerHTML = ""; };
  box.className = "s sendbox";                       // drawProjects leaves the page alone while one is open
  box.innerHTML = `<label>Name<input type="text" maxlength="200" value="${esc(f.title)}" autocomplete="off" spellcheck="false"></label>
    <div class="btns"><button class="b main">Save</button><button class="b parts">Use the parts on it</button>${f.title !== f.slicer_title ? `<button class="b old">Slicer's name</button>` : ""}<button class="b no">Cancel</button></div>`;
  const input = $("input", box), save = async () => {
    try { await api(`/api/projects/${p.id}/${path}/name`, { title: input.value }); close(); redraw(); } catch (e) { toast(e.message); }
  };
  $(".main", box).onclick = save;
  input.onkeydown = (e) => { if (e.key === "Enter") save(); if (e.key === "Escape") close(); };
  $(".parts", box).onclick = async (e) => {
    e.target.disabled = true;
    try { input.value = (await api(`/api/projects/${p.id}/${path}/parts`)).title; } catch (x) { toast(x.message); }
    e.target.disabled = false;
  };
  if ($(".old", box)) $(".old", box).onclick = () => { input.value = f.slicer_title; };
  $(".no", box).onclick = close;
  input.focus(); input.select();
}
window.addEventListener("beforeunload", (e) => { if (upload.now || $("textarea.dirty")) e.preventDefault(); });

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
  const look = remembered(LOOK) || "";
  box.innerHTML = `<div class="card"><h2>Look</h2><label>On this phone or computer<select id="look">${[["", "Follow the device"], ["night", "Dark"], ["day", "Light"]].map(([k, n]) => `<option value="${k}" ${k === look ? "selected" : ""}>${n}</option>`).join("")}</select></label></div>
    <div id="plist" style="display:grid;gap:16px"></div><div class="btns"><button class="b" id="addp">Add a printer</button></div>
    <div class="card addons"><h2>Add-ons</h2>${field("pislicer_url", "Pi Slicer address", s.pislicer_url, "http://localhost:8090")}
      <label>Pi Slicer password (only if you set one)<input type="password" data-k="pislicer_password" value="${esc(s.pislicer_password)}" autocomplete="off"></label>
      ${field("spoolman_url", "Spoolman address", s.spoolman_url, "http://localhost:7912")}
      ${field("before_start_url", "Tell this address before a print starts (a Home Assistant webhook, optional)", s.before_start_url, "http://192.168.1.10:8123/api/webhook/...")}</div>
    <div class="btns"><button class="b main" id="save">Save</button></div>`;
  $("#plist").append(...s.printers.map(printerForm));
  $("#look").onchange = (e) => { remembered(LOOK, e.target.value); applyLook(); };      // right away, and only here: no Save needed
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

const draw = { printers: drawPrinters, projects: drawProjects, view: drawView, files: drawFiles, lapses: drawLapses, settings: drawSettings };
function show(name) {
  tab = name;
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  document.querySelectorAll("main section").forEach((s) => { s.hidden = s.id !== name; });
  if (name !== "printers") { $("#printers").dataset.want = ""; $("#printers").replaceChildren(); }   // lets the camera rest
  draw[name](true).catch((e) => toast(e.message));     // true: just opened, not the refresh below
}
document.querySelectorAll("nav button").forEach((b) => { b.onclick = () => show(b.dataset.tab); });
setInterval(() => { if (!document.hidden && tab !== "settings") draw[tab]().catch(() => {}); }, 5000);
show("printers");
fromSlicer().catch((e) => toast(e.message));
