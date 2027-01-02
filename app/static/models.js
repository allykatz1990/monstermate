// models.js: a project's STL files, and picking the ones of a plate to slice it again.
"use strict";

const fileOf = (p, id) => `/api/projects/${p.id}/models/${id}/file`;

/**
 * Hands STL files to Pi Slicer and opens its page with them. parts: [{id, as_is, mirrored}]
 * The new tab is opened right at the tap, still empty: a browser stops a tab that opens by
 * itself a moment later. Answers the address, in case no tab could be opened at all.
 */
async function toPiSlicer(p, name, parts) {
  const page = window.open("", "_blank");
  if (page) { page.opener = null; page.document.body.textContent = "Sending the STL files to Pi Slicer..."; }
  try {
    const r = await api(`/api/projects/${p.id}/slice`, { name, parts }), at = new URL(r.path, r.pislicer);
    // "localhost" in the settings means the Pi itself, but for this browser it would mean your phone or PC
    if (/^(localhost|127\.|\[::1\])/.test(at.hostname)) at.hostname = location.hostname;
    if (page) page.location.replace(at.href);
    return { href: at.href, opened: !!page };
  } catch (e) { if (page) page.close(); throw e; }
}

// --- the STL files of a project ------------------------------------------------------------------

function drawModels(box, p, post) {
  const el = document.createElement("div"), all = p.models.reduce((n, m) => n + m.size, 0); el.className = "card";
  el.innerHTML = `<h2>STL files</h2><div class="dim" style="margin-top:8px">${p.models.length ? "Sorted by the batch of the plates they are on. Tap a batch to see its files. To slice one plate again, press Slice on that plate."
    : "Add the STL files of this project. Each one finds the plates its part is on, and you can send them to Pi Slicer from here."}</div>
    <div class="btns">${p.models.length ? `<a class="b main" href="/api/projects/${p.id}/models.zip" download>Download all (${big(all)})</a>` : ""}<button class="b">Add STL files</button></div>`;
  addOnly($("button", el), p.id);
  box.append(el);
  const items = p.stages.flatMap((s) => s.items), plates = new Map(items.map((f) => [f.id, f.title]));
  // Parts the plates name, but that have no STL here yet: good to know before you want to slice one again
  const missing = [...new Set(items.flatMap((f) => f.parts.filter((x) => !x.stls.length).map((x) => x.name)))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  if (p.models.length && missing.length) {
    const d = document.createElement("details"); d.className = "card stage";
    d.innerHTML = `<summary>${missing.length === 1 ? "1 part on your plates has" : `${missing.length} parts on your plates have`} no STL file here. <span class="dim">Tap to see which</span></summary><div class="dim" style="margin-top:8px">${missing.map(esc).join(", ")}</div>`;
    box.append(d);
  }
  // One card for each batch. A file without a folder of its own belongs to the batch of the plates it is on.
  for (const batch of p.batches) {
    const card = document.createElement("details"), mine = p.models.filter((x) => x.batches.includes(batch)), key = `${p.id}/stl/${batch}`; card.className = "card stage";
    const first = p.batches.length < 2;            // several batches start folded, so you see them all at once. `closed` holds the ones you turned the other way.
    card.open = first !== closed.has(key); card.ontoggle = () => { card.open === first ? closed.delete(key) : closed.add(key); };
    card.innerHTML = `<summary><div class="row"><h2>${esc(batch || (p.batches.length > 1 ? "Not in a batch" : "All files"))}</h2>${tag([`${mine.length} file${mine.length === 1 ? "" : "s"}`, ""])}</div>${batch || p.batches.length < 2 ? "" : `<div class="dim">On no plate here, and added without a folder or a zip of their own</div>`}
      <div class="btns"><button class="b small main batch">${batch ? "Slice this batch" : "Slice these"}</button></div></summary>`;
    $(".batch", card).onclick = (e) => { e.preventDefault(); openBatch(p, batch, box).catch((x) => toast(x.message)); };      // not also the card's own opening and closing
    for (const m of mine) {
      const line = document.createElement("div"); line.className = "line plain";
      line.innerHTML = `<div><div class="file" title="${esc(m.name)}">${esc(m.title)}</div><div class="dim">${big(m.size)}, ${dated(m)}</div><div class="dim">${m.on.length ? `On ${m.on.map((f) => esc(plates.get(f))).join("; ")}` : "Not on any plate here"}</div></div>
        <div class="btns"><button class="b small go">Slice</button><a class="b small" href="${fileOf(p, m.id)}" download>Download</a><button class="b small link">Delete</button></div>`;
      $(".go", line).onclick = async (e) => {
        e.target.disabled = true;
        try { const r = await toPiSlicer(p, m.title, [{ id: m.id, as_is: 1, mirrored: 0 }]); if (!r.opened) location.href = r.href; } catch (x) { toast(x.message); }
        e.target.disabled = false;
      };
      $(".link", line).onclick = () => { if (confirm(`Delete ${m.name} from the Pi? The file on your computer stays.`)) post(`models/${m.id}/delete`); };
      card.append(line);
    }
    box.append(card);
  }
}

// --- a whole plate ------------------------------------------------------------------------------------

/**
 * The parts of one plate, each with its STL and how many, as they are and mirrored. Names
 * and numbers come from the G-code. Which ones were mirrored no G-code says, so
 * shape-worker.js compares the shapes meanwhile. What you set yourself stays.
 */
function sliceBox(p, f, box) {
  let worker = null;
  const close = () => { if (worker) worker.terminate(); box.className = "s"; box.innerHTML = ""; };
  const file = (m) => `<option value="${m.id}">${esc(m.name)}${m.folder ? ` (${esc(m.folder)})` : ""}</option>`, byId = new Map(p.models.map((m) => [m.id, m]));
  if (box.close) box.close();
  box.close = close;
  box.className = "s sendbox";                       // drawProjects leaves the page alone while one is open
  box.innerHTML = `<div class="state dim" style="margin-top:10px"></div>${f.parts.map((part, i) => `<div class="part" data-i="${i}">
      <label>${esc(part.name)}<select><option value="">No STL file</option>${part.stls.map((id) => file(byId.get(id))).join("")}
        <optgroup label="Other STL files">${p.models.filter((m) => !part.stls.includes(m.id)).map(file).join("")}</optgroup></select></label>
      <label>As is<input type="number" inputmode="numeric" min="0" max="50" data-k="as_is" value="${part.stls.length ? part.count : 0}"></label>
      <label>Mirrored<input type="number" inputmode="numeric" min="0" max="50" data-k="mirrored" value="0"></label><div class="why"></div></div>`).join("")}
    <div class="btns"><button class="b main next">Choose the settings</button><button class="b no">Close</button></div>
    <div class="dim end" style="margin-top:10px">Next you check the settings, and the new file takes this plate's place. Or <button class="b small link open">open these parts in Pi Slicer</button></div>`;
  const rows = [...box.querySelectorAll(".part")], state = $(".state", box);
  const say = (row, text, kind = "") => { $(".why", row).innerHTML = text ? `<div class="note ${kind}">${esc(text)}</div>` : ""; };
  const check = () => { $(".next", box).disabled = $(".open", box).disabled = !rows.some((r) => $("select", r).value && [...r.querySelectorAll("input")].some((i) => +i.value > 0)); };
  rows.forEach((row, i) => {
    const part = f.parts[i], pick = $("select", row); pick.value = part.stls[0] || "";
    if (!part.stls.length) say(row, `No STL file here is called ${part.name}. Add it, pick another one, or leave this part out.`);
    row.oninput = () => { row.dataset.mine = "1"; check(); };
    pick.onchange = () => {
      const n = [...row.querySelectorAll("input")];
      if (!pick.value) n.forEach((x) => { x.value = 0; }); else if (!n.some((x) => +x.value)) n[0].value = part.count;
      say(row, pick.value && !part.stls.includes(pick.value) ? "This file has another name than the part on the plate, so check that it's the right one." : ""); check();
    };
  });
  check();
  $(".no", box).onclick = close;
  const chosen = () => rows.map((r) => ({ id: $("select", r).value, as_is: +$("[data-k=as_is]", r).value, mirrored: +$("[data-k=mirrored]", r).value })).filter((x) => x.id);
  $(".next", box).onclick = async (e) => {
    e.target.disabled = true;
    try { await openBatch(p, "", $("#projects"), { plate: f, parts: chosen().filter((x) => x.as_is + x.mirrored > 0) }); if (!box.isConnected && worker) worker.terminate(); } catch (x) { toast(x.message); }
    e.target.disabled = false;
  };
  $(".open", box).onclick = async (e) => {
    const parts = chosen();
    e.target.disabled = true;
    try {
      const r = await toPiSlicer(p, f.title, parts);
      $(".end", box).innerHTML = `${r.opened ? "Opened in a new tab." : "Ready."} <a href="${esc(r.href)}" target="_blank" rel="noopener">Open Pi Slicer with these parts</a>`;
    } catch (x) { toast(x.message); }
    e.target.disabled = false;
  };

  const known = f.parts.filter((x) => x.stls.length);
  if (!known.length) return;
  const ids = [...new Set(known.flatMap((x) => x.stls.slice(0, 4)))];
  state.textContent = "Comparing the shapes, to see which parts were printed mirrored...";
  worker = new Worker(`/static/shape-worker.js${new URL(document.querySelector('script[src*="models.js"]').src).search}`);
  const unsure = (why) => { state.innerHTML = `<div class="note">${esc(why)} If this plate had mirrored parts, set them yourself.</div>`; };
  worker.onerror = () => unsure("The shapes couldn't be compared.");
  worker.onmessage = ({ data }) => {
    worker.terminate(); worker = null;
    if (data.error) return unsure(`The shapes couldn't be compared: ${data.error}.`);
    state.textContent = "";
    rows.forEach((row, i) => {
      const part = f.parts[i], found = data.parts.filter((x) => x.model === part.name);
      if (!part.stls.length || row.dataset.mine) return;
      const good = found.filter((x) => x.fits), flipped = good.filter((x) => x.mirrored).length;
      if (found.length !== part.count || !found.length) return say(row, "The shape couldn't be compared. If some of these were mirrored, set that here.");
      const best = (good[0] || found.reduce((a, b) => (b.share < a.share ? b : a))).stl;
      if (best) $("select", row).value = best;
      if (!good.length) return say(row, "This STL isn't quite what was printed: it may be another version, or it was scaled or laid on another side. Check it, and if some of these were mirrored, set that here.");
      $("[data-k=mirrored]", row).value = flipped; $("[data-k=as_is]", row).value = part.count - flipped;
      const same = (flipped ? `${flipped === part.count ? (flipped === 1 ? "It was" : "They were") : `${flipped} of ${part.count} ${flipped === 1 ? "was" : "were"}`} printed mirrored.` : "");
      if (good.length < found.length) say(row, `${same} ${found.length - good.length} of ${part.count} didn't look like this STL, so check the numbers.`.trim());
      else if (same) say(row, same, "go");
    });
    if (!box.querySelector(".part .note")) state.textContent = "The shapes match, and no part was printed mirrored.";
    check();
  };
  worker.postMessage({ gcode: `/api/projects/${p.id}/files/${f.id}/gcode`, stls: Object.fromEntries(ids.map((id) => [id, fileOf(p, id)])), for: Object.fromEntries(known.map((x) => [x.name, x.stls.slice(0, 4)])) });
}
