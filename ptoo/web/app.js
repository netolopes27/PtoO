// =============================================================================
// app.js — front do app local: abrir imagem, ver a retificação, calibrar os
// parâmetros com prévia ao vivo, métricas, editar nós (editor.js, F3) e salvar o SVG.
// -----------------------------------------------------------------------------
// Toda a lógica de pipeline mora no Python (session.py); aqui só desenhamos o que
// a API devolve. O painel é montado de /api/ui (presets.py) — nenhum parâmetro é
// escrito à mão neste arquivo. Texto visível: inglês (D3).
// =============================================================================

import { createEditor } from "./editor.js";

const $ = (id) => document.getElementById(id);
const SVGNS = "http://www.w3.org/2000/svg";

const app = {
  ui: null,            // /api/ui
  widgets: new Map(),  // key → {field, get(), set(v), box}
  presetBase: {},      // defaults + valores da predefinição escolhida
  state: null,         // último estado da sessão (/api/run)
  photoKey: null,      // muda quando a foto retificada muda (imagem nova, nível)
  imageToken: 0,       // conta imagens abertas (invalida a foto em cache)
  runCount: 0,
  view: { s: 1, tx: 0, ty: 0, fitted: false },
  savedSig: null,      // curva do último Save (aviso de alterações não salvas)
  editor: null,
};

const curveSig = (st) => (st ? JSON.stringify(st.cubics) : "");

function isDirty() {
  return !!(app.state && app.state.edited && curveSig(app.state) !== app.savedSig);
}

function confirmFreeEditLoss(what) {
  const n = app.state ? app.state.free_edits : 0;
  if (!n) return true;
  return window.confirm(`${what} re-runs the detection: ${n} free edit${n === 1 ? "" : "s"} ` +
    "(nodes added or removed without pinning, mirroring) will be recomputed. " +
    "Pinned nodes and fixed segments are kept. Continue?");
}

// ------------------------------------------------------------------ API
async function api(path, body, opts = {}) {
  const init = { method: body === undefined ? "GET" : "POST", headers: {} };
  if (body instanceof Blob || body instanceof ArrayBuffer) {
    init.headers["Content-Type"] = "application/octet-stream";
    init.body = body;
  } else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  if (opts.signal) init.signal = opts.signal;
  const res = await fetch(path, init);
  const doc = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(doc.error ? doc.error.message : `HTTP ${res.status}`);
    err.code = doc.error ? doc.error.code : "http";
    throw err;
  }
  return doc;
}

// ------------------------------------------------------------------ avisos
function notify(message, kind = "warn", ms = 6000) {
  const box = document.createElement("div");
  box.className = `notice ${kind}`;
  box.textContent = message;
  $("notices").appendChild(box);
  if (ms) setTimeout(() => box.remove(), ms);
  return box;
}

function showRunNotices(list) {
  // avisos do último run: recolhidos num botão na barra de métricas (não cobrem o desenho)
  const n = (list || []).length;
  const btn = $("warn-toggle");
  btn.hidden = n === 0;
  btn.textContent = `⚠ ${n} warning${n === 1 ? "" : "s"}`;
  const box = $("warnings");
  box.replaceChildren(...(list || []).map((w) => {
    const p = document.createElement("p");
    p.textContent = w.message;
    const c = document.createElement("code");
    c.textContent = w.code;
    p.appendChild(c);
    return p;
  }));
  if (n === 0) box.hidden = true;
  btn.setAttribute("aria-expanded", String(!box.hidden));
}

// ------------------------------------------------------------------ painel
function fieldWidget(field) {
  const box = document.createElement("div");
  box.className = "field";
  const label = document.createElement("label");
  label.textContent = field.label;
  if (field.unit) {
    const u = document.createElement("span");
    u.className = "unit";
    u.textContent = field.unit;
    label.appendChild(u);
  }
  box.title = field.help || "";
  box.appendChild(label);
  let get, set;
  if (field.kind === "choice") {
    const sel = document.createElement("select");
    for (const [value, text] of field.choices) {
      const o = document.createElement("option");
      o.value = JSON.stringify(value);
      o.textContent = text;
      sel.appendChild(o);
    }
    sel.addEventListener("change", () => paramsChanged(0));
    box.appendChild(sel);
    get = () => JSON.parse(sel.value);
    set = (v) => { sel.value = JSON.stringify(v ?? null); };
  } else if (field.kind === "bool") {
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.addEventListener("change", () => paramsChanged(0));
    label.prepend(cb);
    label.classList.add("check");
    label.style.justifyContent = "flex-start";
    get = () => cb.checked;
    set = (v) => { cb.checked = !!v; };
  } else if (field.kind === "number") {
    const row = document.createElement("div");
    row.className = "row";
    const range = document.createElement("input");
    range.type = "range";
    const num = document.createElement("input");
    num.type = "number";
    for (const el of [range, num]) {
      el.min = field.min; el.max = field.max; el.step = field.step;
    }
    num.min = 0;                                   // o campo aceita além da faixa do slider
    num.removeAttribute("max");
    range.addEventListener("input", () => { num.value = range.value; paramsChanged(150); });
    num.addEventListener("input", () => {           // digitando: espera a pausa
      if (num.value !== "" && num.checkValidity()) { range.value = num.value; paramsChanged(400); }
    });
    num.addEventListener("change", () => { range.value = num.value; paramsChanged(0); });
    row.append(range, num);
    box.appendChild(row);
    get = () => Number(num.value);
    set = (v) => { num.value = v; range.value = v; };
  } else {
    const txt = document.createElement("input");
    txt.type = "text";
    txt.addEventListener("change", () => paramsChanged(0));
    box.appendChild(txt);
    get = () => txt.value.trim();
    set = (v) => { txt.value = v; };
  }
  return { field, get, set, box };
}

function buildPanel(ui) {
  const presetSel = $("preset");
  for (const p of ui.presets) {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.label;
    presetSel.appendChild(o);
  }
  presetSel.addEventListener("change", () => applyPreset(presetSel.value, true));
  const form = $("params");
  for (const g of ui.groups) {
    let container;
    if (g.advanced) {
      container = document.createElement("details");
      const sum = document.createElement("summary");
      sum.textContent = g.label;
      container.appendChild(sum);
    } else {
      container = document.createElement("fieldset");
      const leg = document.createElement("legend");
      leg.textContent = g.label;
      container.appendChild(leg);
    }
    for (const f of g.fields) {
      const w = fieldWidget(f);
      app.widgets.set(f.key, w);
      container.appendChild(w.box);
    }
    form.appendChild(container);
  }
  form.addEventListener("submit", (e) => e.preventDefault());
}

function readParams() {
  const out = {};
  for (const [key, w] of app.widgets) out[key] = w.get();
  // os cliques da IA não são campo do painel: vêm da ferramenta sobre a foto (F6.3)
  out.ai_points = (app.state && app.state.params.ai_points) || [];
  return out;
}

function writeParams(params) {
  for (const [key, w] of app.widgets) w.set(params[key]);
}

function refreshPanel() {
  const p = readParams();
  const ai = p.method === "ai";
  $("ai-group").hidden = !ai;
  if (app.editor && app.lastMethod !== p.method) {
    // entrar no método IA já liga a ferramenta de cliques; sair dele volta ao Select
    if (ai) app.editor.cmd.tool("ai");
    else if (app.editor.tool === "ai") app.editor.cmd.tool("select");
  }
  app.lastMethod = p.method;
  for (const [key, w] of app.widgets) {
    w.box.hidden = !!(w.field.method && !w.field.method.includes(p.method));
    w.box.classList.toggle("changed",
      JSON.stringify(p[key]) !== JSON.stringify(app.presetBase[key]));
  }
}

function applyPreset(id, run) {
  const preset = app.ui.presets.find((p) => p.id === id) || app.ui.presets[0];
  app.presetBase = { ...app.ui.defaults, ...preset.params };
  writeParams(app.presetBase);
  $("preset").value = preset.id;
  $("preset-help").textContent = preset.help;
  refreshPanel();
  if (run) paramsChanged(0);
}

function closestPreset(params) {
  // a predefinição com menos campos diferentes dos parâmetros da sessão
  let best = app.ui.presets[0].id, bestDiff = Infinity;
  for (const p of app.ui.presets) {
    const base = { ...app.ui.defaults, ...p.params };
    const diff = Object.keys(base).filter(
      (k) => JSON.stringify(base[k]) !== JSON.stringify(params[k])).length;
    if (diff < bestDiff) { best = p.id; bestDiff = diff; }
  }
  return best;
}

// ------------------------------------------------------------------ rodar (prévia ao vivo)
const runner = { timer: null, inflight: false, again: false };

function paramsChanged(delay) {
  refreshPanel();
  if (!app.state && !app.opened) return;
  clearTimeout(runner.timer);
  runner.timer = setTimeout(() => runNow({ confirm: true }), delay);
}

async function runNow(opts = {}) {
  if (opts.confirm && !confirmFreeEditLoss("Changing a parameter")) {
    writeParams({ ...app.ui.defaults, ...app.state.params });   // volta o painel
    refreshPanel();
    return;
  }
  if (runner.inflight) { runner.again = true; return; }
  runner.inflight = true;
  $("busy").hidden = false;
  try {
    const st = await api("/api/run", { params: readParams() });
    app.runCount += 1;
    render(st);
  } catch (e) {
    showRunNotices([]);
    if (e.code === "ai_model_unavailable" && $("preset").value === app.ui.start_preset) {
      // F9.5: sem o modelo (sem rede na 1ª vez), o ponto de partida cai na foto
      applyPreset(app.ui.fallback_preset, false);
      notify(`AI model unavailable (${e.message}). Showing the photo segmentation ` +
             `instead; pick "${app.ui.presets.find((p) => p.id === app.ui.start_preset).label}" ` +
             `again when the model can be ` +
             `downloaded.`, "warn", 15000);
      runner.again = true;
    } else {
      notify(e.message, "error", 9000);
    }
  } finally {
    runner.inflight = false;
    $("busy").hidden = true;
    if (runner.again) { runner.again = false; runNow(); }
  }
}

// ------------------------------------------------------------------ desenhar
function toPx(pt, mmpp) { return [pt[0] / mmpp, -pt[1] / mmpp]; }
function fmt(v) { return v.toFixed(2); }

function pathFromCubics(cubics, mmpp) {
  if (!cubics.length) return "";
  const P = (pt) => toPx(pt, mmpp).map(fmt).join(",");
  let d = `M${P(cubics[0][0])}`;
  for (const [, c1, c2, p3] of cubics) d += `C${P(c1)} ${P(c2)} ${P(p3)}`;
  return d + "Z";
}

function render(st) {
  app.state = st;
  const [w, h] = st.rectified_size_px;
  const svg = $("curve");
  svg.setAttribute("width", w);
  svg.setAttribute("height", h);
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.replaceChildren();
  const sil = document.createElementNS(SVGNS, "polygon");
  sil.setAttribute("class", "sil");
  sil.setAttribute("points", st.silhouette.map((p) => toPx(p, st.mm_per_px).map(fmt).join(","))
    .join(" "));
  sil.style.display = $("show-sil").checked ? "" : "none";
  const d = pathFromCubics(st.cubics, st.mm_per_px);
  const halo = document.createElementNS(SVGNS, "path");
  halo.setAttribute("class", "halo");
  halo.setAttribute("d", d);
  const pocket = document.createElementNS(SVGNS, "path");
  pocket.setAttribute("class", "pocket");
  pocket.setAttribute("d", d);
  svg.append(halo, sil, pocket);
  app.editor.draw();
  renderEditBar(st);

  const key = `${app.imageToken}|${st.level_deg}|${JSON.stringify(st.edits.rot_deg)}`;
  if (key !== app.photoKey || $("show-mask").checked) {
    app.photoKey = key;
    updatePhoto();
  }
  $("empty").hidden = true;
  $("save").disabled = !st.cubics.length;
  $("download").hidden = !st.cubics.length;
  $("download").setAttribute("download", `${st.name || "outline"}.svg`);
  renderMetrics(st);
  showRunNotices(st.notices);
}

function updatePhoto() {
  const img = $("photo");
  const which = $("show-mask").checked ? "overlay" : "rectified";
  img.src = `/api/${which}.png?v=${app.imageToken}-${app.runCount}`;
}

function renderMetrics(st) {
  const m = st.metrics;
  const parts = [];
  const add = (label, value, cls) =>
    parts.push(`<span>${label} <b${cls ? ` class="${cls}"` : ""}>${value}</b></span>`);
  add(m.mode === "pocket" ? "Pocket" : "Faithful", `${m.beziers} Béziers`);
  add("Part", `${fmt(m.obj_mm[0])} × ${fmt(m.obj_mm[1])} mm`);
  if (m.pocket_mm) {
    add("Pocket", `${fmt(m.pocket_mm[0])} × ${fmt(m.pocket_mm[1])} mm`);
    const c = m.clearance_mm.map((v) => (v >= 0 ? "+" : "") + fmt(v)).join(" / ");
    add("Clearance", `${c} mm`);
  }
  const lim = app.ui.contain_limit;
  add(m.mode === "pocket" ? "Contains" : "Fit", m.contain.toFixed(4),
      m.contain >= lim ? "ok" : "bad");
  if ("max_cut_mm" in m) {                     // F8.1: o quanto o pocket corta a peça
    add("Max cut", `${m.max_cut_mm.toFixed(2)} mm`,
        m.max_cut_mm <= app.ui.max_cut_limit ? "ok" : "bad");
  }
  if ("shape" in m) {
    add("Shape", m.shape ? `${m.shape.shape} r=${fmt(m.shape.r)} +${fmt(m.shape.infl)}`
                         : "fallback", m.shape ? "" : "bad");
  }
  if ("firm_frac" in m) {
    add("Firm edge", `${Math.round(m.firm_frac * 100)}%`);
    if (m.flags && m.flags.length) add("Uncertain", `${m.flags.length}`, "bad");
  }
  if (st.level_deg !== null && st.level_deg !== undefined) add("Leveled", `${st.level_deg.toFixed(2)}°`);
  $("metrics").innerHTML = parts.join("");
}

// ------------------------------------------------------------------ zoom / pan
function applyView() {
  const { s, tx, ty } = app.view;
  $("stage").style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
  if (app.state) app.editor.draw();          // nós e alças têm tamanho fixo na tela
}

function fitView() {
  const img = $("photo");
  const view = $("view");
  if (!img.naturalWidth) return;
  const pad = 16;
  const s = Math.min((view.clientWidth - 2 * pad) / img.naturalWidth,
                     (view.clientHeight - 2 * pad) / img.naturalHeight);
  app.view = { s, fitted: true,
    tx: (view.clientWidth - img.naturalWidth * s) / 2,
    ty: (view.clientHeight - img.naturalHeight * s) / 2 };
  applyView();
}

function setupView() {
  const view = $("view");
  view.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = view.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const k = Math.exp(-e.deltaY * 0.0015);
    const s = Math.min(40, Math.max(0.02, app.view.s * k));
    const f = s / app.view.s;
    app.view = { s, tx: mx - (mx - app.view.tx) * f, ty: my - (my - app.view.ty) * f,
                 fitted: false };
    applyView();
  }, { passive: false });
  let drag = null;
  view.addEventListener("pointerdown", (e) => {
    if (e.target.closest && e.target.closest(".editbar")) return;
    view.focus({ preventScroll: true });
    if (app.state && app.editor.pointerDown(e)) {
      view.setPointerCapture(e.pointerId);
      e.preventDefault();
      return;
    }
    if (e.button !== 0 && e.button !== 1) return;
    e.preventDefault();
    drag = { x: e.clientX, y: e.clientY, tx: app.view.tx, ty: app.view.ty };
    view.setPointerCapture(e.pointerId);
    view.classList.add("panning");
  });
  view.addEventListener("pointermove", (e) => {
    if (app.editor.pointerMove(e)) return;
    if (!drag) return;
    app.view.tx = drag.tx + e.clientX - drag.x;
    app.view.ty = drag.ty + e.clientY - drag.y;
    app.view.fitted = false;
    applyView();
  });
  const end = () => { drag = null; view.classList.remove("panning"); };
  view.addEventListener("pointerup", (e) => { if (!app.editor.pointerUp(e)) end(); });
  view.addEventListener("pointercancel", (e) => { app.editor.pointerUp(e); end(); });
  view.addEventListener("dblclick", (e) => {
    if (e.target.closest && e.target.closest(".editbar")) return;
    if (!app.editor.dblClick(e)) fitView();
  });
  $("fit").addEventListener("click", fitView);
  $("photo").addEventListener("load", () => { if (app.view.fitted || !app.photoFitted) {
    app.photoFitted = true; fitView(); } });
  window.addEventListener("resize", () => { if (app.view.fitted) fitView(); });

  // arrastar e soltar uma imagem
  view.addEventListener("dragover", (e) => { e.preventDefault(); view.classList.add("dragover"); });
  view.addEventListener("dragleave", () => view.classList.remove("dragover"));
  view.addEventListener("drop", (e) => {
    e.preventDefault();
    view.classList.remove("dragover");
    const f = e.dataTransfer.files[0];
    if (f) openFile(f);
  });
}

// ------------------------------------------------------------------ abrir / salvar
async function openFile(file) {
  if (isDirty() && !window.confirm("The edited outline was not saved. Open another image anyway?")) {
    return;
  }
  $("busy").hidden = false;
  try {
    const info = await api(`/api/upload?name=${encodeURIComponent(file.name)}`, file);
    opened(info);
    await runNow();
  } catch (e) {
    notify(e.message, "error", 9000);
  } finally {
    $("busy").hidden = true;
  }
}

function opened(info) {
  app.opened = true;
  app.state = null;
  app.imageToken += 1;
  app.photoFitted = false;
  app.savedSig = null;
  app.editor.clearSelection();
  $("image-name").textContent = info.image || info.name;
  document.title = `${info.name} — PtoO`;
}

async function save() {
  if (!app.state || !app.state.cubics.length) return;
  const st = await api("/api/state");
  if (!st.default_svg_path) {                // imagem enviada pelo navegador: baixa
    $("download").click();
    app.savedSig = curveSig(app.state);
    return;
  }
  try {
    const r = await api("/api/save", {});
    app.savedSig = curveSig(app.state);
    app.state.project = r.project;
    const base = (p) => p.split(/[\\/]/).pop();
    const extra = [r.overlay && `check image ${base(r.overlay)}`,
                   r.project && `project ${base(r.project)}`].filter(Boolean);
    notify(`Saved ${r.path} (${r.beziers} Béziers)` +
           (extra.length ? `, with the ${extra.join(" and the ")}` : ""), "info", 7000);
  } catch (e) {
    notify(e.message, "error", 9000);
  }
}

// ------------------------------------------------------------------ editor (F3)
function renderEditBar(st) {
  const has = !!(st && st.cubics && st.cubics.length);
  $("editbar").hidden = !has;
  $("edit-status").hidden = !has;
  if (!has) return;
  $("undo").disabled = !st.can_undo;
  $("redo").disabled = !st.can_redo;
  $("reset-edits").disabled = !st.edited;
  $("release").disabled = !(st.edits.pins.length || st.edits.segments.length || st.pinned.length);
  const rot = $("rot");
  if (document.activeElement !== rot) rot.value = String(st.edits.rot_deg || 0);
  const sym = st.symmetry || {};
  $("mirror-group").hidden = !sym.axis;
  if (sym.axis) {
    const [low, high] = sym.axis === "vertical" ? ["Left → right", "Right → left"]
                                                : ["Bottom → top", "Top → bottom"];
    $("mirror-low").textContent = `Mirror ${low}`;
    $("mirror-high").textContent = `Mirror ${high}`;
    const tip = "Rebuild one side of the outline as the mirror image of the other";
    $("mirror-low").title = $("mirror-high").title = tip;
  }
}

async function busyCall(fn) {
  $("busy").hidden = false;
  try { const st = await fn(); app.runCount += 1; render(st); }
  catch (e) { notify(e.message, "error", 8000); }
  finally { $("busy").hidden = true; }
}

function setAiPoints(points) {
  // cliques da IA como se veem na tela (mm); a sessão os leva ao referencial da segmentação
  if (!confirmFreeEditLoss("Changing the AI clicks")) return;
  busyCall(() => api("/api/ai_points", { points, params: readParams() }));
}

function setupEditor() {
  app.editor = createEditor({
    svg: $("curve"), view: $("view"), api, notify, pathFromCubics,
    state: () => app.state,
    render: (st) => render(st),
    getScale: () => app.view.s,
    aiPoints: setAiPoints,
    status: (text) => { $("edit-status").textContent = text; },
    toolChanged: (name) => {
      for (const b of document.querySelectorAll("[data-tool]")) {
        b.classList.toggle("active", b.dataset.tool === name);
      }
      $("view").classList.remove("tool-select", "tool-insert", "tool-measure", "tool-ai");
      $("view").classList.add(`tool-${name}`);
    },
  });
  const c = app.editor.cmd;
  for (const b of document.querySelectorAll("[data-tool]")) {
    b.addEventListener("click", () => c.tool(b.dataset.tool));
  }
  c.tool("select");
  $("undo").addEventListener("click", c.undo);
  $("redo").addEventListener("click", c.redo);
  $("pin").addEventListener("click", c.pin);
  $("straighten").addEventListener("click", c.straighten);
  $("align-v").addEventListener("click", () => c.align("vertical"));
  $("align-h").addEventListener("click", () => c.align("horizontal"));
  $("mirror-low").addEventListener("click", () => c.mirror("low"));
  $("mirror-high").addEventListener("click", () => c.mirror("high"));
  $("reset-edits").addEventListener("click", c.reset);
  $("ai-clear").addEventListener("click", () => {
    if (app.state && (app.state.ai_points || []).length) setAiPoints([]);
  });
  $("rot").addEventListener("change", (e) => {
    const deg = Number(e.target.value);
    if (!Number.isFinite(deg) || !app.state) return;
    if (!confirmFreeEditLoss("Rotating")) { renderEditBar(app.state); return; }
    busyCall(() => api("/api/rotate", { deg }));
  });
  $("release").addEventListener("click", () => {
    if (!window.confirm("Unpin every node and fixed segment and re-run the detection?")) return;
    busyCall(() => api("/api/clear_constraints", {}));
  });
  window.addEventListener("keyup", (e) => app.editor.keyUp(e));
  window.addEventListener("beforeunload", (e) => {
    if (isDirty()) { e.preventDefault(); e.returnValue = ""; }
  });
}

// ------------------------------------------------------------------ início
async function main() {
  app.ui = await api("/api/ui");
  setupEditor();
  buildPanel(app.ui);
  setupView();
  $("file").addEventListener("change", (e) => {
    const f = e.target.files[0];
    if (f) openFile(f);
    e.target.value = "";
  });
  $("save").addEventListener("click", save);
  $("warn-toggle").addEventListener("click", () => {
    $("warnings").hidden = !$("warnings").hidden;
    $("warn-toggle").setAttribute("aria-expanded", String(!$("warnings").hidden));
  });
  $("show-mask").addEventListener("change", updatePhoto);
  $("show-sil").addEventListener("change", () => {
    const sil = $("curve").querySelector(".sil");
    if (sil) sil.style.display = $("show-sil").checked ? "" : "none";
  });
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
    else if (app.editor.keyDown(e)) e.preventDefault();
    else if (e.key === "f" && !/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) fitView();
  });

  const st = await api("/api/state");
  if (st.open && st.params) {                // a sessão já tem resultado: retoma
    opened(st);
    applyPreset(closestPreset(st.params), false);   // base da marcação de "alterado"
    writeParams({ ...app.ui.defaults, ...st.params });
    refreshPanel();
    render(st);
    if (st.project) app.savedSig = curveSig(st);   // projeto reaberto = já salvo
  } else {
    applyPreset(app.ui.start_preset, false);       // a predefinição inicial (F5.3)
    if (st.open) { opened(st); await runNow(); }   // `ptoo gui foto.jpg`
  }
}

main().catch((e) => notify(`Cannot start the app: ${e.message}`, "error", 0));
