// =============================================================================
// editor.js — editor de nós do app (F3, design.md §App web)
// -----------------------------------------------------------------------------
// Ferramentas: Select (V), Insert node (P), Measure (M), Holes (H: furos de
// parafuso — clique põe um, centrado no círculo da foto; clique num furo o tira;
// arrastar o move). Seleção por clique
// (Shift soma) e por retângulo; arrastar nós e alças de Bézier; Del exclui; setas
// empurram (Shift = 1 mm); Ctrl+Z / Ctrl+Shift+Z; Esc cancela; espaço+arrastar ou
// botão do meio movem a vista; duplo clique num nó (ou K) fixa/solta.
//
// Durante o arrasto a curva é re-traçada AQUI (curve.js, cópia do editcurve.py)
// só para a resposta ser imediata; ao soltar, a operação vai para a sessão e a
// curva devolvida por ela é a que vale (WYSIWYG: o SVG salvo é ela).
// =============================================================================

import * as C from "./curve.js";

const SVGNS = "http://www.w3.org/2000/svg";
const HIT_PX = 8;          // raio de clique em nós/alças (px de tela)
const CURVE_HIT_PX = 10;   // distância máxima à curva para inserir
const DRAG_PX = 3;         // abaixo disto um arrasto é um clique

export function createEditor(host) {
  // host: {svg, view, api, notify, render, getScale, confirmLoss, fitView}
  const ed = {
    tool: "select",
    sel: new Set(),
    drag: null,           // arrasto em andamento
    measure: null,        // {a, b} em mm
    space: false,
    queue: Promise.resolve(),
  };
  const st = () => host.state();
  const keepSel = () => { const k = [...ed.sel]; return () => k; };   // mesmos índices

  // ---------------------------------------------------------------- coordenadas
  const mmpp = () => st().mm_per_px;
  const toPx = (p) => [p[0] / mmpp(), -p[1] / mmpp()];
  const eventPx = (e) => {
    const pt = host.svg.createSVGPoint();
    pt.x = e.clientX; pt.y = e.clientY;
    const q = pt.matrixTransform(host.svg.getScreenCTM().inverse());
    return [q.x, q.y];
  };
  const eventMm = (e) => { const q = eventPx(e); return [q[0] * mmpp(), -q[1] * mmpp()]; };
  const screenDistMm = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) / mmpp() * host.getScale();

  function baseCurve() {
    const s = st();
    return s.curve ? C.fromJson(s.curve) : C.fromCubics(s.cubics, s.lines, s.pinned);
  }

  function hasCurve() { const s = st(); return !!(s && s.cubics && s.cubics.length); }

  // ---------------------------------------------------------------- operações na sessão
  function send(op, after) {
    // serializa as operações (setas repetidas, exclusões em série)
    ed.queue = ed.queue.then(async () => {
      try {
        const before = st();
        const res = await host.api("/api/edit", op);
        remapSelection(before, res, after);
        host.render(res);
      } catch (e) {
        host.notify(e.message, "error", 6000);
        host.render(st());                     // desfaz a prévia
      }
    });
    return ed.queue;
  }

  function remapSelection(before, after, explicit) {
    if (explicit) { ed.sel = new Set(explicit(after)); return; }
    const pos = new Map(after.nodes.map((p, i) => [`${p[0]},${p[1]}`, i]));
    const next = new Set();
    for (const i of ed.sel) {
      const p = before.nodes[i];
      if (!p) continue;
      const k = pos.get(`${p[0]},${p[1]}`);
      if (k !== undefined) next.add(k);
    }
    ed.sel = next;
  }

  // ---------------------------------------------------------------- desenho
  let layer = null;
  function ensureLayer() {
    if (!layer || !layer.isConnected) {
      layer = document.createElementNS(SVGNS, "g");
      layer.setAttribute("class", "edit-layer");
      host.svg.appendChild(layer);
    }
    return layer;
  }

  function el(tag, attrs, parent) {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    (parent || layer).appendChild(e);
    return e;
  }

  function showCubics(cubics) {
    const d = host.pathFromCubics(cubics, mmpp());
    for (const p of host.svg.querySelectorAll(".pocket, .halo")) p.setAttribute("d", d);
  }

  function handlesOf(curve, i) {
    const n = curve.nodes.length;
    if (curve.lines.has(i) || curve.lines.has((i - 1 + n) % n)) return [];
    return [["in", curve.cubics[(i - 1 + n) % n][2]], ["out", curve.cubics[i][1]]];
  }

  function draw(curve) {
    if (!hasCurve()) { if (layer) layer.replaceChildren(); return; }
    const s = st();
    curve = curve || baseCurve();
    ensureLayer().replaceChildren();
    const k = 1 / host.getScale();
    const n = curve.nodes.length;
    // eixo de simetria
    const sym = s.symmetry || {};
    if (sym.axis) {
      const [w, h] = s.rectified_size_px;
      const cpx = sym.axis === "vertical" ? sym.c / mmpp() : -sym.c / mmpp();
      el("line", sym.axis === "vertical"
        ? { x1: cpx, y1: 0, x2: cpx, y2: h } : { x1: 0, y1: cpx, x2: w, y2: cpx },
      ).setAttribute("class", `axis${sym.active ? " active" : ""}`);
    }
    // trechos retos
    for (const j of curve.lines) {
      const a = toPx(curve.nodes[j]), b = toPx(curve.nodes[(j + 1) % n]);
      el("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], class: "straight" });
    }
    // alças dos selecionados (até 6 nós, para não poluir)
    if (ed.sel.size && ed.sel.size <= 6) {
      for (const i of ed.sel) {
        if (i >= n) continue;
        const p = toPx(curve.nodes[i]);
        for (const [side, h] of handlesOf(curve, i)) {
          const q = toPx(h);
          el("line", { x1: p[0], y1: p[1], x2: q[0], y2: q[1], class: "handle-line" });
          el("circle", { cx: q[0], cy: q[1], r: 3.5 * k, class: "handle",
                         "data-i": i, "data-side": side });
        }
      }
    }
    // nós
    curve.nodes.forEach((p, i) => {
      const q = toPx(p);
      const sel = ed.sel.has(i);
      const r = (sel ? 5 : 4) * k;
      el("rect", { x: q[0] - r, y: q[1] - r, width: 2 * r, height: 2 * r,
                   class: `node${curve.pinned.has(i) ? " pinned" : ""}${sel ? " sel" : ""}` });
    });
    // pins do run que não caíram em nenhum nó: só marcador (valem como restrição)
    for (const p of s.extra_pins || []) {
      const q = toPx(p), r = 4.5 * k;
      el("path", { d: `M${q[0]},${q[1] - r}L${q[0] + r},${q[1]}L${q[0]},${q[1] + r}L${q[0] - r},${q[1]}Z`,
                   class: "extra-pin" });
    }
    // retângulo de seleção
    if (ed.drag && ed.drag.kind === "rect" && ed.drag.moved) {
      const [a, b] = [ed.drag.p0px, ed.drag.p1px];
      el("rect", { x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]),
                   width: Math.abs(a[0] - b[0]), height: Math.abs(a[1] - b[1]),
                   class: "sel-rect" });
    }
    // furos de parafuso: círculo (diâmetro do corte) e cruz no centro
    holesShown().forEach((h) => {
      const q = toPx(h), r = h[2] / 2 / mmpp(), c = Math.min(r * 0.6, 8 * k);
      el("circle", { cx: q[0], cy: q[1], r, class: "hole" });
      el("path", { d: `M${q[0] - c},${q[1]}H${q[0] + c}M${q[0]},${q[1] - c}V${q[1] + c}`,
                   class: "hole-cross" });
    });
    // cliques da IA (F6.3): verde = peça, vermelho = não é peça
    if (s.params && s.params.method === "ai") {
      for (const p of s.ai_points || []) {
        const q = toPx(p);
        el("circle", { cx: q[0], cy: q[1], r: 5 * k, class: `ai-pt ${p[2] ? "pos" : "neg"}` });
      }
    }
    // pontos de altura (F8.4): losango laranja com a altura
    for (const p of s.height_points || []) {
      const q = toPx(p), r = 6 * k;
      el("path", { d: `M${q[0]},${q[1] - r}L${q[0] + r},${q[1]}L${q[0]},${q[1] + r}` +
                      `L${q[0] - r},${q[1]}Z`, class: "height-pt" });
      const t = el("text", { x: q[0] + 9 * k, y: q[1] - 7 * k, class: "height-label",
                             "font-size": 12 * k });
      t.textContent = `z ${p[2]}`;
    }
    drawMeasure();
    host.status(statusText(curve));
  }

  function drawMeasure() {
    if (!ed.measure) return;
    const { a, b } = ed.measure;
    const pa = toPx(a), pb = toPx(b);
    const k = 1 / host.getScale();
    el("line", { x1: pa[0], y1: pa[1], x2: pb[0], y2: pb[1], class: "measure" });
    for (const q of [pa, pb]) el("circle", { cx: q[0], cy: q[1], r: 3 * k, class: "measure-end" });
    const t = el("text", { x: (pa[0] + pb[0]) / 2 + 8 * k, y: (pa[1] + pb[1]) / 2 - 8 * k,
                           class: "measure-label", "font-size": 13 * k });
    t.textContent = measureText();
  }

  function measureText() {
    if (!ed.measure) return "";
    const { a, b } = ed.measure;
    const dx = b[0] - a[0], dy = b[1] - a[1];
    return `${Math.hypot(dx, dy).toFixed(2)} mm  (Δx ${Math.abs(dx).toFixed(2)}, Δy ${Math.abs(dy).toFixed(2)})`;
  }

  function statusText(curve) {
    const s = st();
    if (ed.tool === "hole") {
      const n = (s.holes || []).length;
      return `Holes: click a hole on the photo to add one (Ø ${host.holeDiameter()} mm, ` +
             `snaps to the circle) · drag to move · click a hole to remove it · ` +
             `${n} hole${n === 1 ? "" : "s"}`;
    }
    if (ed.tool === "height") {
      const n = (s.height_points || []).length;
      return `Heights: click ON the edge of a raised part (its outer face) and give its ` +
             `height above the paper · click a diamond to remove it · ${n} point` +
             `${n === 1 ? "" : "s"}` + (s.camera ? "" : " · no camera pose: heights do nothing");
    }
    if (ed.tool === "ai") {
      const n = (s.ai_points || []).length;
      const how = s.ai ? (s.ai.prompt === "box" ? "automatic box" : `${n} click${n === 1 ? "" : "s"}`) : "";
      return `AI: click several spots on the part · Alt+click: not part · click a dot to ` +
             `remove it` + (s.ai ? ` · ${how}, score ${s.ai.score.toFixed(2)}` : "");
    }
    const parts = [`${curve.nodes.length} nodes`];
    if (ed.sel.size) parts.push(`${ed.sel.size} selected`);
    const npin = curve.pinned.size + (s.extra_pins || []).length;
    if (npin) parts.push(`${npin} pinned`);
    if (curve.lines.size) parts.push(`${curve.lines.size} straight`);
    if (s.symmetry && s.symmetry.axis) {
      parts.push(`symmetry ${s.symmetry.axis}: ${s.symmetry.active ? "on" : "broken (use Mirror)"}`);
    }
    if (s.free_edits) parts.push(`${s.free_edits} free edit${s.free_edits === 1 ? "" : "s"}`);
    if (ed.measure) parts.push(`measure ${measureText()}`);
    return parts.join(" · ");
  }

  // ---------------------------------------------------------------- acerto (hit test)
  function hitHandle(mm, curve) {
    if (!ed.sel.size || ed.sel.size > 6) return null;
    let best = null;
    for (const i of ed.sel) {
      if (i >= curve.nodes.length) continue;
      for (const [side, h] of handlesOf(curve, i)) {
        const d = screenDistMm(mm, h);
        if (d <= HIT_PX && (!best || d < best.d)) best = { i, side, d };
      }
    }
    return best;
  }

  function hitNode(mm, curve) {
    let best = null;
    curve.nodes.forEach((p, i) => {
      const d = screenDistMm(mm, p);
      if (d <= HIT_PX && (!best || d < best.d)) best = { i, d };
    });
    return best;
  }

  // ---------------------------------------------------------------- furos
  function holesShown() {
    const hs = (st().holes || []).map((h) => [...h]);
    const d = ed.drag;
    if (d && d.kind === "hole" && d.moved) hs[d.k] = [d.xy[0], d.xy[1], hs[d.k][2]];
    return hs;
  }

  function hitHole(mm) {
    let best = null;
    (st().holes || []).forEach((h, k) => {
      const dist = Math.hypot(h[0] - mm[0], h[1] - mm[1]);
      if ((dist <= h[2] / 2 || screenDistMm(h, mm) <= HIT_PX) && (!best || dist < best.dist)) {
        best = { k, dist };
      }
    });
    return best;
  }

  function holeUp(d) {
    const hs = (st().holes || []).map((h) => [...h]);
    if (d.k === undefined) {
      const dia = host.holeDiameter();
      if (!(dia > 0 && dia <= 50)) return host.notify("Set the hole diameter first (mm).", "info", 4000);
      hs.push([d.start[0], d.start[1], dia]);
      return send({ op: "holes", holes: hs, snap: [hs.length - 1] }, keepSel());  // só o novo
    }
    if (!d.moved) hs.splice(d.k, 1);
    else hs[d.k] = [d.xy[0], d.xy[1], hs[d.k][2]];
    return send({ op: "holes", holes: hs }, keepSel());
  }

  // ---------------------------------------------------------------- ponteiro
  function aiClick(mm, exclude) {
    // clique perto de um ponto existente o remove; senão acrescenta (Alt = não é peça)
    const pts = (st().ai_points || []).map((p) => [...p]);
    const i = pts.findIndex((p) => screenDistMm(p, mm) <= HIT_PX);
    if (i >= 0) pts.splice(i, 1); else pts.push([mm[0], mm[1], exclude ? 0 : 1]);
    host.aiPoints(pts);
  }

  function heightClick(mm) {
    // clique perto de um ponto existente o remove; senão pergunta a altura e acrescenta
    const pts = (st().height_points || []).map((p) => [...p]);
    const i = pts.findIndex((p) => screenDistMm(p, mm) <= HIT_PX);
    if (i >= 0) { pts.splice(i, 1); host.heightPoints(pts); return; }
    const z = host.askHeight();
    if (z === null) return;
    pts.push([mm[0], mm[1], z]);
    host.heightPoints(pts);
  }

  function pointerDown(e) {
    if (ed.tool === "height") {
      if (!st() || e.button !== 0 || ed.space) return false;
      ed.drag = { kind: "height", mm: eventMm(e) };
      return true;
    }
    if (ed.tool === "ai") {
      if (!st() || e.button !== 0 || ed.space) return false;
      ed.drag = { kind: "ai", mm: eventMm(e), exclude: e.altKey };
      return true;
    }
    if (!hasCurve() || e.button !== 0 || ed.space) return false;
    const mm = eventMm(e);
    if (ed.tool === "hole") {
      const hit = hitHole(mm);
      ed.drag = { kind: "hole", k: hit ? hit.k : undefined, start: mm, xy: mm, moved: false };
      return true;
    }
    const curve = baseCurve();
    if (ed.tool === "measure") {
      const a = snap(mm, curve, e);
      ed.measure = { a, b: a };
      ed.drag = { kind: "measure" };
      draw(curve);
      return true;
    }
    const hh = hitHandle(mm, curve);
    if (hh) {
      ed.drag = { kind: "handle", i: hh.i, side: hh.side, curve, start: mm, moved: false };
      return true;
    }
    const hn = hitNode(mm, curve);
    if (hn) {
      if (e.shiftKey) {
        if (ed.sel.has(hn.i)) ed.sel.delete(hn.i); else ed.sel.add(hn.i);
      } else if (!ed.sel.has(hn.i)) {
        ed.sel = new Set([hn.i]);
      }
      const idx = ed.sel.has(hn.i) ? [hn.i, ...[...ed.sel].filter((i) => i !== hn.i)] : [];
      ed.drag = { kind: "nodes", idx, orig: idx.map((i) => curve.nodes[i]), curve,
                  start: mm, moved: false };
      draw(curve);
      return true;
    }
    if (ed.tool === "insert") {
      const hit = C.nearestOnCurve(curve.cubics, mm);
      if (hit.segment >= 0 && screenDistMm(mm, hit.xy) <= CURVE_HIT_PX) {
        const xy = hit.xy;
        send({ op: "insert", segment: hit.segment, xy }, (res) => {
          let k = 0, dk = Infinity;
          res.nodes.forEach((p, i) => { const d = Math.hypot(p[0] - xy[0], p[1] - xy[1]);
                                        if (d < dk) { dk = d; k = i; } });
          return [k];
        });
        return true;
      }
      return false;                            // longe da curva: arrasta a vista
    }
    // Select em área vazia: retângulo de seleção
    const px = eventPx(e);
    ed.drag = { kind: "rect", p0px: px, p1px: px, start: mm, moved: false, add: e.shiftKey,
                curve };
    return true;
  }

  function snap(mm, curve, e) {
    if (e.ctrlKey || e.metaKey) return mm;
    const hn = hitNode(mm, curve);
    return hn ? curve.nodes[hn.i] : mm;
  }

  function pointerMove(e) {
    const d = ed.drag;
    if (!d) return false;
    if (d.kind === "ai" || d.kind === "height") return true;
    const mm = eventMm(e);
    if (d.kind === "hole") {
      if (d.k === undefined) return true;
      if (!d.moved && screenDistMm(mm, d.start) < DRAG_PX) return true;
      const h = st().holes[d.k];
      d.moved = true;
      d.xy = [h[0] + mm[0] - d.start[0], h[1] + mm[1] - d.start[1]];
      draw();
      return true;
    }
    if (d.kind === "measure") {
      ed.measure.b = snap(mm, baseCurve(), e);
      draw();
      return true;
    }
    if (!d.moved && screenDistMm(mm, d.start) < DRAG_PX) return true;
    d.moved = true;
    if (d.kind === "rect") {
      d.p1px = eventPx(e);
      draw(d.curve);
    } else if (d.kind === "nodes") {
      const delta = [mm[0] - d.start[0], mm[1] - d.start[1]];
      d.moves = previewMoves(d, delta);
      try {
        d.preview = C.moveNodes(d.curve, d.moves);
        showCubics(d.preview.cubics);
        draw(d.preview);
      } catch { /* prévia impossível: mantém a anterior */ }
    } else if (d.kind === "handle") {
      try {
        d.preview = C.setHandle(d.curve, d.i, d.side, mm);
        d.xy = mm;
        showCubics(d.preview.cubics);
        draw(d.preview);
      } catch { /* alça sobre o nó */ }
    }
    return true;
  }

  function previewMoves(d, delta) {
    const moves = d.idx.map((i, k) => [i, [d.orig[k][0] + delta[0], d.orig[k][1] + delta[1]]]);
    const sym = st().symmetry || {};
    if (moves.length === 1 && sym.active) {          // a sessão move o par espelhado junto
      const n = d.curve.nodes.length;
      const [i, xy] = moves[0];
      const j = (n - i) % n;
      if (j === i) {
        if (sym.axis === "vertical") xy[0] = sym.c; else xy[1] = sym.c;
      } else {
        moves.push([j, C.mirrorPoint(xy, sym.axis, sym.c)]);
      }
    }
    return moves;
  }

  function pointerUp(e) {
    const d = ed.drag;
    if (!d) return false;
    ed.drag = null;
    if (d.kind === "ai") { aiClick(d.mm, d.exclude); return true; }
    if (d.kind === "height") { heightClick(d.mm); return true; }
    if (d.kind === "hole") { holeUp(d); return true; }
    if (d.kind === "measure") { draw(); return true; }
    if (d.kind === "rect") {
      if (!d.moved) { if (!d.add) ed.sel.clear(); draw(); return true; }
      const [a, b] = [d.p0px, d.p1px];
      const x0 = Math.min(a[0], b[0]), x1 = Math.max(a[0], b[0]);
      const y0 = Math.min(a[1], b[1]), y1 = Math.max(a[1], b[1]);
      const next = d.add ? new Set(ed.sel) : new Set();
      d.curve.nodes.forEach((p, i) => {
        const q = toPx(p);
        if (q[0] >= x0 && q[0] <= x1 && q[1] >= y0 && q[1] <= y1) next.add(i);
      });
      ed.sel = next;
      draw();
      return true;
    }
    if (!d.moved || !d.preview) { draw(); return true; }
    if (d.kind === "nodes") {
      const [i, xy] = d.moves[0];
      if (d.idx.length === 1) send({ op: "move", i, xy }, keepSel());
      else send({ op: "move_selection", sel: d.idx, xy }, keepSel());
    } else if (d.kind === "handle") {
      send({ op: "handle", i: d.i, side: d.side, xy: d.xy }, keepSel());
    }
    return true;
  }

  function cancelDrag() {
    if (!ed.drag) return false;
    ed.drag = null;
    host.render(st());
    return true;
  }

  function dblClick(e) {
    if (!hasCurve()) return false;
    const hn = hitNode(eventMm(e), baseCurve());
    if (!hn) return false;
    send({ op: "toggle_pin", i: hn.i });
    return true;
  }

  // ---------------------------------------------------------------- comandos
  const selected = () => [...ed.sel].sort((a, b) => a - b);

  const cmd = {
    tool(name) {
      ed.tool = name;
      if (name !== "measure") ed.measure = null;
      host.toolChanged(name);
      draw();
    },
    undo() { if (st() && st().can_undo) send({ op: "undo" }); },
    redo() { if (st() && st().can_redo) send({ op: "redo" }); },
    reset() { if (st() && st().edited) send({ op: "reset" }); },
    pin() {
      // fixa todos os selecionados; se todos já estão fixos, solta
      const s = st();
      const pinned = new Set(s.pinned);
      const sel = selected();
      if (!sel.length) return host.notify("Select nodes to pin first.", "info", 3000);
      const allPinned = sel.every((i) => pinned.has(i));
      for (const i of sel) if (pinned.has(i) === allPinned) send({ op: "toggle_pin", i }, keepSel());
    },
    straighten() {
      const sel = selected();
      if (sel.length !== 2) return host.notify("Select exactly two nodes to make a straight line.",
                                               "info", 4000);
      send({ op: "straighten", i: sel[0], j: sel[1] }, () => []);
    },
    align(axis) {
      const sel = selected();
      if (sel.length < 2) return host.notify("Select two or more nodes to align.", "info", 4000);
      send({ op: "align", sel, axis }, keepSel());
    },
    mirror(keep) { send({ op: "mirror", keep }, () => []); },
    remove() {
      const s = st();
      const targets = selected().map((i) => s.nodes[i]);
      ed.sel.clear();
      for (const p of targets) {
        ed.queue = ed.queue.then(async () => {
          const cur = st();
          const i = cur.nodes.findIndex((q) => q[0] === p[0] && q[1] === p[1]);
          if (i < 0) return;                    // já saiu (par espelhado)
          try { host.render(await host.api("/api/edit", { op: "delete", i })); }
          catch (e) { host.notify(e.message, "error", 5000); }
        });
      }
    },
    nudge(dx, dy) {
      const sel = selected();
      if (!sel.length) return;
      const p = st().nodes[sel[0]];
      send({ op: "move_selection", sel, xy: [p[0] + dx, p[1] + dy] }, keepSel());
    },
    escape() {
      if (cancelDrag()) return;
      if (ed.measure) { ed.measure = null; draw(); return; }
      if (ed.sel.size) { ed.sel.clear(); draw(); return; }
      if (ed.tool !== "select") cmd.tool("select");
    },
    selectAll() { ed.sel = new Set(st().nodes.map((_, i) => i)); draw(); },
  };

  function keyDown(e) {
    const tag = (e.target && e.target.tagName) || "";
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(tag)) return false;
    if (!hasCurve()) return false;
    const ctrl = e.ctrlKey || e.metaKey;
    const k = e.key;
    if (k === " ") { ed.space = true; host.view.classList.add("pan-ready"); return true; }
    if (ctrl && k.toLowerCase() === "z") { if (e.shiftKey) cmd.redo(); else cmd.undo(); return true; }
    if (ctrl && k.toLowerCase() === "y") { cmd.redo(); return true; }
    if (ctrl && k.toLowerCase() === "a") { cmd.selectAll(); return true; }
    if (ctrl || e.altKey) return false;
    const step = e.shiftKey ? 1.0 : 0.1;
    switch (k) {
      case "Escape": cmd.escape(); return true;
      case "Delete": case "Backspace": cmd.remove(); return true;
      case "ArrowLeft": cmd.nudge(-step, 0); return true;
      case "ArrowRight": cmd.nudge(step, 0); return true;
      case "ArrowUp": cmd.nudge(0, step); return true;       // mm: Y para cima
      case "ArrowDown": cmd.nudge(0, -step); return true;
    }
    switch (k.toLowerCase()) {
      case "v": cmd.tool("select"); return true;
      case "p": cmd.tool("insert"); return true;
      case "m": cmd.tool("measure"); return true;
      case "h": cmd.tool("hole"); return true;
      case "z": cmd.tool("height"); return true;
      case "a":
        if (st() && st().params.method === "ai") { cmd.tool("ai"); return true; }
        return false;
      case "k": cmd.pin(); return true;
      case "l": cmd.straighten(); return true;
    }
    return false;
  }

  function keyUp(e) {
    if (e.key === " ") { ed.space = false; host.view.classList.remove("pan-ready"); }
  }

  return { draw, pointerDown, pointerMove, pointerUp, dblClick, keyDown, keyUp, cmd,
           get tool() { return ed.tool; }, get selection() { return selected(); },
           clearSelection() { ed.sel.clear(); } };
}
