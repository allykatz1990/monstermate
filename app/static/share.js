// share.js: packing a project up for someone else, and the list of plates that comes with such a project.
// Nothing is sent from here. You get a zip on your own computer, and decide yourself who gets it.
"use strict";

async function openShare(p, box) {
  let s = await api(`/api/projects/${p.id}/share`);
  const el = document.createElement("div"); el.className = "sendbox batchbox";       // .sendbox: the refresh leaves the page alone
  const ticked = { models: true, bases: true, plates: true, docs: new Set(), notes: new Set() };      // guides and notes were written for yourself: they wait for your tick
  const draw = () => {
    const files = (k, name, more) => { const f = s[k]; return f.count || f.kept.length ? `<label class="tick"><input type="checkbox" data-k="${k}" ${ticked[k] && f.count ? "checked" : ""} ${f.count ? "" : "disabled"}><span>${f.count} ${name}${f.count === 1 ? "" : "s"}, ${big(f.bytes)}</span></label><div class="dim under">${more}</div>
      ${f.kept.length ? `<div class="note under">${f.kept.length} stay${f.kept.length === 1 ? "s" : ""} here because of your words: ${f.kept.map((x) => `${esc(x.title)} ("${esc(x.word)}")`).join(", ")}</div>` : ""}` : ""; };
    const texts = (k) => s[k].map((x) => `<label class="tick"><input type="checkbox" data-k="${k}" data-id="${esc(x.id)}" ${ticked[k].has(x.id) && !x.word ? "checked" : ""} ${x.word ? "disabled" : ""}><span>${esc(x.title)}${x.folder ? ` <span class="dim">${esc(x.folder)}</span>` : ""}</span></label>
      ${x.word ? `<div class="note under">Stays here: it has "${esc(x.word)}" in it</div>` : x.hints.length ? `<div class="note under">Has ${esc(x.hints.join(" and "))} in it</div>` : ""}`).join("");
    el.innerHTML = `<div class="card"><div class="row"><h2>Share this project</h2><button class="b small link no">Back</button></div>
        <div class="dim" style="margin-top:8px">This makes one zip on your computer, and you decide who gets it. Someone else adds it to their own MonsterMate, picks their printer, and slices it as a batch.</div>
        ${s.name ? `<div class="note bad">The project's name has "${esc(s.name)}" in it, which is on your list. Nothing can go out until one of them changes.</div>` : ""}
        ${files("models", "STL file", "The parts themselves.")}${files("bases", "3MF file", "With the slicer's settings. Sliced files, printer addresses, names and folders are taken out of the copies.")}
        ${s.plates + s.plates_kept ? `<label class="tick"><input type="checkbox" data-k="plates" ${ticked.plates ? "checked" : ""}><span>The list of ${s.plates} plate${s.plates === 1 ? "" : "s"}</span></label><div class="dim under">Which parts are on each and how many, so the counts are filled in for them.${s.plates_kept ? ` ${s.plates_kept} more stay${s.plates_kept === 1 ? "s" : ""} here because of your words.` : ""}</div>` : ""}</div>
      ${s.docs.length + s.notes.length ? `<div class="card"><h2>Guides and notes</h2><div class="dim" style="margin-top:8px">They go out as you wrote them, so read one before you tick it.</div>${texts("docs")}${texts("notes")}</div>` : ""}
      <div class="card"><h2>Words that never go out</h2><div class="dim" style="margin-top:8px">A file, guide or note with one of these in its name or text stays here, ticked or not. Put a comma between them. The list itself isn't shared.</div>
        <label>Words<input type="text" class="words" value="${esc(s.words.join(", "))}" autocomplete="off"></label><div class="btns"><button class="b small keep">Save and check again</button></div></div>
      <div class="card"><div class="dim">Never in the zip: sliced files, time lapses, what is printed, and your printers, addresses and passwords.</div><div class="btns"><button class="b main go" ${s.name ? "disabled" : ""}>Make the zip</button></div><div class="done"></div></div>`;
    $(".no", el).onclick = () => { el.remove(); redraw(); };
    el.onchange = (e) => { const { k, id } = e.target.dataset; if (!k) return; if (id === undefined) ticked[k] = e.target.checked; else e.target.checked ? ticked[k].add(id) : ticked[k].delete(id); };
    const check = async () => { s = await api(`/api/projects/${p.id}/share/words`, { words: $(".words", el).value.split(",") }); draw(); };
    $(".keep", el).onclick = () => check().catch((e) => toast(e.message));
    $(".go", el).onclick = async () => {
      try {
        const typed = $(".words", el).value.split(",").map((w) => w.trim()).filter(Boolean).join(", ");
        if (typed !== s.words.join(", ")) { await check(); return toast("Your words are saved. Look the list over, then make the zip."); }
        const r = await api(`/api/projects/${p.id}/share`, { models: ticked.models, bases: ticked.bases, plates: ticked.plates, docs: [...ticked.docs], notes: [...ticked.notes] });
        const a = document.createElement("a"); a.href = r.path; a.download = ""; a.click();
        $(".done", el).innerHTML = `<div class="note go">The zip is on its way to your computer.${s.docs.length && !ticked.docs.size ? " No guide is in it, so they won't see your settings or how it goes together." : ""}</div>`;
      } catch (e) { toast(e.message); }
    };
  };
  draw(); box.replaceChildren(el); scrollTo(0, 0);
}

// A project that came in as such a zip: its maker's plates, which were sliced for another printer and so didn't come along.
function planCard(p) {
  const el = document.createElement("details"), folders = [...new Set(p.plan.plates.map((x) => x.stage))], n = p.plan.plates.length; el.className = "card stage"; el.open = !p.files;
  el.innerHTML = `<summary><div class="row"><h2>The plates it came with</h2>${tag([`${n} plate${n === 1 ? "" : "s"}`, ""])}</div><div class="dim">Not sliced for your printer yet. Under STL files, press Slice this batch: the copies are filled in from this list.</div></summary>`;
  for (const f of folders) {
    const part = document.createElement("div"); part.innerHTML = f ? `<h3 style="margin:16px 0 0">${esc(f)}</h3>` : "";
    if (p.plan.notes[f]) { const m = markdown(p.plan.notes[f], { breaks: true }); m.classList.add("note", "mine"); part.append(m); }
    for (const x of p.plan.plates.filter((y) => y.stage === f)) part.insertAdjacentHTML("beforeend", `<div class="line plain"><div><div class="file">${esc(x.title)}</div><div class="dim">${esc([x.material, x.parts.map((y) => `${y.count} ${y.name}${y.mirrored ? ` (${y.mirrored} mirrored)` : ""}`).join(", ")].filter(Boolean).join(": "))}</div></div></div>`);
    el.append(part);
  }
  return el;
}
