// docs.js: a project's Overview (your note and your .md files) and its 3MF files.
"use strict";

// --- Markdown -> page -------------------------------------------------------------------------
// marked turns the text into HTML, and DOMPurify takes out everything that could run or
// reach out: scripts, event handlers, styles, forms, frames. What's left is finished inside a
// <template>, where nothing loads yet, and only then put into the page. The page's Content-Security-Policy (main.py) is the
// second lock: even a script that got through both would not be run by the browser.
const CLEAN = { USE_PROFILES: { html: true }, ALLOW_DATA_ATTR: false, SANITIZE_NAMED_PROPS: true,
  FORBID_TAGS: ["style", "form", "button", "textarea", "select", "option", "dialog", "audio", "video", "source", "track", "map", "area", "template", "slot"],
  FORBID_ATTR: ["style", "class", "srcset", "background", "popover", "popovertarget", "autofocus", "contenteditable", "tabindex", "accesskey"] };
const ALERTS = { NOTE: "Note", TIP: "Tip", IMPORTANT: "Important", WARNING: "Warning", CAUTION: "Caution" };
const slugOf = (t) => t.toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, "").trim().replace(/\s/g, "-");

/** text: the Markdown. open(path): what to do with a link to another .md file; it says if it knows that file. */
function markdown(text, { breaks = false, open = null } = {}) {
  // Settings at the very top between two --- lines (front matter) are shown as what they are
  text = text.replace(/^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(\r?\n|$)/, (_, body) => `\`\`\`\n${body}\n\`\`\`\n`);
  const hold = document.createElement("template"), out = document.createElement("div"); out.className = "md";
  hold.innerHTML = DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks }), CLEAN);
  const el = hold.content;
  const heads = new Map();
  for (const h of el.querySelectorAll("h1,h2,h3,h4,h5,h6")) {
    const s = slugOf(h.textContent); let id = s;
    for (let n = 1; heads.has(id); n++) id = `${s}-${n}`;
    heads.set(id, h);
  }
  for (const a of el.querySelectorAll("a")) {
    const to = a.getAttribute("href") || "";
    if (to.startsWith("#")) {
      let name = to.slice(1); try { name = decodeURIComponent(name); } catch { /* as it is */ }
      a.onclick = (e) => { e.preventDefault(); const h = heads.get(name) || heads.get(slugOf(name)); if (h) h.scrollIntoView({ behavior: "smooth", block: "start" }); };
    } else if (/^(https?|mailto|tel):/i.test(to)) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
    else {                                             // a file next to this one: only other .md files can be opened
      a.removeAttribute("href");
      const go = open && open(to);
      if (go) { a.href = "#"; a.onclick = (e) => { e.preventDefault(); go(); }; } else if (to) a.title = `${to} isn't here`;
    }
  }
  for (const i of el.querySelectorAll("img")) {
    const src = i.getAttribute("src") || "";
    if (/^(https:|data:image\/)/i.test(src)) { i.loading = "lazy"; i.referrerPolicy = "no-referrer"; continue; }
    const s = document.createElement("span"); s.className = "dim"; s.textContent = `[Picture not here: ${i.alt || src || "no name"}]`; i.replaceWith(s);
  }
  for (const i of el.querySelectorAll("input")) { if (i.type !== "checkbox") i.remove(); else { i.disabled = true; const li = i.closest("li"); if (li) li.classList.add("task"); } }
  for (const t of el.querySelectorAll("table")) { const d = document.createElement("div"); d.className = "wide"; t.replaceWith(d); d.append(t); }
  for (const q of el.querySelectorAll("blockquote")) {  // GitHub's > [!NOTE] boxes
    const first = q.querySelector("p"), m = first && /^\s*\[!(\w+)\]\s*/.exec(first.textContent), kind = m && ALERTS[m[1].toUpperCase()];
    if (!kind || !first.firstChild || first.firstChild.nodeType !== 3) continue;
    first.firstChild.data = first.firstChild.data.replace(/^\s*\[!\w+\]\s*/, "");
    const b = document.createElement("b"); b.textContent = kind; q.prepend(b); q.classList.add("alert", kind.toLowerCase());
  }
  out.append(el);
  return out;
}

/** An .md file's text, whatever Windows saved it as. */
function decodeText(buffer) {
  const b = new Uint8Array(buffer);
  if (b[0] === 0xff && b[1] === 0xfe) return new TextDecoder("utf-16le").decode(b);
  if (b[0] === 0xfe && b[1] === 0xff) return new TextDecoder("utf-16be").decode(b);
  try { return new TextDecoder("utf-8", { fatal: true }).decode(b); } catch { return new TextDecoder("windows-1252").decode(b); }
}

// --- notes, on a project or on one of its stages ------------------------------------------------

/** Shows a note and lets you change it. stage null is the project itself. */
function noteBox(pid, stage, note, done) {
  const el = document.createElement("div"); el.className = "notes";
  const shown = () => {
    el.className = "notes"; el.replaceChildren();
    if (note) { const m = markdown(note.text, { breaks: true }); m.classList.add("note", "mine"); el.append(m); }
    const b = document.createElement("button"); b.className = "b small link"; b.textContent = note ? "Edit note" : "Add a note"; b.onclick = edit;
    el.append(b);
  };
  const edit = () => {
    el.className = "notes sendbox";                    // drawProjects leaves the page alone while one is open
    el.innerHTML = `<label>Note<textarea rows="5" maxlength="20000" placeholder="Anything you want to remember. **Bold**, lists and links work too."></textarea></label>
      <div class="btns"><button class="b main">Save</button><button class="b no">Cancel</button></div>`;
    const t = $("textarea", el), was = note ? note.text : ""; t.value = was;
    t.oninput = () => t.classList.toggle("dirty", t.value !== was);
    $(".main", el).onclick = async (e) => {
      e.target.disabled = true;
      try { await api(`/api/projects/${pid}/note`, { stage, text: t.value }); t.classList.remove("dirty"); el.className = "notes"; done(); }
      catch (x) { toast(x.message); e.target.disabled = false; }
    };
    $(".no", el).onclick = () => { if (!t.classList.contains("dirty") || confirm("Close without saving this note?")) shown(); };
    t.focus();
  };
  shown();
  return el;
}

/** Before the page is built anew on purpose: an unsaved note asks first. */
function mayLeave() {
  if ($("#projects textarea.dirty") && !confirm("Leave without saving this note?")) return false;
  $("#projects").replaceChildren();
  return true;
}

// --- Overview: the project's note, and its .md files with a picker ---------------------------------

const texts = new Map();                              // what was read before, so a refresh doesn't flicker
const remembered = (key, value) => { try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { /* no storage */ } return null; };

function drawOverview(box, p, post) {
  const note = document.createElement("div"); note.className = "card"; note.innerHTML = "<h2>Notes</h2>"; note.append(noteBox(p.id, null, p.note, redraw)); box.append(note);
  const el = document.createElement("div"); el.className = "card guides";
  el.innerHTML = `<h2>Guides</h2>${p.docs.length ? `<label>Show<select class="doc"></select></label><div class="dim when" style="margin-top:6px"></div><div class="text"></div>`
    : `<div class="dim" style="margin-top:8px">Add your .md files, like build instructions, build notes or the notes for one plate. Then pick here which one to read.</div>`}
    <div class="btns"><button class="b ${p.docs.length ? "small" : "main"} addmd">Add .md files</button>${p.docs.length ? `<a class="b small link save" download>Download</a><button class="b small link del">Delete</button>` : ""}</div>`;
  box.append(el);
  addOnly($(".addmd", el), p.id);
  if (!p.docs.length) return;
  const pick = $("select", el), folders = [...new Set(p.docs.map((d) => d.folder))], key = `mm-doc-${p.id}`;
  pick.innerHTML = folders.map((f) => { const o = p.docs.filter((d) => d.folder === f).map((d) => `<option value="${d.id}">${esc(d.title)}</option>`).join(""); return f ? `<optgroup label="${esc(f)}">${o}</optgroup>` : o; }).join("");
  const first = p.docs.find((d) => d.id === remembered(key)) || p.docs.find((d) => /^(read ?me|overview|index)$/i.test(d.title)) || p.docs.find((d) => /instruction/i.test(d.title)) || p.docs[0];
  const read = async (d, top) => {
    pick.value = d.id; remembered(key, d.id); $(".when", el).textContent = dated(d).replace(/^./, (c) => c.toUpperCase());
    const at = `/api/projects/${p.id}/docs/${d.id}/file`, out = $(".text", el), version = `${d.id}:${d.version}`;
    $(".save", el).href = `${at}?download=1`;
    $(".del", el).onclick = () => { if (confirm(`Delete "${d.title}" from the Pi? The file on your computer stays.`)) post(`docs/${d.id}/delete`); };
    try {
      if (!texts.has(version)) {
        out.textContent = "Reading...";
        const r = await fetch(at); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Error ${r.status}`);
        texts.set(version, decodeText(await r.arrayBuffer()));
      }
      if (pick.value !== d.id) return;                 // another one was picked meanwhile
      out.replaceChildren(markdown(texts.get(version), { open: (to) => sibling(p, d, to, read) }));
      if (top) el.scrollIntoView({ block: "start" });
    } catch (e) { out.textContent = e.message; }
  };
  pick.onchange = () => read(p.docs.find((d) => d.id === pick.value));
  read(first);
}

/** "../notes/plate-1.md" inside a guide: the guide it means, if it was added too. */
function sibling(p, from, to, read) {
  let path; try { path = decodeURIComponent(to.split(/[?#]/)[0]); } catch { return null; }
  const at = from.folder ? from.folder.split("/") : [];
  for (const bit of path.split("/")) { if (bit === "..") at.pop(); else if (bit && bit !== ".") at.push(bit); }
  const name = at.pop(), d = p.docs.find((x) => x.name === name && x.folder === at.join("/")) || p.docs.find((x) => x.name === name);
  return d ? () => read(d, true) : null;
}

/** A button that adds picked files to this project. */
function addOnly(button, pid) {
  button.disabled = !!upload.now;
  button.onclick = () => {
    const i = document.createElement("input"); i.type = "file"; i.multiple = true;      // no filter: phones gray out .md and .3mf files
    i.onchange = async () => { if (i.files.length) { try { await sendFiles([...i.files], pid); } catch (e) { toast(e.message); } upload.now = null; redraw(); } };
    i.click();
  };
}

// --- 3MF files -----------------------------------------------------------------------------------------

const big = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;

function drawBases(box, p, post) {
  const el = document.createElement("div"), all = p.bases.reduce((n, b) => n + b.size, 0); el.className = "card";
  el.innerHTML = `<h2>3MF files</h2><div class="dim" style="margin-top:8px">${p.bases.length ? "The slicer projects behind your plates. Open one in the slicer to change a plate and slice it again."
    : "Your slicer projects go here by themselves when they are in a zip or folder you add, so you can download them again later."}</div>
    <div class="btns">${p.bases.length ? `<a class="b main" href="/api/projects/${p.id}/bases.zip" download>Download all (${big(all)})</a>` : ""}<button class="b">Add 3MF files</button></div>`;
  addOnly($("button", el), p.id);
  box.append(el);
  const plates = new Map(p.stages.flatMap((s) => s.items.map((f) => [f.id, f.title])));
  for (const folder of new Set(p.bases.map((b) => b.folder))) {
    const card = document.createElement("div"); card.className = "card"; card.innerHTML = folder ? `<h2>${esc(folder)}</h2>` : "";
    for (const b of p.bases.filter((x) => x.folder === folder)) {
      const line = document.createElement("div"); line.className = "line plain";
      line.innerHTML = `<div><div class="file" title="${esc(b.name)}">${esc(b.title)}</div><div class="dim">${big(b.size)}, ${dated(b)}${b.for.length ? `, for ${b.for.map((f) => esc(plates.get(f))).join("; ")}` : ""}</div></div>
        <div class="btns"><a class="b small" href="/api/projects/${p.id}/bases/${b.id}/file" download>Download</a><button class="b small link">Delete</button></div>`;
      $("button", line).onclick = () => { if (confirm(`Delete ${b.name} from the Pi? The file on your computer stays.`)) post(`bases/${b.id}/delete`); };
      card.append(line);
    }
    box.append(card);
  }
}
