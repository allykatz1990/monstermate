// batch.js: the screen that slices a whole batch of STL files in one go.
// The server read the guides (guide.py). Here you see what it found for every file, change
// what you like, and pick the printer and, for each material, its profiles. Those come from
// Pi Slicer, so any printer with a profile there works.
"use strict";

const LEFT_OUT = { dont: "The guide says not to print this one", optional: "Optional in the guide", spare: "On none of the plates this came with" };

// again: {plate, parts: [{id, as_is, mirrored}]} slices that one plate again, and the new file takes its place.
async function openBatch(p, folder, box, again = null) {
  const f0 = again && again.plate, many = new Map();             // two parts on a plate may have picked the same STL file
  if (again) for (const x of again.parts) { const was = many.get(x.id) || [0, 0]; many.set(x.id, [was[0] + x.as_is, was[1] + x.mirrored]); }
  const [b, all] = await Promise.all([api(`/api/projects/${p.id}/batch?${new URLSearchParams(again ? { plate: f0.id, parts: [...many.keys()].join() } : { folder })}`), api("/api/slicer/profiles")]);
  if (b.printing) return toast("This plate is printing right now. Slice it again when it's done.");
  if (!all.machine.length) return toast("Add a printer profile in Pi Slicer first");
  if (!all.machine.some((m) => m.bed)) return toast("Pi Slicer needs its 0.5.0 update first, to slice a plate that is laid out here");
  const el = document.createElement("div"); el.className = `sendbox batchbox${again ? " again" : ""}`;        // .sendbox: the refresh leaves the page alone
  const label = (m) => m.label + (m.bed ? `, bed ${m.bed.join(" x ")} mm` : "");
  const option = (v, text, on) => `<option value="${esc(v)}" ${on ? "selected" : ""}>${esc(text)}</option>`;
  const read = b.files.filter((f) => f.guide), kinds = [...new Set([...all.filament.map((f) => f.material), ...read.map((f) => f.guide.values.material)].filter(Boolean))].sort();
  const mirrors = b.also.includes("mirrored parts"), rest = b.also.filter((x) => x !== "mirrored parts").join(" and ");
  if (again) for (const f of b.files) {          // how many was checked on the step before, and the material is the one on the plate
    const g = f.guide || (f.guide = { values: {}, from: {}, lies: "", note: "", skip: "" }), [count, mirrored] = many.get(f.id);
    Object.assign(g.values, { count, mirrored }, f0.material ? { material: f0.material } : {}); g.skip = ""; g.first = false;
  }
  // The printer to begin with: the one of last time. A print profile can belong to another printer here than it did in
  // the slicer on your computer, so for one plate the printer that last time's profiles go with comes first.
  const was = b.was || {}, have = (kind) => all[kind].find((x) => x.name === was[kind]), fitting = (m) => ["process", "filament"].filter((k) => have(k) && (have(k).machines || []).includes(m.name)).length;
  const begin = (again && all.machine.filter((m) => m.bed && fitting(m)).sort((x, y) => fitting(y) - fitting(x) || (y.name === was.machine) - (x.name === was.machine))[0] || all.machine.find((m) => m.name === all.picks.last) || { name: all.defaults.machine }).name;
  const also = again ? [] : [mirrors && "Some of these parts are needed mirrored, so check the Mirrored boxes.", rest && `The guide also talks about ${rest}. That comes from the print profile.`].filter(Boolean);
  el.innerHTML = `<div class="card"><div class="row"><h2>${again ? `Slice ${esc(f0.title)} again` : folder ? `Slice ${esc(folder)}` : "Slice a batch"}</h2><button class="b small link no">Back</button></div>
      <div class="dim" style="margin-top:8px">${b.files.length} STL file${b.files.length === 1 ? "" : "s"}. ${again ? "The settings start out like last time. An empty box leaves it to the profile." : `${b.sliced ? "The copies are the ones on the plates of this batch. " : ""}${b.docs.length ? `Read from <b>${b.docs.map(esc).join(", ")}</b>. Boxes with a dashed edge weren't in there, so look at those first. An empty box leaves it to the profile.` : b.sliced ? "Boxes with a dashed edge are a guess, so look at those first." : p.plan ? "The copies are the ones on the plates this project came with." : "No guide here says anything about them. Add an .md file with a table, or fill it in yourself."}`}</div>${b.docs.length || b.sliced || p.plan ? also.map((t) => `<div class="note">${t}</div>`).join("") : ""}
      <label>Printer<select class="machine">${all.machine.map((m) => option(m.name, label(m), m.name === begin)).join("")}</select></label>
      <div class="mats"></div>${again && (was.process || was.filament) ? `<div class="dim" style="margin-top:10px">Last time it was sliced with ${[was.filament, was.process].filter(Boolean).map((x) => `<b>${esc(x)}</b>`).join(" and ")}${was.nozzle ? `, at <b>${was.nozzle}°C</b>` : ""}${have("filament") && have("process") ? "" : ", which Pi Slicer doesn't have under that name"}.</div>` : ""}
      <div class="btns"><button class="b small add">Add a profile</button></div><div class="news"></div></div>
    <div class="card"><h2 class="plates"></h2><label class="tick"><input type="checkbox" class="few" checked><span>Use as few plates as possible</span></label>
      <div class="dim" style="margin-top:4px">A part may be turned on the plate to fit, but it always lies on the side it was made to lie on. Untick a part in the list to give it a plate of its own.</div><div class="beds"></div></div>
    <div class="card"><div class="row"><h2 class="sum"></h2></div><div class="takes"></div></div>
    <div class="card out"><h2>Left out</h2><div class="dim" style="margin-top:6px">Tick one to slice it after all.</div><div class="leaves"></div></div>
    <div class="card">${again ? `<div class="dim">The new file takes this plate's place when it's done. Until then the old one stays, so a slice that fails costs you nothing.</div>${f0.printed ? `<div class="note">This plate is marked as printed. The new file starts without that mark.</div>` : ""}` : ""}<label class="to" style="margin-top:0">Put the plates in the folder<input type="text" class="stage" maxlength="80" value="${esc(folder || `Batch ${new Date().toLocaleDateString("en-US", { month: "short", day: "numeric" })}`)}"></label><div class="twice"></div><div class="btns"><button class="b main go"></button></div><div class="dim why" style="margin-top:10px"></div></div>`;

  const gap = (v) => v === undefined && !again ? " class=\"gap\"" : "";               // the guide said nothing about this one
  const num = (k, name, v, max) => `<label${gap(v)}>${name}<input type="number" inputmode="numeric" data-k="${k}" min="${k === "infill_pct" ? 0 : 1}" max="${max}" value="${v ?? ""}" placeholder="profile"></label>`;
  const rows = b.files.map((f) => {
    const g = f.guide, v = (g || {}).values || {}, row = document.createElement("div"); row.className = "bl"; row.file = f;
    row.innerHTML = `<input type="checkbox" aria-label="Slice ${esc(f.name)}" ${!read.length || g && !g.skip ? "checked" : ""}>
      <div class="what"><div class="file"><b>${esc(f.name)}</b> <span class="tag on"></span></div><div class="dim">${esc([g && g.lies && `Lies ${g.lies[0].toLowerCase()}${g.lies.slice(1)}`, f.size && `${f.size.map(Math.round).join(" x ")} mm`].filter(Boolean).join(", "))}</div>
        <div class="says"></div>${g && g.note && g.skip !== "dont" ? `<div class="dim tip">${esc(g.note)}</div>` : ""}</div>
      <div class="sets"><label>Share plate<input type="checkbox" class="share" aria-label="${esc(f.name)} may share a plate" checked></label><label${gap(v.count)}>Copies<input type="number" inputmode="numeric" data-k="count" min="0" max="50" value="${v.count ?? 1}"></label><label${mirrors ? gap(v.count) : ""}>Mirrored<input type="number" inputmode="numeric" data-k="mirrored" min="0" max="50" value="${v.mirrored ?? 0}"></label>
        <label${gap(v.material)}>Material<select data-k="material"><option value="">Pick</option>${kinds.map((k) => option(k, k, k === v.material)).join("")}</select></label>
        ${num("walls", "Walls", v.walls, 20)}${num("infill_pct", "Infill %", v.infill_pct, 100)}
        <label${gap(v.supports)}>Supports<select data-k="supports">${[["", "profile"], ["0", "Off"], ["1", "On"]].map(([k, n]) => option(k, n, k === (v.supports === undefined ? "" : v.supports ? "1" : "0"))).join("")}</select></label></div>`;
    return row;
  });
  const fresh = new Set(p.stages.flatMap((s) => s.items).filter((f) => !f.printed).map((f) => f.id)), waiting = new Set(p.models.filter((m) => m.on.some((f) => fresh.has(f))).map((m) => m.id));
  let laid = {}, now = [];                                                        // the beds as they are drawn, which is what gets sliced
  const on = (r) => r.firstElementChild.checked, get = (r, k) => $(`[data-k=${k}]`, r).value;
  const machine = () => all.machine.find((m) => m.name === $(".machine", el).value), picked = again ? { [`${begin} ${f0.material}`]: { filament: was.filament, process: was.process, nozzle: have("filament") ? was.picked : null } } : {}, heats = {};

  // The guide's layer height is only shown: the height belongs to the print profile, with its speeds.
  const layers = (k, q) => {
    const said = [...new Set(rows.filter((r) => on(r) && get(r, "material") === k).map((r) => ((r.file.guide || {}).values || {}).layer_height).filter(Boolean))];
    return q && +q.layer_height && said.some((h) => Math.abs(h - q.layer_height) > .001) ? `<div class="note">The guide says ${said.join(" and ")} mm layers, and this print profile makes ${+q.layer_height} mm ones.</div>` : "";
  };

  // The nozzle temperature for one material. Empty leaves it to the filament profile, and the grey number is what that
  // one prints at. Pi Slicer only changes it for these plates: the profile keeps its own.
  const HEAT = [150, 350], heatBad = (x) => x.validity.badInput || (x.value !== "" && !(+x.value >= HEAT[0] && +x.value <= HEAT[1]));
  function heat() {
    el.querySelectorAll(".mat").forEach(async (x) => {
      const q = new URLSearchParams({ machine: machine().name, filament: $("[data-kind=filament]", x).value }).toString(), box = $("[data-kind=nozzle]", x);
      if (!$("[data-kind=filament]", x).value) { box.placeholder = "profile"; return; }
      heats[q] = heats[q] || api(`/api/slicer/temperature?${q}`).then((r) => r.nozzle, () => null);       // no answer: the box still works
      box.placeholder = await heats[q] || "profile";
    });
  }

  // The profiles for one material: only ones that are made of it and suit the printer, so ASA can't end up on PETG.
  function materials() {
    const m = machine().name, used = [...new Set(rows.filter(on).map((r) => get(r, "material")).filter(Boolean))].sort();
    $(".mats", el).innerHTML = used.map((k) => {
      const fits = (x) => (x.machines || []).includes(m), fil = all.filament.filter((x) => x.material === k && fits(x)), pro = all.process.filter(fits), was = picked[`${m} ${k}`] || (all.picks[m] || {})[k] || {};
      const one = (list, want) => list.find((x) => x.name === want) || (list.length === 1 ? list[0] : null);
      const f = one(fil, was.filament || all.defaults.filament), q = one(pro, was.process || (all.defaults.process_by_material || {})[k] || all.defaults.process);
      const pick = (list, got, kind, none) => `<select data-kind="${kind}">${got ? "" : `<option value="">${list.length ? "Pick one" : none}</option>`}${list.map((x) => option(x.name, x.label, got && x.name === got.name)).join("")}</select>`;
      return `<div class="mat" data-m="${esc(k)}"><div class="tag">${esc(k)}, ${rows.filter((r) => on(r) && get(r, "material") === k).length} files</div><div class="two"><label>Filament profile${pick(fil, f, "filament", `No ${esc(k)} profile for this printer`)}</label><label>Print profile${pick(pro, q, "process", "No print profile for this printer")}</label>
        <label>Nozzle temperature, °C<input type="number" inputmode="numeric" data-kind="nozzle" min="${HEAT[0]}" max="${HEAT[1]}" value="${was.nozzle || ""}" placeholder="profile"></label></div>${layers(k, q)}</div>`;
    }).join("");
    heat();
  }
  const pieces = (r, k) => Math.min(50, Math.max(0, Math.round(+get(r, k)) || 0));
  // Lay the ticked files out on beds (layout.js) and draw them, as seen from above with the front at the bottom.
  function lay() {
    const m = machine(), parts = rows.filter((r) => on(r) && r.file.rows).map((r) => ({ id: r.file.id, rows: r.file.rows, size: r.file.size, count: pieces(r, "count"), mirrored: pieces(r, "mirrored"),
      group: get(r, "material") || "No material yet", first: !!(r.file.guide || {}).first, pack: $(".share", r).checked }));
    if (!m.bed) { $(".plates", el).textContent = "Plates"; $(".beds", el).innerHTML = `<div class="note">This printer's profile doesn't say how big its bed is</div>`; return 0; }
    // Typing in a box that moves nothing, like the walls, needs no new layout
    const same = JSON.stringify([m.name, parts.map(({ rows, size, ...rest }) => rest)]);
    if (same !== laid.same) laid = { same, ...LAYOUT.pack(parts, { size: m.bed, low: m.bed_low, shape: m.bed_shape, exclude: m.bed_exclude }, 5, 1) };
    const { beds, out } = laid, name = Object.fromEntries(rows.map((r) => [r.file.id, r.file.name])), many = new Set(beds.map((b) => b.group)).size > 1;
    $(".plates", el).textContent = `${beds.length} plate${beds.length === 1 ? "" : "s"}`;
    now = beds;
    $(".beds", el).replaceChildren(...beds.map((b, i) => {
      const card = document.createElement("div"), c = document.createElement("canvas"), k = 2, look = getComputedStyle(document.documentElement), color = (v) => look.getPropertyValue(v).trim(), key = (q) => q.id + (q.mirror ? " mirrored" : ""), seen = [...new Set(b.parts.map(key))];
      c.width = b.w * k; c.height = b.h * k; const g = c.getContext("2d");
      g.strokeStyle = color("--line"); g.lineWidth = 1; for (let s = 50; s < Math.max(b.w, b.h); s += 50) { g.strokeRect(s * k + .5, -1, 9999, 9999); g.strokeRect(-1, -1, 9999, c.height - s * k + .5); }
      for (const q of b.parts) {
        g.fillStyle = color(["--accent", "--sun", "--go", "--dim"][seen.indexOf(key(q)) % 4]); let mass = 0, mx = 0, my = 0;
        q.runs.forEach((line, y) => { for (let j = 0; j < line.length; j += 2) { const w = line[j + 1] - line[j]; g.fillRect((q.x + line[j]) * k, c.height - (q.y + y + 1) * k, w * k, k + .5); mass += w; mx += w * (line[j] + w / 2); my += w * y; } });
        const size = Math.max(8, Math.min(17, Math.sqrt(mass) * .55));       // small parts get a small number
        const x = (q.x + mx / mass) * k, y = c.height - (q.y + my / mass) * k; g.fillStyle = color("--card"); g.beginPath(); g.arc(x, y, size, 0, 7); g.fill();
        g.fillStyle = color("--text"); g.font = `600 ${Math.round(size * 1.2)}px system-ui`; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(seen.indexOf(key(q)) + 1, x, y + 1);
      }
      c.setAttribute("role", "img"); c.setAttribute("aria-label", `Plate ${i + 1} from above`);
      card.className = "bed"; card.append(c);
      card.insertAdjacentHTML("beforeend", `<b>${again && beds.length === 1 ? esc(f0.title) : `Plate ${i + 1}`}${b.first ? ", print first" : ""}</b><div class="dim">${many ? `${esc(b.group)}: ` : ""}${seen.map((k, j) => { const n = b.parts.filter((q) => key(q) === k).length; return `${j + 1} ${esc(name[k.split(" ")[0]])}${k.includes(" ") ? " mirrored" : ""}${n > 1 ? ` x${n}` : ""}`; }).join(", ")}</div>`);
      return card;
    }));
    for (const r of rows) { const at = beds.flatMap((b, i) => (b.parts.some((q) => q.id === r.file.id) ? [i + 1] : [])); $(".tag.on", r).textContent = !on(r) ? "" : out.includes(r.file.id) ? "No room" : at.length && !(again && beds.length === 1) ? `Plate ${at.join(", ")}` : ""; }
    return beds.length;
  }
  function check() {
    const bed = machine().bed; let n = 0, all_ = 0; const open = new Set();
    for (const r of rows) {
      const s = r.file.size, big = bed && s && !((s[0] <= bed[0] && s[1] <= bed[1]) || (s[1] <= bed[0] && s[0] <= bed[1])) || (bed && s && s[2] > bed[2]), g = r.file.guide;
      const tick = r.firstElementChild; if (big) tick.checked = false; tick.disabled = !!big;
      const says = big ? ["Too big for this printer's bed", "bad"] : on(r) && !get(r, "material") ? ["Pick a material", ""] : !on(r) && !g ? ["Not in the guide", "dim"] : g && g.skip ? [LEFT_OUT[g.skip], on(r) ? "" : "dim"] : null;
      $(".says", r).innerHTML = says ? `<div class="${says[1] === "dim" ? "dim" : `note ${says[1]}`}">${esc(says[0])}</div>` : "";
      if (on(r)) { n++; all_ += pieces(r, "count") + pieces(r, "mirrored"); if (!get(r, "material")) open.add("a material for every file"); }
      const home = $(on(r) ? ".takes" : ".leaves", el); if (r.parentElement !== home) home.append(r);
    }
    for (const h of [".takes", ".leaves"]) $(h, el).append(...rows.filter((r) => r.parentElement === $(h, el)));      // back in the guide's order
    $(".out", el).hidden = n === rows.length;
    el.querySelectorAll(".mat select").forEach((x) => { if (!x.value) open.add(`${x.closest(".mat").dataset.m}'s ${x.dataset.kind === "process" ? "print" : "filament"} profile`); });
    el.querySelectorAll("[data-kind=nozzle]").forEach((x) => { if (heatBad(x)) open.add(`a nozzle temperature from ${HEAT[0]} to ${HEAT[1]}°C for ${x.closest(".mat").dataset.m}`); });
    const plates = lay(), few = $(".few", el), shares = rows.filter(on).map((r) => $(".share", r).checked);
    few.checked = shares.every(Boolean); few.indeterminate = !few.checked && shares.some(Boolean);
    const twice = again ? 0 : rows.filter((r) => on(r) && waiting.has(r.file.id)).length;
    $(".twice", el).innerHTML = twice ? `<div class="note">${twice === 1 ? "1 of these parts is" : `${twice} of these parts are`} on a plate in this project that isn't printed yet. Delete the old plates if the new ones replace them.</div>` : "";
    $(".sum", el).textContent = `${n} file${n === 1 ? "" : "s"} to slice`;
    $(".go", el).textContent = `Slice ${plates} plate${plates === 1 ? "" : "s"}`; $(".go", el).disabled = !n || open.size > 0;
    $(".why", el).textContent = open.size ? `Still to pick: ${[...open].join(", ")}.` : `${all_} part${all_ === 1 ? "" : "s"} on ${plates} plate${plates === 1 ? "" : "s"}, so ${plates} file${plates === 1 ? "" : "s"} to print. Pi Slicer makes them one at a time, and they land in this project's plates. Nothing prints by itself.`;
    if (again) {                                                          // one plate for one plate
      $(".go", el).textContent = "Slice and replace this plate"; $(".go", el).disabled = !n || open.size > 0 || plates !== 1;
      if (!open.size) $(".why", el).textContent = plates > 1 ? "These parts don't fit on one plate like this, so they can't replace one. Take a part out, or go back and open them in Pi Slicer." : "You can close this page while Pi Slicer works. Nothing prints by itself.";
    }
  }
  el.oninput = (e) => {
    if (e.target.matches(".few")) for (const r of rows) $(".share", r).checked = e.target.checked;
    const label = e.target.closest(".gap"); if (label) label.classList.remove("gap");      // you've decided it now
    const m = e.target.closest(".mat");
    if (m) { const k = `${machine().name} ${m.dataset.m}`; picked[k] = { ...picked[k], [e.target.dataset.kind]: e.target.value };
      if (e.target.dataset.kind === "filament") { picked[k].nozzle = $("[data-kind=nozzle]", m).value = ""; heat(); } }      // a temperature was meant for the profile it was typed next to
    else if (e.target.dataset.k === "material") for (const r of rows) { const s = $("[data-k=material]", r); if (on(r) && !s.value) s.value = e.target.value; }      // the first one you pick goes for all that have none yet
    if (!m && !["count", "mirrored", "walls", "infill_pct", "supports"].includes(e.target.dataset.k)) { check(); materials(); }                     // first what fits the bed, then how many of each material
    check();
  };
  $(".add", el).onclick = () => {
    const i = document.createElement("input"); i.type = "file"; i.multiple = true; i.accept = ".json,.zip,.orca_printer,.orca_filament,.bbscfg,.bbsflmt";
    i.onchange = async () => {
      const news = []; $(".add", el).disabled = true;
      for (const f of i.files) {
        try {
          const r = await put(`/api/slicer/profiles?name=${encodeURIComponent(f.name)}`, f, () => {});
          r.added.forEach((x) => news.push(["go", `Added ${x.name}`])); r.exists.forEach((x) => news.push(["go", `${x.name} is there already`])); r.skipped.forEach((x) => news.push(["bad", `${x.name}: ${x.reason}`]));
          if (!r.added.length && !r.exists.length && !r.skipped.length) news.push(["bad", `${f.name} holds no profile to pick`]);
        } catch (e) { news.push(["bad", `${f.name}: ${e.message}`]); }
      }
      $(".news", el).innerHTML = news.map(([c, t]) => `<div class="note ${c}">${esc(t)}</div>`).join("");
      try { Object.assign(all, await api("/api/slicer/profiles")); } catch (e) { toast(e.message); }
      const s = $(".machine", el), was = s.value; s.innerHTML = all.machine.map((m) => option(m.name, label(m), m.name === was)).join("");
      $(".add", el).disabled = false; check(); materials(); check();
    };
    i.click();
  };
  $(".go", el).onclick = async () => {
    const row = Object.fromEntries(rows.map((r) => [r.file.id, r])), number = (v) => (v === "" ? null : +v);
    const plates = now.map((b) => {
      const m = [...el.querySelectorAll(".mat")].find((x) => x.dataset.m === b.group), ids = [...new Set(b.parts.map((q) => q.id))];
      return { material: b.group, filament: $("[data-kind=filament]", m).value, process: $("[data-kind=process]", m).value, nozzle: number($("[data-kind=nozzle]", m).value), parts: ids.map((id) => ({
        id, at: b.parts.filter((q) => q.id === id).map((q) => ({ x: q.x, y: q.y, spin: q.spin, mirror: q.mirror })), walls: number(get(row[id], "walls")), infill_pct: number(get(row[id], "infill_pct")),
        supports: get(row[id], "supports") === "" ? null : get(row[id], "supports") === "1" })) };
    });
    $(".go", el).disabled = true;
    try {
      await api(`/api/projects/${p.id}/batch`, { machine: machine().name, stage: $(".stage", el).value, plates, again: again ? f0.id : null });
      el.remove(); part = "plates"; remembered("mm-part", part); redraw(); scrollTo(0, 0);
    } catch (e) { toast(e.message); $(".go", el).disabled = false; }
  };
  $(".no", el).onclick = () => { el.remove(); redraw(); };
  check(); materials(); check();
  box.replaceChildren(el); scrollTo(0, 0);
}

// How far the batch is, on top of the project's page.
function batchCard(p, post) {
  const b = p.batch, el = document.createElement("div"), count = (...s) => b.plates.filter((x) => s.includes(x.status)).length, done = count("done"), bad = count("failed"), stopped = count("stopped"); el.className = "card";
  const words = { waiting: ["Waiting", ""], sending: ["Sending", "warn"], slicing: ["Slicing", "warn"], done: ["Done", "go"], failed: ["Failed", "bad"], stopped: ["Stopped", ""] };
  el.innerHTML = `<div class="row"><h2>${b.again ? (b.busy ? "Slicing a plate again" : bad ? "The plate couldn't be sliced" : stopped ? "The slicing was stopped" : "The plate is replaced") : b.busy ? "Slicing a batch" : bad ? "The batch has problems" : stopped ? "The batch was stopped" : "The batch is done"}</h2>${tag([`${done} of ${b.plates.length}`, done === b.plates.length ? "go" : ""])}</div>
    ${b.busy ? bar(done / b.plates.length) : ""}<div class="dim" style="margin-top:8px">${!b.again ? `The plates go in the folder ${esc(b.stage)}.` : done ? "The new file is in this plate's place." : "The old file stays until the new one is done."} ${b.busy ? "You can close this page." : "Nothing was printed: send a plate when you're ready."}</div>${b.trouble ? `<div class="note">${esc(b.trouble)}</div>` : ""}`;
  for (const x of b.plates) {
    const line = document.createElement("div"); line.className = "line plain";
    line.innerHTML = `<div><div class="file">${esc(x.title)}</div><div class="dim">${x.status === "done" ? `${time(x.seconds)}, ${Math.round(x.grams)} g` : `${x.parts} part${x.parts === 1 ? "" : "s"}`}</div>${x.error ? `<div class="note bad">${esc(x.error)}</div>` : ""}</div>${tag(words[x.status])}`;
    el.append(line);
  }
  const btns = document.createElement("div"); btns.className = "btns";
  btns.innerHTML = `${count("waiting") ? `<button class="b small" data-w="stop">Stop after this plate</button>` : ""}${!b.busy && bad + stopped ? `<button class="b small main" data-w="again">${b.again ? "Try it again" : `Slice the other ${bad + stopped}`}</button>` : ""}${b.busy ? "" : `<button class="b small link" data-w="hide">Hide this list</button>`}`;
  btns.querySelectorAll("button").forEach((x) => { x.onclick = () => post(`batch/${x.dataset.w}`); });
  el.append(btns);
  return el;
}
