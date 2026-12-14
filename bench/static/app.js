// Bench page: upload a document, run Word and Press, and look at the two side by side.

const $ = (id) => document.getElementById(id);
const state = {
  docs: [], doc: null, version: "v1", candidate: "press", mode: "side", boxes: true,
  renders: {}, compare: null, job: null, selected: null, polling: null,
};
const STEP_NAMES = {
  "render:word": "Word render", "render:press": "Press render (Word fonts)",
  "render:press-local": "Press render (local fonts)", "compare:word:press": "Compare",
  "compare:word:press-local": "Compare",
};
const PIPELINES = {
  press: ["render:word", "render:press", "compare:word:press"],
  "press-local": ["render:word", "render:press-local", "compare:word:press-local"],
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", ...options });
  const body = response.headers.get("content-type")?.includes("json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body?.error || body || `HTTP ${response.status}`);
  return body;
}

const file = (path) => `/api/files/${state.doc.id}/${path}`;
const versionUrl = () => `/api/documents/${state.doc.id}/versions/${state.version}`;
const short = (text, n = 10) => (text ? String(text).slice(0, n) : "—");
const commit = (tree, fallback) => {
  const [hash, changes] = String(tree || fallback || "").split("+");
  return hash ? `${hash.slice(0, 10)}${changes ? ` + changes ${changes.slice(0, 6)}` : ""}` : "—";
};
const when = (iso) => (iso ? new Date(iso).toLocaleString() : "");

// Documents and versions

async function loadDocuments(selectId) {
  const { documents } = await api("/api/documents");
  state.docs = documents;
  const wanted = selectId || state.doc?.id || new URLSearchParams(location.hash.slice(1)).get("doc") || documents[0]?.id;
  renderDocList();
  if (wanted && documents.some((d) => d.id === wanted)) await selectDocument(wanted);
  else renderAll();
}

function renderDocList() {
  $("docs").innerHTML = state.docs.length
    ? state.docs.map((d) => `<li><button data-doc="${d.id}" aria-current="${d.id === state.doc?.id}">${esc(d.title)}<small>${esc(when(d.created))}</small></button></li>`).join("")
    : `<li class="hint">Nothing uploaded yet.</li>`;
}

async function selectDocument(id) {
  state.doc = await api(`/api/documents/${id}`);
  state.version = state.doc.root;
  state.selected = null;
  history.replaceState(null, "", `#doc=${id}`);
  renderDocList();
  await loadResults();
  const jobs = (await api(`/api/documents/${id}/jobs`)).jobs;
  const active = jobs.find((j) => j.status === "queued" || j.status === "running") || jobs[0];
  if (active) watchJob(active.id, active);
}

async function loadResults() {
  const [word, press, local] = await Promise.all(["word", "press", "press-local"].map((r) => api(`${versionUrl()}/renders/${r}`)));
  state.renders = { word, press, "press-local": local };
  state.compare = await api(`${versionUrl()}/compare?left=word&right=${state.candidate}`);
  renderAll();
}

// Upload

async function upload(fileObj) {
  const drop = $("drop");
  $("upload-error").hidden = true;
  if (!fileObj) return;
  drop.classList.add("busy");
  try {
    const form = new FormData();
    form.append("file", fileObj);
    const doc = await api("/api/documents", { method: "POST", body: form });
    await loadDocuments(doc.id);
  } catch (error) {
    $("upload-error").textContent = error.message;
    $("upload-error").hidden = false;
  } finally {
    drop.classList.remove("busy");
  }
}

// Jobs

async function run(candidate) {
  state.candidate = candidate;
  const { job } = await api(`${versionUrl()}/jobs`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ steps: PIPELINES[candidate], force: $("force").checked }),
  });
  watchJob(job);
}

function watchJob(id, initial) {
  clearTimeout(state.polling);
  state.job = initial || { id, status: "queued", steps: [] };
  renderAll();
  const tick = async () => {
    try {
      state.job = await api(`/api/jobs/${id}`);
    } catch {
      state.job = { ...state.job, status: "error", error: "Bench restarted and lost this job. Run it again." };
    }
    renderSteps();
    if (state.job.status === "queued" || state.job.status === "running") {
      if (state.job.steps.some((s) => s.status === "done")) loadResults();
      state.polling = setTimeout(tick, 1500);
    } else {
      await loadResults();
    }
  };
  if (!initial || initial.status === "queued" || initial.status === "running") tick();
}

// Rendering the page

function renderAll() {
  const doc = state.doc;
  $("doc-title").innerHTML = doc ? `<b>${esc(doc.title)}</b> · ${esc(state.version)}` : "No document";
  $("run-word").disabled = $("run-local").disabled = !doc || ["queued", "running"].includes(state.job?.status);
  $("summary").hidden = !doc;
  $("empty").hidden = Boolean(doc);
  renderVersions();
  renderSteps();
  renderMetrics();
  renderControls();
  renderPages();
  renderSelection();
  renderWarnings();
  renderProvenance();
}

function renderVersions() {
  $("versions").innerHTML = state.doc
    ? state.doc.versions.map((v) => `<li><button data-version="${esc(v.id)}" aria-current="${v.id === state.version}">${esc(v.id)} ${v.parent ? "" : "· upload"}<small>${esc(when(v.created))}</small></button></li>`).join("")
    : "";
}

function renderSteps() {
  const job = state.job;
  const busy = ["queued", "running"].includes(job?.status);
  $("run-word").disabled = $("run-local").disabled = !state.doc || busy;
  if (!job || !job.steps?.length) { $("steps").innerHTML = ""; return; }
  const steps = job.steps.map((s) => `<span class="step ${s.status}">${esc(STEP_NAMES[s.name] || s.name)}${s.status === "cached" ? " (cached)" : ""}${s.seconds != null && s.status !== "cached" ? ` · ${s.seconds} s` : ""}</span>`);
  const error = job.status === "error" ? `<div class="step-error">${esc(job.error)}</div>` : "";
  $("steps").innerHTML = steps.join("") + error;
}

function renderMetrics() {
  const compare = state.compare;
  const m = compare?.metrics;
  if (!m) { $("metrics").innerHTML = ""; return; }
  if (!compare.current) {
    $("metrics").innerHTML = `<div class="stale">Comparison is out of date: a page was rendered again after it. Run the comparison again to see current numbers.</div>`;
    return;
  }
  const cand = state.renders[state.candidate];
  const loupe = compare.tree?.dirty ? { dirty: true } : null;
  const labels = [badges(cand) && `<span>${esc(cand.label)}:${badges(cand)}</span>`,
    badges(loupe) && `<span>Comparator:${badges(loupe)}</span>`].filter(Boolean).join(" ");
  const ratio = m.pixel_diff_ratio?.value;
  const pages = m.page_count_delta?.value;
  const regions = m.visual_region_count?.value;
  $("metrics").innerHTML = `
    <div><dt>Pixels that differ</dt><dd class="${ratio === 0 ? "zero" : ""}">${ratio == null ? "—" : (ratio * 100).toFixed(3)}<small> %</small></dd></div>
    <div><dt>Page count, Press minus Word</dt><dd class="${pages === 0 ? "zero" : ""}">${pages ?? "—"}</dd></div>
    <div><dt>Regions that differ</dt><dd class="${regions === 0 ? "zero" : ""}">${regions ?? "—"}</dd></div>
    ${labels ? `<div class="labels">${labels}</div>` : ""}`;
}

function renderControls() {
  document.querySelectorAll("[data-candidate]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.candidate === state.candidate));
  document.querySelectorAll("[data-mode]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.mode === state.mode));
  $("boxes").checked = state.boxes;
}

function badges(render) {
  if (!render) return "";
  return (render.dirty ? ' <span class="badge dirty">uncommitted changes</span>' : "") +
    (render.note ? ` <span class="badge note">${esc(render.note)}</span>` : "");
}

function boxesFor(pageIndex, side) {
  if (!state.compare?.current) return "";
  const diffs = state.compare.diffs || [];
  return diffs.filter((d) => d[side] && d[side].page === pageIndex && d[side].bbox).map((d) => {
    const [x0, y0, x1, y1] = d[side].bbox;
    const cls = ["box", d.root_cause ? "root" : "", state.selected === d.id ? "selected" : ""].join(" ");
    return `<rect class="${cls}" data-diff="${esc(d.id)}" x="${x0}" y="${y0}" width="${Math.max(x1 - x0, 1)}" height="${Math.max(y1 - y0, 1)}"><title>${esc(d.id)} · ${esc(d.kind)}</title></rect>`;
  }).join("");
}

function paper(page, side, extraImg = "") {
  if (!page) return `<div class="missing">No page ${side === "left" ? "from Word" : "from Press"}<br>at this position</div>`;
  return `<div class="paper ${state.boxes ? "" : "no-boxes"}">
      <img src="${file(page.png)}" alt="Page ${page.index + 1}" width="${page.width_pt}" height="${page.height_pt}" loading="lazy">${extraImg}
      <svg viewBox="0 0 ${page.width_pt} ${page.height_pt}" preserveAspectRatio="none">${boxesFor(page.index, side)}</svg>
    </div>`;
}

function renderPages() {
  const word = state.renders.word;
  const cand = state.renders[state.candidate];
  if (!state.doc || (!word && !cand)) {
    $("pages").innerHTML = state.doc ? `<div class="empty"><p><strong>Nothing rendered yet.</strong></p><p>Choose “Compare with Word” to render this version with Word and Press and mark the differences.</p></div>` : "";
    return;
  }
  const pairs = [];
  const count = Math.max(word?.pages.length || 0, cand?.pages.length || 0);
  for (let i = 0; i < count; i++) pairs.push({ index: i, left: word?.pages[i] || null, right: cand?.pages[i] || null });
  const candLabel = cand?.label || (state.candidate === "press" ? "Press · Word fonts" : "Press · local preview");
  $("pages").innerHTML = pairs.map((p) => {
    if (state.mode === "side") {
      return `<div class="pair">
        <figure class="sheet ref"><figcaption><b>Word</b> page ${p.index + 1}</figcaption>${paper(p.left, "left")}</figure>
        <figure class="sheet cand"><figcaption><b>${esc(candLabel)}</b> page ${p.index + 1}${badges(cand)}</figcaption>${paper(p.right, "right")}</figure>
      </div>`;
    }
    if (!p.left || !p.right) {
      return `<div class="pair single"><figure class="sheet"><figcaption>Page ${p.index + 1} exists on one side only</figcaption>${paper(p.left || p.right, p.left ? "left" : "right")}</figure></div>`;
    }
    const top = `<img class="top" src="${file(p.right.png)}" alt="" style="${state.mode === "onion" ? "opacity:var(--onion,.5)" : ""}">`;
    const caption = state.mode === "blink"
      ? `<figcaption>Page ${p.index + 1}: <b style="color:var(--ref)">Word</b> and <b style="color:var(--cand)">${esc(candLabel)}</b>${badges(cand)} alternate; anything that jumps differs</figcaption>`
      : `<figcaption class="onion">Word <input type="range" min="0" max="100" value="50" data-onion aria-label="Mix Word and Press"> ${esc(candLabel)}</figcaption>`;
    return `<div class="pair single"><figure class="sheet">${caption}${paper(p.left, "left", top).replace('class="paper', `class="paper ${state.mode === "blink" ? "blinking" : ""}`)}</figure></div>`;
  }).join("");
}

function renderSelection() {
  const d = (state.compare?.diffs || []).find((x) => x.id === state.selected);
  if (!d) { $("selection-body").outerHTML = `<p class="hint" id="selection-body">Click a box on a page to see what differs there.</p>`; return; }
  const box = (s) => (d[s]?.bbox ? `page ${d[s].page + 1}, ${d[s].bbox.map((v) => v.toFixed(1)).join(", ")} pt` : "—");
  $("selection-body").outerHTML = `<dl class="kv" id="selection-body">
    <dt>Region</dt><dd>${esc(d.id)}${d.root_cause ? " · first difference" : ""}</dd>
    <dt>Kind</dt><dd>${esc(d.kind)}</dd>
    <dt>Severity</dt><dd>${d.severity != null ? d.severity.toFixed(3) : "—"}</dd>
    <dt>Changed pixels</dt><dd>${esc(d.evidence?.changed_pixels ?? "—")}</dd>
    <dt>Word</dt><dd>${box("left")}</dd>
    <dt>Press</dt><dd>${box("right")}</dd>
  </dl>`;
}

function renderWarnings() {
  const list = [state.renders.word, state.renders[state.candidate]].filter(Boolean)
    .flatMap((r) => (r.warnings || []).map((w) => ({ ...w, from: r.label })));
  $("warnings").innerHTML = list.length
    ? list.map((w) => `<div class="warning"><b>${esc(w.from)}</b>: ${esc(w.code)}${w.feature ? ` <code>${esc(w.feature)}</code>` : ""}${w.count ? ` × ${esc(w.count)}` : ""}${w.message ? `<br>${esc(w.message)}` : ""}</div>`).join("")
    : `<p class="hint">No warnings.</p>`;
}

function renderProvenance() {
  const items = [state.renders.word, state.renders[state.candidate]].filter(Boolean).map((r) => {
    const p = r.provenance || {};
    const build = p.host?.reference_build;
    return `<div class="prov"><h3>${esc(r.label)}${badges(r)}</h3>
      <dl class="kv">
        <dt>Implementation</dt><dd>${esc(p.impl)} ${esc(p.version)}</dd>
        <dt>Commit</dt><dd>${esc(commit(r.tree?.tree, p.commit))}</dd>
        ${build ? `<dt>Word build</dt><dd>${esc(build)}</dd>` : ""}
        <dt>Fontset</dt><dd>${esc(short((p.fontset || "").replace("sha256:", ""), 12))}</dd>
        <dt>Status</dt><dd>${esc(r.status)} · ${esc(r.page_count)} page(s)</dd>
        <dt>Rendered</dt><dd>${esc(when(r.created))}${r.seconds != null ? ` in ${r.seconds} s` : ""}</dd>
        <dt>PDF</dt><dd><a href="${file(r.pdf)}" target="_blank" rel="noopener">open</a></dd>
      </dl></div>`;
  });
  const c = state.compare;
  if (c) {
    items.push(`<div class="prov"><h3>Comparison</h3><dl class="kv">
      <dt>Comparator</dt><dd>${esc(c.provenance?.impl)} ${esc(commit(c.tree?.tree))}</dd>
      <dt>Report</dt><dd><a href="${file(c.report)}" target="_blank" rel="noopener">report.json</a></dd></dl></div>`);
  }
  $("provenance").innerHTML = items.join("") || `<p class="hint">Run a comparison first.</p>`;
}

// Events

document.addEventListener("click", async (event) => {
  const t = event.target.closest("button, rect");
  if (!t) return;
  if (t.dataset.doc) await selectDocument(t.dataset.doc);
  else if (t.dataset.version) { state.version = t.dataset.version; await loadResults(); }
  else if (t.dataset.candidate) { state.candidate = t.dataset.candidate; state.selected = null; await loadResults(); }
  else if (t.dataset.mode) { state.mode = t.dataset.mode; renderControls(); renderPages(); }
  else if (t.dataset.diff) { state.selected = state.selected === t.dataset.diff ? null : t.dataset.diff; renderPages(); renderSelection(); }
});
document.addEventListener("input", (event) => {
  if (event.target.matches("[data-onion]")) event.target.closest(".sheet").style.setProperty("--onion", event.target.value / 100);
});
$("boxes").addEventListener("change", (e) => { state.boxes = e.target.checked; renderPages(); });
$("run-word").addEventListener("click", () => run("press"));
$("run-local").addEventListener("click", () => run("press-local"));
$("file").addEventListener("change", (e) => upload(e.target.files[0]));
const drop = $("drop");
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); upload(e.dataTransfer.files[0]); });

const theme = localStorage.getItem("bench-theme");
if (theme) document.documentElement.dataset.theme = theme;
$("theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("bench-theme", document.documentElement.dataset.theme);
});

if (new URLSearchParams(location.search).has("key")) history.replaceState(null, "", "/" + location.hash);
loadDocuments().catch((error) => { $("empty").innerHTML = `<p><strong>Bench could not load.</strong></p><p>${esc(error.message)}</p>`; });
