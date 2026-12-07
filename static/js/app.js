/* =============================================================================
   Folio — app.js
   The interface's behavior. It never touches files: it asks Python (through
   the API) and draws the answers on screen.

   Sections:
     1. Talking to Python      5. Library: shelf (3D view)
     2. Small helpers          6. Library: card, findings, chart, list, filters
     3. Folio, the character   7. Plan (preview)
     4. Navigation & scanning  8. Start-up
                               9. Organize, history & undo
   ============================================================================= */

// =============================================================================
// 1. TALKING TO PYTHON
// =============================================================================

const TOKEN = document.querySelector('meta[name="folio-token"]').content;

/** The single door to Python. Adds the security token to every request. */
async function api(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json", "X-Folio-Token": TOKEN },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

/** Ask about a job every 250 ms until it finishes. */
async function pollJob(jobId, onUpdate) {
  while (true) {
    const job = await api("GET", `/api/jobs/${jobId}`);
    if (job.status !== "running") return job;
    onUpdate(job);
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
}

// Everything the interface currently knows, in one place.
const state = {
  jobId: null,              // the finished scan job (the proposal is built from it)
  analysis: null,           // scan + analysis result from Python
  proposal: null,           // latest organization proposal
  planDirty: false,         // proposal changed while the Plan wasn't visible
  excludedPaths: new Set(),
  excludedCategories: new Set(),
  planOpen: new Map(),      // category -> expanded? (user's choice in the Plan)
  planShowAll: new Set(),   // categories where the user asked to see every file
  mode: "shelf",            // library view: shelf | chart | list
  sort: { key: "name", dir: 1 },
  rowLimit: 200,
  shelf: { files: [], items: [], spans: [], width: 0, offset: 0, selected: null, drawn: "" },
};

const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

// =============================================================================
// 2. SMALL HELPERS
// =============================================================================

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const numberFormat = new Intl.NumberFormat();
const plural = (n, word) => `${numberFormat.format(n)} ${word}${n === 1 ? "" : "s"}`;
const isVisible = (viewName) => !$(`section.view[data-view="${viewName}"]`).hidden;

/** Make text safe to insert into HTML (a file could be named "a<b>&c"). */
function esc(value) {
  return String(value).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function formatSize(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
  return `${i === 0 ? bytes : bytes.toFixed(bytes < 10 ? 1 : 0)} ${units[i]}`;
}

function formatDate(iso) {
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** Rebuild the usual one-object-per-file analysis from Python's packed form
 *  (analyzer.py, to_compact): columns + a table of folders + bit flags.
 *  The reason sentence follows the same rules as analyzer.categorize(). */
const FLAG = { loose: 1, hidden: 2, cloud: 4, duplicate: 8, large: 16, old: 32, similar: 64 };
function inflateAnalysis(r) {
  if (!r.compact) return r;
  const F = r.files, sep = r.root.endsWith("\\") ? "" : "\\";
  const files = new Array(F.name.length);
  for (let i = 0; i < files.length; i++) {
    const name = F.name[i], ext = F.ext[i], dir = r.dirs[F.dir[i]], flags = F.flags[i];
    const category = r.categories[F.cat[i]];
    const rel = dir ? `${dir}\\${name}` : name;
    const tags = [];
    if (flags & FLAG.duplicate) tags.push("duplicate");
    if (flags & FLAG.large) tags.push("large");
    if (flags & FLAG.old) tags.push("old");
    if (flags & FLAG.similar) tags.push("similar");
    files[i] = {
      name, extension: ext, size: F.size[i], modified_ts: F.mtime[i],
      modified: new Date(F.mtime[i] * 1000).toISOString(),
      path: r.root + sep + rel, relative_path: rel, category,
      category_reason: !ext ? "No file extension, so the type is unknown"
        : category === "Other" ? `Extension ${ext} is not in FOLIO's list of known types`
        : `Extension ${ext} is listed under ${category}`,
      is_loose: !!(flags & FLAG.loose), hidden_or_system: !!(flags & FLAG.hidden), cloud_only: !!(flags & FLAG.cloud),
      tags,
    };
  }
  return { ...r, files };
}

// Sorting 100,000 names with localeCompare is slow; a reusable Collator is much faster.
const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

/** Path relative to the scanned folder: "C:\...\Messy\Docs\a.pdf" -> "Docs\a.pdf" */
function relative(path) {
  const root = state.analysis.root;
  return path.startsWith(root) ? path.slice(root.length).replace(/^[\\/]/, "") : path;
}

function folderName(path) {
  return path.split(/[\\/]/).filter(Boolean).pop() || path;
}

// One color per category: images pink, documents blue... used everywhere.
const CATEGORY_COLORS = {
  Documents: "#3781fc", Spreadsheets: "#2fbf7a", Presentations: "#f08a3c", Images: "#ee5b95",
  Videos: "#f0564f", Audio: "#f2c037", Applications: "#7d8794", Archives: "#b07a4c",
  Web: "#22c3c3", Other: "#b3b7bd",
};
const colorFor = (category) => CATEGORY_COLORS[category] || "#b3b7bd";
/** A glossy category pill. "dot" = small CSS gloss. "swatch" = real liquid glass
 *  over a color core (see applySwatchGlass). */
const pill = (category, size = "dot") => size === "swatch"
  ? `<span class="swatch" style="--c:${colorFor(category)}"><i class="swatch-core"></i><i class="swatch-glass"></i></span>`
  : `<span class="dot" style="--c:${colorFor(category)}"></span>`;

/** Turn the swatches inside `container` into liquid glass. Old instances are
 *  destroyed first, so redrawing never piles up hidden SVG filters. */
function applySwatchGlass(container) {
  (container._glass || []).forEach((g) => g.destroy());
  container._glass = [...container.querySelectorAll(".swatch-glass")].map((el) =>
    liquidGlass(el, { scale: -26, chroma: 3, border: 0.12, mapBlur: 4, blur: 0.6, saturate: 1.6, fallbackBlur: 4 }));
}

const ICON_FOLDER = `<svg class="icon" viewBox="0 0 24 24"><path d="M3.5 6.5A1.5 1.5 0 0 1 5 5h4l2 2.5h8A1.5 1.5 0 0 1 20.5 9v9A1.5 1.5 0 0 1 19 19.5H5A1.5 1.5 0 0 1 3.5 18z"/></svg>`;
const ICON_FILE = `<svg class="icon" viewBox="0 0 24 24"><path d="M7 3.5h6.5L18 8v12a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20z"/><path d="M13.5 3.5V8H18"/></svg>`;

/** A storage bar + legend, used by the chart and the plan. */
function renderDistribution(perCategory) {
  const entries = Object.entries(perCategory).sort((a, b) => b[1].size - a[1].size);
  const total = entries.reduce((sum, [, info]) => sum + info.size, 0) || 1;
  const segments = entries.map(([cat, info]) =>
    `<span style="width:${(info.size / total) * 100}%;--c:${colorFor(cat)}" title="${esc(cat)}: ${formatSize(info.size)}"></span>`).join("");
  const legend = entries.map(([cat, info]) => `
    <div class="legend-item">
      ${pill(cat, "swatch")}
      <span class="name">${esc(cat)}</span>
      <span class="meta">${numberFormat.format(info.count)} · ${formatSize(info.size)}</span>
    </div>`).join("");
  return `<div class="bar">${segments}</div><div class="legend">${legend}</div>`;
}

// =============================================================================
// 3. FOLIO, THE CHARACTER
// =============================================================================
// Every element with class "folio" is Folio. Its mood is a CSS class that
// changes its color, eyes and movement. Its eyes follow the pointer.

const MOODS = ["scanning", "happy", "angry", "worried", "lost", "eager"];
let moodTimer = null;

/** mood: "idle" or one of MOODS. `ms` returns to idle after a while. */
function setMood(mood, ms = 0) {
  clearTimeout(moodTimer);
  $$(".folio:not(.keep-mood)").forEach((el) => {
    el.classList.remove(...MOODS.map((m) => `is-${m}`));
    if (mood !== "idle") el.classList.add(`is-${mood}`);
  });
  if (ms) moodTimer = setTimeout(() => setMood("idle"), ms);
}

// Eyes follow the pointer. requestAnimationFrame = at most once per screen refresh.
let lookFrame = null;
document.addEventListener("pointermove", (event) => {
  if (lookFrame) return;
  lookFrame = requestAnimationFrame(() => {
    lookFrame = null;
    for (const el of $$(".folio")) {
      const box = el.getBoundingClientRect();
      if (!box.width) continue;                         // hidden on this screen
      const dx = event.clientX - (box.left + box.width / 2);
      const dy = event.clientY - (box.top + box.height / 2);
      const distance = Math.hypot(dx, dy) || 1;
      const reach = box.width * 0.11;
      const pull = Math.min(1, distance / 300);
      el.style.setProperty("--lx", `${(dx / distance) * reach * pull}px`);
      el.style.setProperty("--ly", `${(dy / distance) * reach * 0.7 * pull}px`);
    }
  });
});

// =============================================================================
// 4. NAVIGATION & SCANNING
// =============================================================================

const STEP_ORDER = ["home", "results", "preview"];

// Every liquid-glass element, so we can draw its map the instant it appears.
// A hidden element has no size, so its map can't be drawn in advance; drawing
// it synchronously right after un-hiding means the browser's FIRST painted
// frame already has correct glass (no visible "loading"). Unchanged sizes
// cost nothing: the module skips them.
let glassInstances = [];
function warmGlass(scope) {
  for (const { el, glass } of glassInstances) if (scope.contains(el)) glass.refresh();
}

function showView(name) {
  if (name !== "results") closeCard(true);
  $$("section.view").forEach((view) => (view.hidden = view.dataset.view !== name));
  $(".commit-bar").hidden = name !== "preview";
  $$(".step").forEach((step) => {
    step.classList.toggle("active", step.dataset.view === name);
    step.classList.toggle("done", STEP_ORDER.indexOf(step.dataset.view) < STEP_ORDER.indexOf(name));
  });
  warmGlass(document.body);      // after all layout changes above; hidden ones are skipped
  $('.icon-button[data-view="history"]').classList.toggle("active", name === "history");
  window.scrollTo(0, 0);
  if (name === "results" && state.mode === "shelf") setShelfOffset(state.shelf.offset);
  if (name === "preview" && state.planDirty) renderPreview();
  if (name === "history") renderHistory();
}

$$("button[data-view]").forEach((el) => el.addEventListener("click", () => showView(el.dataset.view)));

$("#theme-toggle").addEventListener("click", () => {
  const systemDark = matchMedia("(prefers-color-scheme: dark)").matches;
  const current = document.documentElement.dataset.theme || (systemDark ? "dark" : "light");
  const next = current === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("folio-theme", next);
});

/** Home screen text + folder state, all in one place. */
function setHome({ title, line, label, meta, busy = false, error = false }) {
  $("#home-title").textContent = title;
  $("#home-line").textContent = line;
  $("#folder-label").textContent = label;
  $("#folder-meta").textContent = meta;
  $("#choose-folder").classList.toggle("busy", busy);
  $(".hello").classList.toggle("error", error);
  $("#stop-scan").hidden = !busy;                       // Stop is only offered while reading
  $("#show-path").hidden = busy || !$("#path-form").hidden;
  if (busy) { $("#stop-scan").disabled = false; $("#stop-scan").textContent = "Stop"; }
}

$("#stop-scan").addEventListener("click", async () => {
  if (!state.scanJobId) return;
  $("#stop-scan").disabled = true;
  $("#stop-scan").textContent = "Stopping…";
  await api("POST", `/api/jobs/${state.scanJobId}/cancel`).catch(() => {});
});

const HOME_IDLE = {
  title: "Hi, I'm Folio.", line: "Hand me a folder.",
  label: "Choose a folder", meta: "Nothing changes until you say so",
};

function describeJob(job) {
  if (job.phase === "hashing") return `Comparing ${plural(job.progress, "file")} for duplicates`;
  if (job.phase === "scanning") return `${plural(job.progress, "file")} found`;
  return "Starting";
}

async function startScan(path, note = "") {
  if ($("#choose-folder").classList.contains("busy")) return;
  const name = folderName(path.trim().replace(/"/g, "")) || "your folder";
  showView("home");
  setMood("scanning");
  setHome({ title: `Reading ${name}…`, line: note || "Names, sizes and dates only. I won't change anything.",
            label: name, meta: "Starting", busy: true });

  let jobId;
  try {
    ({ job_id: jobId } = await api("POST", "/api/scan", { path }));
  } catch (error) {
    return showScanError(error.message);
  }

  state.scanJobId = jobId;
  let job;
  try {
    job = await pollJob(jobId, (j) => { $("#folder-meta").textContent = describeJob(j); });
  } catch (error) {
    return showScanError("I lost contact with my engine. Try restarting Folio.");
  } finally {
    state.scanJobId = null;
  }
  if (job.status === "cancelled") {
    setMood("idle");
    setHome({ ...HOME_IDLE, title: "Stopped.", line: `I stopped reading ${name}. Nothing was changed.` });
    return;
  }
  if (job.status === "error") return showScanError(job.error);

  // Fresh results: reset everything that belonged to the previous folder.
  Object.assign(state, { jobId, analysis: inflateAnalysis(job.result), proposal: null, rowLimit: 200 });
  state.excludedPaths.clear();
  state.excludedCategories.clear();
  state.planOpen.clear();
  state.planShowAll.clear();
  state.shelf.offset = 0;
  state.shelf.selected = null;

  setHome(HOME_IDLE);
  $$('.step[data-view="results"], .step[data-view="preview"]').forEach((b) => (b.disabled = false));
  resetFilters();
  renderLibrary();
  showView("results");
  setMood(job.result.stats.loose_files ? "happy" : "lost", 2800);
  loadProposal();                          // prepare the plan in the background
}

/** Folio reacts to WHY it failed: not allowed (angry), not found (lost), other (worried). */
function showScanError(message) {
  let mood = "worried", title = "Something went wrong.";
  if (/protected|too broad|entire drive/i.test(message)) { mood = "angry"; title = "I'm not allowed in there."; }
  else if (/does not exist|not a folder|no folder|full folder path/i.test(message)) { mood = "lost"; title = "I can't find that one."; }
  setMood(mood, 4200);
  setHome({ ...HOME_IDLE, title, line: message, error: true });
}

$("#choose-folder").addEventListener("click", async () => {
  if ($("#choose-folder").classList.contains("busy")) return;
  try {
    const { path } = await api("POST", "/api/pick-folder");
    if (path) startScan(path);
  } catch (error) {
    showScanError("I lost contact with my engine. Try restarting Folio.");
  }
});

$("#show-path").addEventListener("click", () => {
  $("#path-form").hidden = false;
  $("#show-path").hidden = true;
  $("#path-input").focus();
});

// The Scan button wakes up (glossy blue) only when there is a path to scan.
$("#path-input").addEventListener("input", () => {
  const ready = $("#path-input").value.trim().length > 0;
  $("#scan-path").disabled = !ready;
  $("#scan-path").classList.toggle("primary", ready);
});

$("#path-form").addEventListener("submit", (event) => {
  event.preventDefault();                  // stop the browser from reloading the page
  if ($("#path-input").value.trim()) startScan($("#path-input").value);
});

$("#rescan").addEventListener("click", () => startScan(state.analysis.root));

// --- Drag-and-drop ---
// The page shows the drag; Python (pywebview) reads the dropped item's real
// path and calls window.folioDropped() with it.

let dragDepth = 0;          // dragenter/dragleave fire for every child element: count them
let dropTimer = null;
const isFileDrag = (event) => [...(event.dataTransfer?.types || [])].includes("Files");
const isBusy = () => $("#choose-folder").classList.contains("busy") || modalBusy || !$("#modal").hidden;

function setDragging(on) {
  const home = isVisible("home");
  $("#choose-folder").classList.toggle("drop-ready", on && home);
  $("#drop-overlay").hidden = !(on && !home);
  if (on) {
    setMood("eager");
    if (home) setHome({ title: "Drop it in!", line: "I'll read it. Nothing changes until you say so.",
                        label: "Drop to open", meta: "Folder or file" });
  } else if (!$("#choose-folder").classList.contains("busy")) {
    setMood("idle");
    if (home) setHome(HOME_IDLE);
  }
}

document.addEventListener("dragenter", (event) => {
  if (!isFileDrag(event) || isBusy()) return;
  event.preventDefault();
  if (dragDepth++ === 0) setDragging(true);
});
document.addEventListener("dragover", (event) => {
  if (isFileDrag(event)) event.preventDefault();   // required, or the drop is refused
});
document.addEventListener("dragleave", (event) => {
  if (!isFileDrag(event) || dragDepth === 0) return;
  if (--dragDepth === 0) setDragging(false);
});
document.addEventListener("drop", (event) => {
  event.preventDefault();                          // never let the window open the file
  const wasDragging = dragDepth > 0;
  dragDepth = 0;
  if (!wasDragging) return;
  setDragging(false);
  // In the Folio window, Python answers within a moment. In a normal browser
  // nobody will: browsers hide where dropped items come from.
  dropTimer = setTimeout(() => showScanError(
    "Drag-and-drop works in the Folio window. In a browser, use the folder picker or paste a path."), 1500);
});

window.folioDropped = ({ path, kind, name, count }) => {
  clearTimeout(dropTimer);
  if (isBusy()) return;
  if (!path) return showScanError("I couldn't tell where that came from. Try dropping a folder from File Explorer.");
  let note = "";
  if (kind === "file") note = `${name} is a file, so I'm reading the folder it's in.`;
  if (count > 1) note = `${note} You dropped ${count} items: I'm starting with the first.`.trim();
  startScan(path, note);
};
$("#to-preview").addEventListener("click", () => showView("preview"));

// =============================================================================
// 5. LIBRARY: SHELF (the axonometric view)
// =============================================================================
// "Virtualized": we compute a position for EVERY file, but only draw the
// sheets near the visible part of the shelf. 20,000 files cost the same as 50.

const SHEET_GAP = 24;           // distance between two sheets (px)
const DIVIDER_GAP = 58;         // extra room around a category divider
const DRAW_MARGIN = 500;        // also draw this many px beyond each edge

// The shelf fills the window's height, and the sheets scale with it, so a big
// window gets a big shelf and a small one a compact shelf, with the same
// composition. SHELF_BASE is the height the sheets were designed for.
// Offsets are screen pixels; item positions (x) are shelf units (x * k = px).
const SHELF_BASE = 470;
function shelfScale() {
  const h = $("#shelf").clientHeight || SHELF_BASE;
  return Math.max(0.6, Math.min(1.3, h / SHELF_BASE));
}

/** Compute every sheet's position (cheap), then draw the visible ones. */
function buildShelf() {
  const order = categoryOrder();
  const rank = Object.fromEntries(order.map((c, i) => [c, i]));
  const files = filteredFiles().sort((a, b) => rank[a.category] - rank[b.category] || collator.compare(a.name, b.name));

  const counts = {};
  for (const f of files) counts[f.category] = (counts[f.category] || 0) + 1;

  const items = [], spans = [];
  let x = 60, last = null;
  files.forEach((f, i) => {
    if (f.category !== last) {
      if (last !== null) { x += DIVIDER_GAP - SHEET_GAP; spans[spans.length - 1].end = x; }
      items.push({ kind: "divider", x, category: f.category, count: counts[f.category] });
      spans.push({ category: f.category, start: x, end: x, count: counts[f.category] });
      x += DIVIDER_GAP;
      last = f.category;
    }
    items.push({ kind: "sheet", x, i });
    x += SHEET_GAP;
  });
  if (spans.length) spans[spans.length - 1].end = x;

  Object.assign(state.shelf, { files, items, spans, width: x + 260, drawn: "" });
  $("#shelf-hint").textContent = files.length
    ? `${plural(files.length, "file")} · scroll, drag or use the map to browse · click a file`
    : "No files match these filters.";
  $("#shelf-map").hidden = !files.length;
  $("#shelf-map-segments").innerHTML = spans.map((s, i) =>
    `<span data-i="${i}" style="flex:${s.end - s.start} 0 0;--c:${colorFor(s.category)}"></span>`).join("");
  setShelfOffset(state.shelf.offset);
  drawShelf(true);
}

/** Draw only the items between the left and right edge (+ margin). */
function drawShelf(force = false) {
  const { items, offset, files, selected } = state.shelf;
  const viewport = $("#shelf").clientWidth || 900, k = state.shelf.k || 1;
  const from = -offset / k - DRAW_MARGIN, to = (-offset + viewport) / k + DRAW_MARGIN;

  let first = items.findIndex((it) => it.x >= from);
  if (first === -1) first = items.length;
  let end = first;
  while (end < items.length && items[end].x <= to) end++;
  const key = `${first}:${end}`;
  if (!force && key === state.shelf.drawn) return;   // same sheets as last time
  state.shelf.drawn = key;

  $("#shelf-track").innerHTML = items.slice(first, end).map((it) => {
    if (it.kind === "divider") {
      return `<div class="divider" style="--x:${it.x}px;--c:${colorFor(it.category)}">
        <span class="div-name">${esc(it.category)}</span><span class="div-count">${numberFormat.format(it.count)}</span></div>`;
    }
    const f = files[it.i];
    const flag = f.tags.includes("duplicate") ? `<span class="flag" title="Duplicate"></span>` : "";
    return `<div class="sheet${selected === f.path ? " selected" : ""}" data-i="${it.i}"
      style="--x:${it.x}px;--c:${colorFor(f.category)}" title="${esc(f.name)}">
      ${flag}<span class="sheet-name">${esc(f.name)}</span><span class="sheet-ext">${esc(f.extension || "—")}</span></div>`;
  }).join("");
}

/** The map's thumb geometry, in px of the map bar. */
const THUMB_MIN = 36;
function mapThumb() {
  const bar = $("#shelf-map").clientWidth || 1;
  const viewport = $("#shelf").clientWidth || 900;
  const total = (state.shelf.width || 1) * (state.shelf.k || 1);      // whole shelf, screen px
  const size = Math.min(bar, Math.max(THUMB_MIN, (bar * viewport) / total));
  const range = Math.max(1, total - viewport);                        // how far the shelf can scroll
  return { bar, size, travel: bar - size, range, progress: Math.min(1, Math.max(0, -state.shelf.offset / range)) };
}
/** Put the thumb's left edge at `left` px (clamped): the shelf follows. */
function thumbTo(left) {
  const t = mapThumb();
  setShelfOffset(-(t.travel > 0 ? Math.min(1, Math.max(0, left / t.travel)) : 0) * t.range);
}

let drawFrame = null;
function setShelfOffset(value) {
  const viewport = $("#shelf").clientWidth || 900;
  const k = (state.shelf.k = shelfScale());
  const min = Math.min(0, viewport - state.shelf.width * k);
  state.shelf.offset = Math.max(min, Math.min(0, value));
  $("#shelf-track").style.setProperty("--offset", `${state.shelf.offset}px`);
  $("#shelf-track").style.setProperty("--k", k.toFixed(4));

  // Map window: a scrollbar thumb. It always stays inside the bar, never
  // shrinks below a comfortable size (a 100,000-file shelf would make it a
  // dot), and its position is how far along the shelf you are.
  const t = mapThumb();
  $("#shelf-window").style.left = `${t.progress * t.travel}px`;
  $("#shelf-window").style.width = `${t.size}px`;

  if (!drawFrame) drawFrame = requestAnimationFrame(() => { drawFrame = null; drawShelf(); });
}

$("#shelf").addEventListener("wheel", (event) => {
  // The shelf takes the vertical wheel only when the page itself can't scroll
  // (the normal case: the Library fits the window). In a small window where the
  // page does scroll, a vertical wheel scrolls the page; sideways wheel,
  // Shift+wheel, dragging and the map still browse the shelf.
  const sideways = Math.abs(event.deltaX) > Math.abs(event.deltaY) || event.shiftKey;
  const pageScrolls = document.documentElement.scrollHeight > document.documentElement.clientHeight + 1;
  if (!sideways && pageScrolls) return;
  event.preventDefault();
  const delta = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
  setShelfOffset(state.shelf.offset - delta);
}, { passive: false });

// The category map under the shelf works like a scrollbar:
//   · click a colour       → jump to the start of that category
//   · drag the window      → it follows the pointer (grabbed where you held it)
//   · press and slide      → scrub: the window's centre follows the pointer
//   · hover                → the category's name shows above the map
// While dragging, the shelf follows instantly (no easing), like a real scrollbar.
const map = $("#shelf-map");
const mapX = (event) => event.clientX - map.getBoundingClientRect().left;   // px along the bar
const segmentAt = (event) => document.elementsFromPoint(event.clientX, event.clientY)
  .find((el) => el.parentElement?.id === "shelf-map-segments");

let scrub = null;
map.addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  const x = mapX(event), t = mapThumb(), left = t.progress * t.travel;
  // Held on the thumb: keep hold of that spot. Anywhere else: the thumb centres on the pointer.
  scrub = { x: event.clientX, moved: false, grab: x >= left && x <= left + t.size ? x - left : t.size / 2 };
  map.setPointerCapture(event.pointerId);
});
map.addEventListener("pointermove", (event) => {
  showMapLabel(event);
  if (!scrub) return;
  if (!scrub.moved && Math.abs(event.clientX - scrub.x) < 4) return;
  if (!scrub.moved) { scrub.moved = true; map.classList.add("scrubbing"); $("#shelf").classList.add("dragging"); hideMapLabel(); }
  thumbTo(mapX(event) - scrub.grab);
});
const endScrub = (event) => {
  if (!scrub) return;
  const { moved } = scrub;
  scrub = null;
  map.classList.remove("scrubbing");
  $("#shelf").classList.remove("dragging");
  if (moved || event.type === "pointercancel") return;
  const seg = segmentAt(event);
  if (seg) {                                                        // a colour: go to that category
    const span = state.shelf.spans[Number(seg.dataset.i)];
    setShelfOffset(-(span.start * (state.shelf.k || 1) - 24));
  } else {
    thumbTo(mapX(event) - mapThumb().size / 2);
  }
};
map.addEventListener("pointerup", endScrub);
map.addEventListener("pointercancel", endScrub);
map.addEventListener("pointerleave", () => { if (!scrub) hideMapLabel(); });

function showMapLabel(event) {
  const label = $("#shelf-map-label");
  const seg = !scrub?.moved && segmentAt(event);
  if (!seg) return hideMapLabel();
  const span = state.shelf.spans[Number(seg.dataset.i)];
  const box = map.getBoundingClientRect(), s = seg.getBoundingClientRect();
  label.textContent = `${span.category} · ${numberFormat.format(span.count)}`;
  label.style.setProperty("--c", colorFor(span.category));
  label.style.left = `${Math.max(0, Math.min(box.width, s.left - box.left + s.width / 2))}px`;
  label.classList.add("show");
}
function hideMapLabel() { $("#shelf-map-label").classList.remove("show"); }

// Drag to scroll. A short movement still counts as a click.
let drag = null;
$("#shelf").addEventListener("pointerdown", (event) => {
  if (event.target.closest(".file-card")) return;
  drag = { x: event.clientX, start: state.shelf.offset, moved: false };
});
window.addEventListener("pointermove", (event) => {
  if (!drag) return;
  if (!(event.buttons & 1)) return;        // only drag while the main button is held
  const dx = event.clientX - drag.x;
  if (Math.abs(dx) > 5 && !drag.moved) { drag.moved = true; $("#shelf").classList.add("dragging"); }
  if (drag.moved) setShelfOffset(drag.start + dx);
});
window.addEventListener("pointerup", (event) => {
  if (!drag) return;
  const wasClick = !drag.moved;
  drag = null;
  $("#shelf").classList.remove("dragging");
  const sheet = wasClick && event.target.closest?.(".sheet");
  if (sheet) pickFile(state.shelf.files[Number(sheet.dataset.i)]);
});

// The shelf's size follows the window (and the layout around it): re-fit on any change.
// drawShelf(true) because a new scale can bring different sheets into view.
new ResizeObserver(() => {
  if (!state.analysis || !$("#shelf").clientWidth) return;
  const ratio = shelfScale() / (state.shelf.k || 1);      // keep the same files in view at the new scale
  setShelfOffset(state.shelf.offset * ratio);
  drawShelf(true);
}).observe($("#shelf"));

// =============================================================================
// 6. LIBRARY: CARD, HEADER, FINDINGS, CHART, LIST, FILTERS
// =============================================================================

// --- Folio's journey to the file card ---------------------------------------------
// The card docks in the side column (so it never covers the shelf). Folio
// flies there from the header along an S-curve made of two cubic Bézier
// curves, leaning with his speed, and simply decelerates into place.
// Coordinates are relative to the side column, which contains the courier.

const COURIER_SIZE = 52;
const sideBox = () => $(".library-side").getBoundingClientRect();

/** A point on a cubic Bézier curve at t (0..1). */
function bezierPoint([p0, p1, p2, p3], t) {
  const u = 1 - t;
  const mix = (k) => u * u * u * p0[k] + 3 * u * u * t * p1[k] + 3 * u * t * t * p2[k] + t * t * t * p3[k];
  return { x: mix("x"), y: mix("y") };
}

/** Points along the S-curve from start S to end E: down-left out of the
 *  header, a long swing to the right, then a soft arrival from just above.
 *  The last control point sits right above E, so he arrives moving gently
 *  downward — no sideways hook, nothing to reverse at the end. */
function sCurve(S, E) {
  const turn = { x: S.x + 90, y: S.y + 200 };                    // bottom of the first swing
  const first = [S, { x: S.x - 110, y: S.y + 90 }, { x: S.x - 60, y: S.y + 210 }, turn];
  const second = [turn, { x: turn.x + (E.x - turn.x) * 0.55, y: turn.y + 40 },
                  { x: E.x, y: E.y - 120 }, E];   // straight above E: no sideways overshoot
  const points = [];
  for (let i = 0; i <= 24; i++) points.push(bezierPoint(first, i / 24));
  for (let i = 1; i <= 36; i++) points.push(bezierPoint(second, i / 36));
  return points;
}

/** Keyframes: position + a lean that follows horizontal speed. The lean is
 *  multiplied by a sine "envelope" so it grows from 0 at take-off and fades
 *  back to exactly 0 at landing — no last-moment wobble. */
function flightFrames(points) {
  const last = points.length - 1;
  return points.map((p, i) => {
    const dx = points[Math.min(i + 1, last)].x - points[Math.max(i - 1, 0)].x;
    const envelope = Math.sin((Math.PI * i) / last);
    const lean = Math.max(-12, Math.min(12, dx * 0.2)) * envelope;
    return { transform: `translate(${p.x}px, ${p.y}px) rotate(${lean.toFixed(2)}deg)` };
  });
}

/** Where Folio sits: centred on the card's top edge, peeking over it. */
function perchPoint() {
  const base = sideBox(), box = $("#file-card").getBoundingClientRect();
  return { x: box.left - base.left + box.width / 2 - COURIER_SIZE / 2, y: box.top - base.top - COURIER_SIZE * 0.55 };
}

function headPoint() {
  const base = sideBox(), head = $("#lib-folio").getBoundingClientRect();
  return { x: head.left - base.left, y: head.top - base.top };
}

// --- The side slot: category list <-> file card -----------------------------------
// CSS can't animate `height: auto`, so we lock the slot to its current height
// in pixels, then set the target height: the browser transitions between them.

const CARD_TOP = 30;                            // room above the card for Folio

// One-column layout (narrow window): the card opens UNDER the shelf, so the
// page may grow. Lock the shelf area's height first so the shelf doesn't jump,
// then bring the card into view. Unlocked again when the card closes.
const stacked = () => matchMedia("(max-width: 820px)").matches;
function lockShelfForCard() {
  if (!stacked()) return;
  const main = $(".library-main");
  main.style.flex = "none";
  main.style.height = `${main.offsetHeight}px`;
  requestAnimationFrame(() => $("#file-card").scrollIntoView({ block: "nearest", behavior: reducedMotion ? "auto" : "smooth" }));
}
function unlockShelf() { const main = $(".library-main"); main.style.flex = ""; main.style.height = ""; }

function slotOpen() {
  lockShelfForCard();
  const slot = $("#side-slot");
  slot.style.height = `${slot.offsetHeight}px`;          // lock the current height
  $("#category-index").classList.add("leaving");           // the list slides out to the right
  requestAnimationFrame(() => { slot.style.height = `${$("#file-card").offsetHeight + CARD_TOP}px`; });
}

function slotResize() {                                    // a different file: maybe a taller card
  $("#side-slot").style.height = `${$("#file-card").offsetHeight + CARD_TOP}px`;
}

function slotClose(instant = false) {
  const slot = $("#side-slot"), index = $("#category-index");
  index.classList.remove("leaving");                       // the list slides back in
  if (instant || !slot.style.height) { slot.style.height = ""; return; }
  slot.style.height = `${index.offsetHeight}px`;
  // Once there, hand control back to normal layout ("auto").
  slot.addEventListener("transitionend", function done(event) {
    if (event.propertyName !== "height") return;
    slot.removeEventListener("transitionend", done);
    if (!index.classList.contains("leaving")) slot.style.height = "";
  });
}

function fileCardHTML(file) {
  const where = file.is_loose ? "Loose in this folder" : `In ${relative(file.path).slice(0, -file.name.length - 1)}`;
  const tags = [...file.tags, ...(file.hidden_or_system ? ["system"] : []), ...(file.cloud_only ? ["cloud"] : [])];
  return `
    <button class="icon-button close" id="close-card" aria-label="Close"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
    <div class="card-body">
      <p class="said">Here's what I found</p>
      <h3>${esc(file.name)}</h3>
      <div class="where">${esc(where)}</div>
      <dl>
        <dt>Category</dt><dd>${pill(file.category)} ${esc(file.category)}</dd>
        <dt>Size</dt><dd>${formatSize(file.size)}</dd>
        <dt>Modified</dt><dd>${formatDate(file.modified)}</dd>
      </dl>
      ${tags.length ? `<div style="margin-top:12px">${tags.map((t) => `<span class="tag ${t}">${t}</span>`).join("")}</div>` : ""}
      <p class="why">${esc(file.category_reason)}.</p>
    </div>`;
}

/** Pick a file: Folio flies the S-curve and opens the card. If a card is
 *  already open, he does one small bounce while the page "turns": the new
 *  content slides up into place. */
function pickFile(file) {
  state.shelf.selected = file.path;
  $$(".sheet").forEach((s) => s.classList.toggle("selected", state.shelf.files[s.dataset.i] === file));

  const card = $("#file-card"), courier = $("#courier");
  // Picked while Folio was flying BACK: cancel the return (cancel() skips its
  // "landed" callback, unlike finish()) and glide him from mid-air to the card.
  const returning = card.classList.contains("closing");
  const midAir = returning ? getComputedStyle(courier).transform : null;
  courier.getAnimations().forEach((a) => (returning ? a.cancel() : a.finish()));
  card.classList.remove("closing");
  const wasOpen = !card.hidden;
  card.innerHTML = fileCardHTML(file);
  $("#close-card").addEventListener("click", () => closeCard());
  card.hidden = false;
  wasOpen && !returning ? slotResize() : slotOpen();
  const perch = perchPoint();
  courier.style.transform = `translate(${perch.x}px, ${perch.y}px)`;

  if (returning) {
    courier.animate([{ transform: midAir }, { transform: `translate(${perch.x}px, ${perch.y}px)` }],
                    { duration: reducedMotion ? 1 : 380, easing: "cubic-bezier(0.2, 0, 0, 1)" });
    $(".card-body").animate([{ transform: "translateY(14px)", opacity: 0 }, { transform: "none", opacity: 1 }],
                            { duration: reducedMotion ? 1 : 320, easing: "cubic-bezier(0.2, 0, 0, 1)" });
    return;
  }

  if (wasOpen) {
    const at = (dy) => ({ transform: `translate(${perch.x}px, ${perch.y + dy}px)` });
    courier.animate([at(0), at(-16), at(0)], { duration: reducedMotion ? 1 : 380, easing: "ease-in-out" });
    $(".card-body").animate([{ transform: "translateY(14px)", opacity: 0 }, { transform: "none", opacity: 1 }],
                            { duration: reducedMotion ? 1 : 320, easing: "cubic-bezier(0.2, 0, 0, 1)" });
    return;
  }

  // First pick: fly from the header along the S-curve, then the card unfolds.
  $("#lib-folio").style.visibility = "hidden";
  courier.hidden = false;
  card.style.visibility = "hidden";
  const flight = courier.animate(flightFrames(sCurve(headPoint(), perch)),
                                 { duration: reducedMotion ? 1 : 1000, easing: "cubic-bezier(0.4, 0, 0.2, 1)" });
  flight.onfinish = () => {
    card.style.visibility = "";
    card.classList.remove("opening"); void card.offsetWidth; card.classList.add("opening");
    setMood("happy", 1400);
  };
}

/** Close the card; Folio flies back along the same path, reversed. */
function closeCard(instant = false) {
  state.shelf.selected = null;
  $$(".sheet.selected").forEach((s) => s.classList.remove("selected"));
  const card = $("#file-card"), courier = $("#courier");
  if (card.hidden) return;
  courier.getAnimations().forEach((a) => a.finish());

  const land = () => {
    courier.hidden = true; card.hidden = true; card.classList.remove("closing");
    unlockShelf();
    $("#lib-folio").style.visibility = "";
  };
  if (instant || courier.hidden || !isVisible("results")) { slotClose(true); return land(); }

  const back = sCurve(headPoint(), perchPoint()).reverse();   // measured before the card folds
  card.classList.add("closing");
  setTimeout(() => { if (card.classList.contains("closing")) slotClose(); }, reducedMotion ? 0 : 140);  // a beat after the fold
  const flight = courier.animate(flightFrames(back),
                                 { duration: reducedMotion ? 1 : 900, easing: "cubic-bezier(0.4, 0, 0.2, 1)" });
  flight.onfinish = land;
}

/** Categories, biggest first (by number of files). */
function categoryOrder() {
  return Object.entries(state.analysis.stats.per_category)
    .sort((a, b) => b[1].count - a[1].count).map(([cat]) => cat);
}

function renderLibrary() {
  const { stats, root } = state.analysis;
  const name = folderName(root);
  $("#lib-title").textContent = `${plural(stats.total_files, "file")} in ${name}.`;
  $("#lib-title").title = root;
  $("#lib-line").textContent = stats.loose_files
    ? `${numberFormat.format(stats.loose_files)} of them are loose. I can tidy those.`
    : "Nothing loose here. Everything is already in a folder.";

  $("#stats").innerHTML = [
    [formatSize(stats.total_size), "total"],
    [numberFormat.format(stats.folder_count), stats.folder_count === 1 ? "folder" : "folders"],
    [numberFormat.format(stats.duplicate_groups), stats.duplicate_groups === 1 ? "duplicate group" : "duplicate groups"],
    [numberFormat.format(stats.old_files), stats.old_files === 1 ? "old file" : "old files"],
  ].map(([value, label]) => `<span><strong>${value}</strong> ${label}</span>`).join("");

  $("#filter-category").innerHTML = `<option value="">All categories</option>` +
    categoryOrder().map((c) => `<option>${esc(c)}</option>`).join("");
  $("#distribution").innerHTML = renderDistribution(stats.per_category);
  applySwatchGlass($("#distribution"));
  renderInsights();
  renderFiltered();
}

/** Everything that depends on the filters. */
function renderFiltered() {
  renderIndex();
  if (state.mode === "shelf") buildShelf();
  if (state.mode === "list") renderTable();
}

function renderIndex() {
  const current = $("#filter-category").value;
  const items = [["", "All", state.analysis.stats.total_files],
    ...categoryOrder().map((c) => [c, c, state.analysis.stats.per_category[c].count])];
  $("#category-index").innerHTML = items.map(([value, label, count]) => `
    <button class="${value === current ? "active" : ""}" data-category="${esc(value)}">
      ${esc(label)}<sup>${numberFormat.format(count)}</sup>${value ? pill(value) : ""}
    </button>`).join("");
}

$("#category-index").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  $("#filter-category").value = button.dataset.category;
  onFiltersChanged();
});

/** Small findings panel. Long lists are capped to keep it light. */
function renderInsights() {
  const a = state.analysis;
  const CAP = 40;
  const list = (paths) => paths.map((p) => `<span class="mono">${esc(relative(p))}</span>`).join("");
  const capped = (rows, total) => rows.slice(0, CAP).join("") +
    (total > CAP ? `<span class="explain">…and ${numberFormat.format(total - CAP)} more</span>` : "");
  const old = a.files.filter((f) => f.tags.includes("old"));
  const large = a.files.filter((f) => f.tags.includes("large"));

  const findings = [
    ["Duplicates", a.duplicate_groups.length, "Identical content (SHA-256).",
      capped(a.duplicate_groups.map((g) => `<div class="group"><span class="group-head">${g.paths.length} copies · ${formatSize(g.size)}</span>${list(g.paths)}</div>`), a.duplicate_groups.length)],
    ["Similar names", a.similar_groups.length, "Same name without copy or version markers.",
      capped(a.similar_groups.map((g) => `<div class="group"><span class="group-head">“${esc(g.key)}”</span>${list(g.paths)}</div>`), a.similar_groups.length)],
    ["Related", a.related_groups.length, "Different document types, same first word.",
      capped(a.related_groups.map((g) => `<div class="group"><span class="group-head">“${esc(g.word)}”</span>${list(g.paths)}</div>`), a.related_groups.length)],
    ["Old files", old.length, "Not modified in over a year.",
      `<div class="group">${capped(old.map((f) => `<span class="mono">${esc(relative(f.path))} · ${formatDate(f.modified)}</span>`), old.length)}</div>`],
    ["Large files", large.length, "500 MB or more.",
      `<div class="group">${capped(large.map((f) => `<span class="mono">${esc(relative(f.path))} · ${formatSize(f.size)}</span>`), large.length)}</div>`],
    ["Not scanned", a.skipped.length, "Skipped for safety or access reasons.",
      `<div class="group">${capped(a.skipped.map((s) => `<span class="mono">${esc(relative(s.path))} — ${esc(s.reason)}</span>`), a.skipped.length)}</div>`],
  ].filter(([, count]) => count > 0);

  $("#insights").innerHTML = findings.length
    ? findings.map(([title, count, explain, body]) => `
        <details class="finding">
          <summary>${title}<span class="count">${numberFormat.format(count)}</span></summary>
          <div class="finding-body"><span class="explain">${explain}</span>${body}</div>
        </details>`).join("")
    : `<p class="none">Nothing unusual.</p>`;
}

function resetFilters() {
  $("#filter-q").value = "";
  $("#filter-category").value = "";
  $("#filter-tag").value = "";
  $("#filter-loose").checked = false;
}

function filteredFiles() {
  const q = $("#filter-q").value.trim().toLowerCase();
  const category = $("#filter-category").value;
  const tag = $("#filter-tag").value;
  const looseOnly = $("#filter-loose").checked;
  return state.analysis.files.filter((f) => (!q || f.name.toLowerCase().includes(q))
    && (!category || f.category === category)
    && (!tag || f.tags.includes(tag))
    && (!looseOnly || f.is_loose));
}

function onFiltersChanged() {
  state.rowLimit = 200;
  state.shelf.offset = 0;
  closeCard(true);
  renderFiltered();
  if (!filteredFiles().length) setMood("lost", 2200);   // "where did everything go?"
}

function renderTable() {
  const { key, dir } = state.sort;
  const files = filteredFiles().sort((a, b) => {
    const x = a[key], y = b[key];
    return (typeof x === "string" ? collator.compare(x, y) : x - y) * dir;
  });
  const shown = files.slice(0, state.rowLimit);

  $("#file-rows").innerHTML = shown.map((f) => {
    const dir = f.is_loose ? "" : relative(f.path).slice(0, -f.name.length - 1);
    const tags = [...f.tags, ...(f.hidden_or_system ? ["system"] : []), ...(f.cloud_only ? ["cloud"] : [])];
    return `<tr>
      <td class="file-name">${esc(f.name)}${dir ? `<span class="file-dir">${esc(dir)}</span>` : ""}</td>
      <td><span class="cat" title="${esc(f.category_reason)}">${pill(f.category)}${esc(f.category)}</span></td>
      <td class="num">${formatSize(f.size)}</td>
      <td>${formatDate(f.modified)}</td>
      <td>${tags.map((t) => `<span class="tag ${t}">${t}</span>`).join("")}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="5" class="muted">No files match these filters.</td></tr>`;

  $("#file-count").textContent = `Showing ${numberFormat.format(shown.length)} of ${numberFormat.format(files.length)} files`;
  $("#show-more").hidden = files.length <= state.rowLimit;
  $$(".table th[data-sort]").forEach((th) => {
    th.classList.toggle("sorted", th.dataset.sort === key);
    th.classList.toggle("asc", th.dataset.sort === key && dir === 1);
  });
}

$("#mode").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  state.mode = button.dataset.mode;
  $$("#mode button").forEach((b) => b.classList.toggle("active", b === button));
  $$(".mode-panel").forEach((p) => (p.hidden = p.dataset.mode !== state.mode));
  // The chart's glass swatches were drawn while hidden: give them their maps now, before paint.
  if (state.mode === "chart") ($("#distribution")._glass || []).forEach((g) => g.refresh());
  closeCard(true);
  renderFiltered();
});

// Typing in search waits a moment before redrawing (debounce), so it stays smooth.
let filterTimer = null;
$("#filter-q").addEventListener("input", () => { clearTimeout(filterTimer); filterTimer = setTimeout(onFiltersChanged, 150); });
["#filter-category", "#filter-tag", "#filter-loose"].forEach((id) => $(id).addEventListener("input", onFiltersChanged));

// --- Dropdowns ------------------------------------------------------------------
// A native <select> can't be styled when open and doesn't say when its list
// closes, so its arrow couldn't animate reliably. Each .select gets a button and
// a list of our own instead. The real <select> stays (hidden) as the source of
// truth: choosing sets its value and fires "input"/"change", so every filter
// listener works unchanged, and code that sets .value updates the button too.
const selectValue = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
let openDropdown = null;

function enhanceSelect(wrap) {
  const select = wrap.querySelector("select");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "select-button input";
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  const menu = document.createElement("div");
  menu.className = "select-menu";
  menu.setAttribute("role", "listbox");
  wrap.append(button, menu);
  const dots = select.id === "filter-category";          // category colours next to the names
  let active = -1;

  const label = () => {
    const o = select.options[select.selectedIndex];
    button.innerHTML = `${dots && o?.value ? `<span class="dot" style="--c:${colorFor(o.value)}"></span>` : ""}<span class="select-label">${esc(o ? o.text : "")}</span>`;
  };
  // Keep the button in step when code sets .value or rebuilds the options.
  Object.defineProperty(select, "value", {
    get() { return selectValue.get.call(this); },
    set(v) { selectValue.set.call(this, v); label(); },
  });
  new MutationObserver(label).observe(select, { childList: true });
  label();

  const mark = (i) => {
    active = i;
    menu.querySelectorAll(".select-option").forEach((el, k) => el.classList.toggle("active", k === i));
    menu.children[i]?.scrollIntoView({ block: "nearest" });
  };
  const open = () => {
    if (openDropdown && openDropdown !== close) openDropdown();
    menu.innerHTML = [...select.options].map((o, i) => `
      <div class="select-option${i === select.selectedIndex ? " selected" : ""}" role="option" data-i="${i}" aria-selected="${i === select.selectedIndex}">
        ${dots && o.value ? `<span class="dot" style="--c:${colorFor(o.value)}"></span>` : ""}<span>${esc(o.text)}</span>
      </div>`).join("");
    // Open towards the side with room: right-aligned when the button sits near the window's right edge.
    const box = wrap.getBoundingClientRect();
    menu.classList.toggle("align-right", box.left + 220 > innerWidth - 8);
    wrap.classList.add("open");
    button.setAttribute("aria-expanded", "true");
    mark(select.selectedIndex);
    openDropdown = close;
  };
  const close = () => {
    wrap.classList.remove("open");
    button.setAttribute("aria-expanded", "false");
    if (openDropdown === close) openDropdown = null;
  };
  const choose = (i) => {
    close();
    button.focus();
    if (i === select.selectedIndex || i < 0) return;
    select.selectedIndex = i;
    label();
    select.dispatchEvent(new Event("input", { bubbles: true }));
    select.dispatchEvent(new Event("change", { bubbles: true }));
  };

  button.addEventListener("click", () => (wrap.classList.contains("open") ? close() : open()));
  menu.addEventListener("pointerdown", (event) => event.preventDefault());   // keep focus on the button
  menu.addEventListener("click", (event) => {
    const option = event.target.closest(".select-option");
    if (option) choose(Number(option.dataset.i));
  });
  menu.addEventListener("pointermove", (event) => {
    const option = event.target.closest(".select-option");
    if (option && Number(option.dataset.i) !== active) mark(Number(option.dataset.i));
  });
  button.addEventListener("keydown", (event) => {
    const isOpen = wrap.classList.contains("open"), n = select.options.length;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!isOpen) return open();
      mark((active + (event.key === "ArrowDown" ? 1 : n - 1)) % n);
    } else if ((event.key === "Enter" || event.key === " ") && isOpen) {
      event.preventDefault();
      choose(active);
    } else if (event.key === "Escape" && isOpen) {
      event.preventDefault();
      close();
    } else if (event.key === "Tab") {
      close();
    }
  });
}
$$(".select").forEach(enhanceSelect);
// Click anywhere else closes the open list.
document.addEventListener("pointerdown", (event) => {
  if (openDropdown && !event.target.closest(".select.open")) openDropdown();
});
window.addEventListener("blur", () => openDropdown?.());

$("#show-more").addEventListener("click", () => { state.rowLimit += 500; renderTable(); });

$$(".table th[data-sort]").forEach((th) => th.addEventListener("click", () => {
  const key = th.dataset.sort;
  state.sort = { key, dir: state.sort.key === key ? -state.sort.dir : 1 };
  renderTable();
}));

// =============================================================================
// 7. PLAN (preview)
// =============================================================================
// Kept fast on big folders: categories with many files start collapsed, long
// lists are capped, and the plan is only drawn when it's on screen.

const PLAN_OPEN_UNDER = 10;     // categories with fewer files start expanded
const PLAN_FILE_CAP = 200;      // files shown per category before "Show all"
const LIST_CAP = 80;            // "Now" list and "Staying" list

async function loadProposal() {
  state.proposal = await api("POST", "/api/proposal", {
    job_id: state.jobId,
    excluded_paths: [...state.excludedPaths],
    excluded_categories: [...state.excludedCategories],
  });
  if (isVisible("preview")) renderPreview(); else state.planDirty = true;
}

let proposalTimer = null;
const scheduleProposal = () => { clearTimeout(proposalTimer); proposalTimer = setTimeout(loadProposal, 180); };

function existingSubfolders() {
  const names = new Set();
  for (const f of state.analysis.files) {
    if (!f.is_loose) names.add(relative(f.path).split(/[\\/]/)[0]);
  }
  return [...names].sort((a, b) => a.localeCompare(b));
}

const moreRow = (hidden, attrs = "") => hidden > 0
  ? `<div class="more-row"><button class="link" ${attrs}>…and ${numberFormat.format(hidden)} more</button></div>` : "";

function renderPreview() {
  state.planDirty = false;
  const p = state.proposal;
  if (!p) return;
  const rootName = folderName(p.root);
  const totalSize = p.moves.reduce((sum, m) => sum + m.size, 0);
  const renamed = p.moves.filter((m) => m.conflict).length;
  const categories = [...new Set(p.moves.map((m) => m.category))].sort();

  $("#preview-summary").innerHTML = `
    <div class="summary-line">
      <span><strong>${numberFormat.format(p.moves.length)}</strong> files move</span>
      <span><strong>${categories.length}</strong> folders · ${p.folders_to_create.length} new</span>
      <span><strong>${formatSize(totalSize)}</strong> affected</span>
      <span><strong>${numberFormat.format(renamed)}</strong> renamed to avoid conflicts</span>
      <span><strong>${numberFormat.format(p.kept.length)}</strong> stay</span>
    </div>
    ${p.moves.length ? renderDistribution(p.summary) : ""}`;

  // --- Now ---
  const subfolders = existingSubfolders();
  const loose = state.analysis.files.filter((f) => f.is_loose).sort((a, b) => a.name.localeCompare(b.name));
  $("#tree-before").innerHTML = `
    <div class="tree-root">${ICON_FOLDER}${esc(rootName)}</div>
    ${subfolders.slice(0, LIST_CAP).map((name) => `<div class="folder-row unchanged" style="padding-left:24px">${ICON_FOLDER}${esc(name)}</div>`).join("")}
    ${subfolders.length > LIST_CAP ? `<div class="more-row muted">…and ${subfolders.length - LIST_CAP} more folders</div>` : ""}
    ${loose.slice(0, LIST_CAP).map((f) => `<div class="file-row">${ICON_FILE}<span class="fname">${esc(f.name)}</span></div>`).join("")}
    ${loose.length > LIST_CAP ? `<div class="more-row muted">…and ${numberFormat.format(loose.length - LIST_CAP)} more files</div>` : ""}`;

  // --- After ---
  const newFolders = new Set(p.folders_to_create.map(folderName));
  const byCategory = {};
  for (const m of p.moves) (byCategory[m.category] ??= []).push(m);
  const keptByCategory = {};
  for (const k of p.kept) {
    const match = k.reason.match(/^Category (.+) excluded by you$/);
    if (match) (keptByCategory[match[1]] ??= []).push(k);
  }

  // Files you unticked one by one stay IN their category, unticked and dimmed,
  // right where they were: one click ticks them back (a mis-click is never lost).
  const fileByPath = new Map(state.analysis.files.map((f) => [f.path, f]));
  const offByCategory = {};
  for (const k of p.kept) {
    const f = k.reason === "Excluded by you" && fileByPath.get(k.path);
    if (f) (offByCategory[f.category] ??= []).push({ source: k.path, new_name: k.name, off: true });
  }
  const planCategories = [...new Set([...categories, ...Object.keys(offByCategory)])].sort();

  const categoryBlocks = planCategories.map((cat) => {
    const moves = byCategory[cat] || [];
    const rows = [...moves, ...(offByCategory[cat] || [])].sort((a, b) => collator.compare(a.new_name, b.new_name));
    const size = moves.reduce((s, m) => s + m.size, 0);
    // Counted with the unticked files, so unticking one never collapses/expands the folder.
    const open = state.planOpen.has(cat) ? state.planOpen.get(cat) : rows.length < PLAN_OPEN_UNDER;
    const shown = !open ? [] : state.planShowAll.has(cat) ? rows : rows.slice(0, PLAN_FILE_CAP);
    const badge = !moves.length ? "" : newFolders.has(cat) ? `<span class="tag new">new</span>` : `<span class="tag">existing</span>`;
    return `
      <div class="tree-folder">
        <div class="folder-row">
          <input type="checkbox" checked data-category="${esc(cat)}" title="Include this category">
          <button class="folder-toggle" data-toggle="${esc(cat)}" aria-expanded="${open}">${pill(cat)}${esc(cat)}</button> ${badge}
          <span class="meta">${moves.length ? `${numberFormat.format(moves.length)} · ${formatSize(size)}` : "nothing moves"}</span>
        </div>
        ${shown.map((m) => m.off ? `
          <div class="file-row off">
            <label title="Tick to move it again"><input type="checkbox" data-path="${esc(m.source)}"><span class="fname">${esc(m.new_name)}</span></label>
            <span class="tag">stays</span>
          </div>` : `
          <div class="file-row">
            <label><input type="checkbox" checked data-path="${esc(m.source)}"><span class="fname">${esc(m.new_name)}</span></label>
            ${m.conflict ? `<span class="tag renamed">renamed</span>` : ""}
          </div>
          ${m.conflict ? `<div class="file-note">${esc(m.conflict)}</div>` : ""}`).join("")}
        ${open ? moreRow(rows.length - shown.length, `data-show-all="${esc(cat)}"`) : ""}
      </div>`;
  }).join("");

  const excludedBlocks = Object.entries(keptByCategory).map(([cat, items]) => `
    <div class="tree-folder">
      <div class="folder-row excluded">
        <input type="checkbox" data-category="${esc(cat)}" title="Include this category">
        ${pill(cat)}${esc(cat)} <span class="tag">excluded</span>
        <span class="meta">${numberFormat.format(items.length)} stay</span>
      </div>
    </div>`).join("");

  const otherSubfolders = subfolders.filter((name) => !byCategory[name] && !keptByCategory[name]);
  // Files that stay for their own reasons (unticked ones are shown in their category above).
  const ownKept = p.kept.filter((k) => !/^Category /.test(k.reason) && !(k.reason === "Excluded by you" && fileByPath.has(k.path)));
  $("#tree-after").innerHTML = `
    <div class="tree-root">${ICON_FOLDER}${esc(rootName)}</div>
    ${categoryBlocks}${excludedBlocks}
    ${otherSubfolders.slice(0, LIST_CAP).map((name) => `<div class="folder-row unchanged tree-folder">${ICON_FOLDER}${esc(name)} <span class="meta">unchanged</span></div>`).join("")}
    ${otherSubfolders.length > LIST_CAP ? `<div class="more-row muted">…and ${otherSubfolders.length - LIST_CAP} more unchanged folders</div>` : ""}
    ${ownKept.slice(0, LIST_CAP).map((k) => `<div class="file-row" style="padding-left:0">${ICON_FILE}<span class="fname">${esc(k.name)}</span></div>`).join("")}`;

  // --- Staying where they are ---
  $("#kept-section").hidden = p.kept.length === 0;
  $("#kept-list").innerHTML = p.kept.slice(0, LIST_CAP).map((k) => `
    <div class="kept-row">
      <span>${k.reason === "Excluded by you" ? `<input type="checkbox" data-path="${esc(k.path)}" title="Include this file again">` : ""}</span>
      <span class="file-name">${esc(k.name)}</span>
      <span class="reason">${esc(k.reason)}</span>
    </div>`).join("") +
    (p.kept.length > LIST_CAP ? `<div class="more-row muted">…and ${numberFormat.format(p.kept.length - LIST_CAP)} more</div>` : "");

  $("#commit-text").innerHTML = p.moves.length
    ? `<strong>${numberFormat.format(p.moves.length)}</strong> files → <strong>${categories.length}</strong> folders`
    : "Nothing selected to organize.";
}

// One listener for every checkbox in the plan ("event delegation").
const planView = $('section.view[data-view="preview"]');
planView.addEventListener("change", (event) => {
  const box = event.target;
  if (box.dataset.path) {
    box.checked ? state.excludedPaths.delete(box.dataset.path) : state.excludedPaths.add(box.dataset.path);
  } else if (box.dataset.category) {
    box.checked ? state.excludedCategories.delete(box.dataset.category) : state.excludedCategories.add(box.dataset.category);
  } else {
    return;
  }
  scheduleProposal();                      // several quick clicks = one request
});

// Expand/collapse a category, or show all of its files.
planView.addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-toggle]");
  const showAll = event.target.closest("[data-show-all]");
  if (toggle) {
    state.planOpen.set(toggle.dataset.toggle, toggle.getAttribute("aria-expanded") !== "true");
    renderPreview();
  } else if (showAll) {
    state.planShowAll.add(showAll.dataset.showAll);
    renderPreview();
  }
});

// =============================================================================
// 9. ORGANIZE, HISTORY & UNDO
// =============================================================================

let modalBusy = false;

/** One dialog for everything: confirm, progress and result. */
function openModal({ title, text = "", body = "", progress = false, actions = [] }) {
  $("#modal-title").textContent = title;
  $("#modal-text").textContent = text;
  $("#modal-body").innerHTML = body;
  $("#modal-progress").hidden = !progress;
  $("#modal-bar").style.width = "0%";
  modalBusy = progress;                    // can't be dismissed while files are moving
  $("#modal-actions").innerHTML = "";
  for (const { label, primary, danger, solid, onClick } of actions) {
    const button = document.createElement("button");
    button.className = `button${primary ? " primary" : ""}${danger ? " danger" : ""}${solid ? " danger solid" : ""}`;
    button.textContent = label;
    button.addEventListener("click", onClick || closeModal);
    $("#modal-actions").append(button);
  }
  $("#modal").hidden = false;
  $("#modal-actions .primary, #modal-actions .solid")?.focus();
}

function closeModal() {
  if (modalBusy) return;
  $("#modal").hidden = true;
}

function setProgress(done, total, verb) {
  $("#modal-bar").style.width = `${total ? (done / total) * 100 : 0}%`;
  $("#modal-text").textContent = `${verb} ${numberFormat.format(done)} of ${numberFormat.format(total)}`;
}

$("#modal").addEventListener("click", (event) => { if (event.target.id === "modal") closeModal(); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !$("#modal").hidden) closeModal(); });

const rows = (items) => items.map(({ what, why }) =>
  `<div class="row"><span class="what">${esc(what)}</span><span class="why">${esc(why)}</span></div>`).join("");

function showProblem(message) {
  modalBusy = false;
  setMood("worried", 4000);
  openModal({ title: "I couldn't do that.", text: message, actions: [{ label: "OK", primary: true }] });
}

// --- Organize ---

$("#organize").addEventListener("click", () => {
  const p = state.proposal;
  if (!p || !p.moves.length) return;
  const folders = new Set(p.moves.map((m) => m.category)).size;
  openModal({
    title: `Move ${plural(p.moves.length, "file")} into ${plural(folders, "folder")}?`,
    text: "I'll write every move down first. Nothing is deleted, and you can undo it from History.",
    actions: [{ label: "Not yet", danger: true }, { label: `Move ${plural(p.moves.length, "file")}`, primary: true, onClick: runOrganize }],
  });
});

async function runOrganize() {
  const total = state.proposal.moves.length;
  setMood("scanning");
  openModal({ title: "Moving files…", progress: true });
  setProgress(0, total, "Moved");

  let jobId;
  try {
    ({ job_id: jobId } = await api("POST", "/api/execute", {
      job_id: state.jobId,
      excluded_paths: [...state.excludedPaths],
      excluded_categories: [...state.excludedCategories],
    }));
  } catch (error) { return showProblem(error.message); }

  let job;
  try { job = await pollJob(jobId, (j) => setProgress(j.progress, total, "Moved")); }
  catch (error) { return showProblem("I lost contact with my engine. Nothing is lost: check History when I'm back."); }
  modalBusy = false;
  if (job.status === "error") return showProblem(job.error);

  const { operation, failures } = job.result;
  markLibraryStale();
  const next = [
    { label: "Undo", danger: true, onClick: () => confirmUndo(operation) },
    { label: "See history", primary: true, onClick: () => { closeModal(); showView("history"); } },
  ];
  if (!failures.length) {
    setMood("happy", 3000);
    openModal({ title: `Done. ${plural(operation.moved, "file")} moved.`,
                text: `${folderName(operation.root)} is tidy. Changed your mind? I can put everything back.`, actions: next });
  } else {
    setMood("worried", 4000);
    openModal({ title: `Moved ${numberFormat.format(operation.moved)} of ${numberFormat.format(operation.total)}.`,
                text: "These couldn't be moved, so they stayed exactly where they were:",
                body: rows(failures.map((f) => ({ what: f.name, why: f.reason }))),
                actions: operation.moved ? next : [{ label: "OK", primary: true }] });
  }
}

/** After organizing, the scan describes the OLD folder: require a fresh scan. */
function markLibraryStale() {
  state.proposal = null;
  $$('.step[data-view="results"], .step[data-view="preview"]').forEach((b) => (b.disabled = true));
  setHome({ ...HOME_IDLE, line: "Hand me another folder, or the same one to see the result." });
}

// --- History ---

const STATUS = {
  completed: ["Organized", "ok"],
  completed_with_errors: ["Organized · some skipped", "warn"],
  failed: ["Nothing moved", "bad"],
  interrupted: ["Interrupted", "warn"],
  partially_undone: ["Partly undone", "warn"],
  undone: ["Undone", ""],
  running: ["Running…", ""],
};

async function renderHistory() {
  let operations = [];
  try { ({ operations } = await api("GET", "/api/history")); } catch (error) { /* shown as empty */ }
  const any = operations.length > 0;
  $("#history-title").textContent = any ? "Everything I've done." : "Nothing to undo yet.";
  $("#history-line").textContent = any
    ? "Every move is written down, so I can put things back."
    : "I write down every move before I make it, so I can always put things back.";

  $("#history-list").innerHTML = operations.map((op) => {
    const [label, tone] = STATUS[op.status] || [op.status, ""];
    const when = new Date(op.created).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    const canUndo = ["completed", "completed_with_errors", "interrupted", "partially_undone"].includes(op.status);
    const undoButton = canUndo
      ? `<button class="button small danger" data-undo="${esc(op.id)}">${op.status === "partially_undone" ? "Retry undo" : "Undo"}</button>` : "";
    const forgetButton = op.status === "running" ? "" :
      `<button class="icon-button danger forget" data-forget="${esc(op.id)}" title="Forget this operation" aria-label="Forget this operation">
        <svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 12.5h9L17.5 7M10 11v5M14 11v5"/></svg></button>`;
    const action = undoButton + forgetButton;
    return `<div class="history-row">
      <span class="when">${esc(when)}</span>
      <span class="where" title="${esc(op.root)}">${esc(op.root)}</span>
      <span class="count">${plural(op.moved, "file")} moved</span>
      <span><span class="tag ${tone}">${esc(label)}</span></span>
      <span class="act">${action}</span>
    </div>`;
  }).join("");
  state.operations = Object.fromEntries(operations.map((op) => [op.id, op]));
  $("#clear-history").disabled = !operations.some((op) => op.status !== "running");
}

// --- Forgetting history ---
// Only Folio's own records are removed. Files are never touched; what changes
// is that a forgotten operation can't be undone anymore, so we say so first.

function confirmForget(op) {
  const undone = op.status === "undone" || op.status === "failed";
  openModal({
    title: "Forget this operation?",
    text: undone
      ? "Its files are already where they started. This only removes my notes."
      : "You won't be able to undo it anymore. Your files stay exactly where they are.",
    actions: [{ label: "Keep it" }, { label: "Forget it", solid: true, onClick: () => forget(`/api/history/${encodeURIComponent(op.id)}`) }],
  });
}

$("#clear-history").addEventListener("click", () => {
  const ops = Object.values(state.operations || {}).filter((op) => op.status !== "running");
  if (!ops.length) return;
  const undoable = ops.filter((op) => !["undone", "failed"].includes(op.status)).length;
  openModal({
    title: "Clear the whole history?",
    text: `I'll forget ${plural(ops.length, "operation")}.` +
      (undoable ? ` ${undoable === 1 ? "One of them" : `${undoable} of them`} can't be undone after this.` : "") +
      " Your files stay exactly where they are.",
    actions: [{ label: "Keep it" }, { label: "Clear history", solid: true, onClick: () => forget("/api/history") }],
  });
});

async function forget(url) {
  try { await api("DELETE", url); } catch (error) { return showProblem(error.message); }
  closeModal();
  renderHistory();
}

$("#open-records").addEventListener("click", () => api("POST", "/api/open-records").catch((e) => showProblem(e.message)));

$("#history-list").addEventListener("click", (event) => {
  const undo = event.target.closest("[data-undo]");
  const forgetOne = event.target.closest("[data-forget]");
  if (undo) confirmUndo(state.operations[undo.dataset.undo]);
  if (forgetOne) confirmForget(state.operations[forgetOne.dataset.forget]);
});

// --- Undo ---

function confirmUndo(op) {
  openModal({
    title: `Put ${plural(op.moved, "file")} back?`,
    text: `Everything goes back to where it was in ${folderName(op.root)}. If a spot is taken now, I keep both files.`,
    actions: [{ label: "Cancel", danger: true }, { label: "Put them back", primary: true, onClick: () => runUndo(op) }],
  });
}

async function runUndo(op) {
  const total = Math.max(op.moved - (op.restored || 0), 0);
  setMood("scanning");
  openModal({ title: "Putting things back…", progress: true });
  setProgress(0, total, "Restored");

  let jobId;
  try { ({ job_id: jobId } = await api("POST", `/api/undo/${encodeURIComponent(op.id)}`)); }
  catch (error) { return showProblem(error.message); }

  let job;
  try { job = await pollJob(jobId, (j) => setProgress(j.progress, total, "Restored")); }
  catch (error) { return showProblem("I lost contact with my engine. Nothing is lost: check History when I'm back."); }
  modalBusy = false;
  if (job.status === "error") return showProblem(job.error);

  const { renamed, problems } = job.result;
  const details = [
    ...renamed.map((r) => ({ what: `${r.name} → ${r.restored_as}`, why: "its spot was taken, so I kept both" })),
    ...problems.map((p) => ({ what: p.name, why: p.reason })),
  ];
  if (!problems.length) {
    setMood("happy", 3000);
    openModal({ title: "Everything is back where it was.",
                text: renamed.length ? "Almost exactly: a few files had to share their old spot." : `${folderName(op.root)} looks just like before.`,
                body: rows(details), actions: [{ label: "Done", primary: true }] });
  } else {
    setMood("worried", 4000);
    openModal({ title: "Mostly back.",
                text: "I couldn't find a few files where I left them. You can retry from History.",
                body: rows(details), actions: [{ label: "OK", primary: true }] });
  }
  if (isVisible("history")) renderHistory();
}

// =============================================================================
// 8. START-UP
// =============================================================================

// Liquid glass only on small elements (its cost grows with element size).
const GLASS = {
  strong: { scale: -90, chroma: 5, blur: 4 },
  subtle: { scale: -48, chroma: 3, blur: 10, border: 0.1 },
  folder: { scale: -70, chroma: 4, blur: 14, border: 0.08 },
};
glassInstances = $$("[data-glass]").map((el) => ({ el, glass: liquidGlass(el, GLASS[el.dataset.glass] || GLASS.subtle) }));

showView("home");
