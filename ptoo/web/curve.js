// =============================================================================
// curve.js — CÓPIA em JS da curva editável (ptoo/editcurve.py) — F3
// -----------------------------------------------------------------------------
// Existe só para o arrastar responder na hora: durante o arrasto o editor re-traça
// localmente com estas funções; ao soltar, a operação vai para a sessão (Python) e
// a curva devolvida por ela é a que vale. A fonte da verdade é o Python; os dois são
// mantidos iguais pelos vetores de tests/golden/editcurve_vectors.json, conferidos
// pelos testes Python e por `node --test tests/js/`.
//
// Pontos são [x, y] em mm; uma cúbica é [p0, c1, c2, p3]. Sem dependências e sem DOM
// (roda no navegador e no node).
// =============================================================================

export const ANCHOR_HANDLE_CAP = 0.40;     // = ptoo.geom.ANCHOR_HANDLE_CAP

const mod = (a, n) => ((a % n) + n) % n;
const key = (p) => `${p[0]},${p[1]}`;

// ------------------------------------------------------------------ geometria (geom.py)
export function unit(v) {
  const n = Math.hypot(v[0], v[1]);
  return n > 1e-12 ? [v[0] / n, v[1] / n] : [0, 0];
}

export function capHandles(bez, cap = ANCHOR_HANDLE_CAP) {
  const [p0, c1, c2, p3] = bez;
  const L = Math.hypot(p3[0] - p0[0], p3[1] - p0[1]);
  if (L < 1e-9) return bez;
  const clamp = (anchor, ctrl) => {
    const vx = ctrl[0] - anchor[0], vy = ctrl[1] - anchor[1];
    const d = Math.hypot(vx, vy);
    if (d > cap * L && d > 1e-9) {
      const s = (cap * L) / d;
      return [anchor[0] + vx * s, anchor[1] + vy * s];
    }
    return ctrl;
  };
  return [p0, clamp(p0, c1), clamp(p3, c2), p3];
}

export function bezierPoint(bez, t) {
  const [b0, b1, b2, b3] = bez;
  const u = 1.0 - t;
  const c0 = u * u * u, c1 = 3 * u * u * t, c2 = 3 * u * t * t, c3 = t * t * t;
  return [c0 * b0[0] + c1 * b1[0] + c2 * b2[0] + c3 * b3[0],
          c0 * b0[1] + c1 * b1[1] + c2 * b2[1] + c3 * b3[1]];
}

export function segmentsCross(p1, p2, p3, p4) {
  const d = (p2[0] - p1[0]) * (p4[1] - p3[1]) - (p2[1] - p1[1]) * (p4[0] - p3[0]);
  if (Math.abs(d) < 1e-12) return false;
  const t = ((p3[0] - p1[0]) * (p4[1] - p3[1]) - (p3[1] - p1[1]) * (p4[0] - p3[0])) / d;
  const u = ((p3[0] - p1[0]) * (p2[1] - p1[1]) - (p3[1] - p1[1]) * (p2[0] - p1[0])) / d;
  return t > 1e-6 && t < 1 - 1e-6 && u > 1e-6 && u < 1 - 1e-6;
}

function sample(bez, nsamp) {
  const pts = [];
  for (let k = 0; k <= nsamp; k++) pts.push(bezierPoint(bez, k / nsamp));
  return pts;
}

export function cubicIsSimple(bez, nsamp = 16) {
  const pts = sample(bez, nsamp);
  for (let i = 0; i < pts.length - 1; i++) {
    for (let j = i + 2; j < pts.length - 1; j++) {
      if (i === 0 && j === pts.length - 2) continue;
      if (segmentsCross(pts[i], pts[i + 1], pts[j], pts[j + 1])) return false;
    }
  }
  return true;
}

function shrinkHandles(bez, f) {
  const [p0, c1, c2, p3] = bez;
  return [p0, [p0[0] + (c1[0] - p0[0]) * f, p0[1] + (c1[1] - p0[1]) * f],
          [p3[0] + (c2[0] - p3[0]) * f, p3[1] + (c2[1] - p3[1]) * f], p3];
}

// ------------------------------------------------------------------ de-loop (fit/anchored.py)
export function selfIntersectingIndices(cubics, window = 8, nsamp = 20) {
  const n = cubics.length;
  const polys = cubics.map((b) => sample(b, nsamp));
  const bad = new Set();
  for (let i = 0; i < n; i++) {
    if (!cubicIsSimple(cubics[i])) bad.add(i);
    const Pi = polys[i];
    for (let dj = 1; dj < Math.min(window, n); dj++) {
      const j = (i + dj) % n;
      const Pj = polys[j];
      let crossed = false;
      for (let a = 0; a < Pi.length - 1 && !crossed; a++) {
        for (let b = 0; b < Pj.length - 1; b++) {
          if (dj === 1 && a === Pi.length - 2 && b === 0) continue;
          if (dj === n - 1 && a === 0 && b === Pj.length - 2) continue;
          if (segmentsCross(Pi[a], Pi[a + 1], Pj[b], Pj[b + 1])) { crossed = true; break; }
        }
      }
      if (crossed) { bad.add(i); bad.add(j); }
    }
  }
  return bad;
}

export function repairSelfIntersections(cubics, window = 8, maxIter = 12) {
  const cubs = cubics.slice();
  if (cubs.length < 3) return cubs;
  for (let it = 0; it < maxIter; it++) {
    const bad = selfIntersectingIndices(cubs, window);
    if (!bad.size) break;
    for (const i of bad) cubs[i] = shrinkHandles(cubs[i], 0.7);
  }
  return cubs;
}

// ------------------------------------------------------------------ curva editável
export function catmullTangent(nodes, i) {
  const n = nodes.length;
  const a = nodes[mod(i - 1, n)], b = nodes[(i + 1) % n];
  return unit([b[0] - a[0], b[1] - a[1]]);
}

export function tangentsFromCubics(cubics) {
  const n = cubics.length;
  return cubics.map((bz, k) => {
    const [p0, c1] = bz;
    let t = unit([c1[0] - p0[0], c1[1] - p0[1]]);
    if (t[0] === 0 && t[1] === 0) {
      const prev = cubics[mod(k - 1, n)];
      t = unit([prev[3][0] - prev[2][0], prev[3][1] - prev[2][1]]);
    }
    if (t[0] === 0 && t[1] === 0) t = unit([bz[3][0] - p0[0], bz[3][1] - p0[1]]);
    return t;
  });
}

export function fromCubics(cubics, lines = [], pinned = []) {
  const cubs = cubics.map((b) => b.map((p) => [+p[0], +p[1]]));
  return { nodes: cubs.map((b) => b[0]), tan: tangentsFromCubics(cubs), cubics: cubs,
           lines: new Set(lines), pinned: new Set(pinned), sticky: new Set() };
}

export function fromJson(d) {
  const pt = (p) => [+p[0], +p[1]];
  return { nodes: d.nodes.map(pt), tan: d.tan.map(pt), cubics: d.cubics.map((b) => b.map(pt)),
           lines: new Set(d.lines), pinned: new Set(d.pinned || []),
           sticky: new Set(d.sticky || []) };
}

export function toJson(c) {
  const num = (a, b) => a - b;
  return { nodes: c.nodes, tan: c.tan, cubics: c.cubics,
           lines: [...c.lines].sort(num), pinned: [...c.pinned].sort(num),
           sticky: [...c.sticky].sort(num) };
}

export function segmentCubic(nodes, lines, tan, k) {
  const n = nodes.length;
  const p0 = nodes[k], p3 = nodes[(k + 1) % n];
  const segDir = (j) => {
    const a = nodes[mod(j, n)], b = nodes[mod(j + 1, n)];
    return unit([b[0] - a[0], b[1] - a[1]]);
  };
  let t0, t1;
  if (lines.has(k)) {
    t0 = t1 = segDir(k);
  } else {
    t0 = lines.has(mod(k - 1, n)) ? segDir(k - 1) : tan[k];
    t1 = lines.has((k + 1) % n) ? segDir(k + 1) : tan[(k + 1) % n];
  }
  const a = Math.hypot(p3[0] - p0[0], p3[1] - p0[1]) / 3.0;
  return capHandles([p0, [p0[0] + t0[0] * a, p0[1] + t0[1] * a],
                     [p3[0] - t1[0] * a, p3[1] - t1[1] * a], p3]);
}

/** Igual a editcurve.rebuild: re-traça só o que mudou em relação a `prev` (nós casados
 *  por posição exata). `opts`: {pinned, sticky, touched} (iteráveis de índices). */
export function rebuild(prev, nodesIn, linesIn, opts = {}) {
  const nodes = nodesIn.map((p) => [+p[0], +p[1]]);
  const n = nodes.length, m = prev.nodes.length;
  if (n < 3) throw new Error("an outline needs at least 3 nodes");
  const lines = new Set([...linesIn].map((k) => mod(k, n)));
  const oldIndex = new Map();
  prev.nodes.forEach((p, i) => oldIndex.set(key(p), i));
  const carried = nodes.map((p) => (oldIndex.has(key(p)) ? oldIndex.get(key(p)) : null));
  let sticky;
  if (opts.sticky == null) {
    sticky = new Set();
    carried.forEach((c, i) => { if (c !== null && prev.sticky.has(c)) sticky.add(i); });
  } else {
    sticky = new Set([...opts.sticky].map((i) => mod(i, n)));
  }
  const touched = new Set(opts.touched || []);
  const oldSeg = [];
  for (let k = 0; k < n; k++) {
    const a = carried[k], b = carried[(k + 1) % n];
    oldSeg.push(a !== null && b !== null && (a + 1) % m === b ? a : null);
  }
  const recompute = new Set();
  for (let i = 0; i < n; i++) {
    if (carried[i] === null || touched.has(i)) {
      recompute.add(mod(i - 1, n)); recompute.add(i); recompute.add((i + 1) % n);
    }
  }
  const segChanged = new Set();
  for (let k = 0; k < n; k++) {
    if (oldSeg[k] === null || lines.has(k) !== prev.lines.has(oldSeg[k])) {
      segChanged.add(k); recompute.add(k); recompute.add((k + 1) % n);
    }
  }
  const tan = nodes.map((_, i) => {
    if (recompute.has(i) && !sticky.has(i)) return catmullTangent(nodes, i);
    if (carried[i] !== null) return prev.tan[carried[i]];
    return catmullTangent(nodes, i);
  });
  let cubics = [];
  for (let k = 0; k < n; k++) {
    if (segChanged.has(k) || recompute.has(k) || recompute.has((k + 1) % n)) {
      cubics.push(segmentCubic(nodes, lines, tan, k));
    } else {
      cubics.push(prev.cubics[oldSeg[k]]);
    }
  }
  cubics = repairSelfIntersections(cubics);
  return { nodes, tan, cubics, lines,
           pinned: new Set(opts.pinned == null ? prev.pinned : opts.pinned), sticky };
}

/** Igual a editcurve.set_handle: arrasto da alça `side` ('in'|'out') do nó i. */
export function setHandle(curve, iIn, side, xy) {
  const n = curve.nodes.length;
  const i = mod(iIn, n);
  if (curve.lines.has(i) || curve.lines.has(mod(i - 1, n))) {
    throw new Error("a node next to a straight segment has no free handle");
  }
  const p = curve.nodes[i];
  const x = +xy[0], y = +xy[1];
  const v = side === "out" ? [x - p[0], y - p[1]] : [p[0] - x, p[1] - y];
  const t = unit(v);
  if (t[0] === 0 && t[1] === 0) throw new Error("the handle cannot sit on its node");
  const tan = curve.tan.slice();
  tan[i] = t;
  const sticky = new Set(curve.sticky);
  sticky.add(i);
  const cubics = curve.cubics.slice();
  const kOut = i, kIn = mod(i - 1, n);
  const co = cubics[kOut].slice(), ci = cubics[kIn].slice();
  let lenOut = Math.hypot(co[1][0] - p[0], co[1][1] - p[1]);
  let lenIn = Math.hypot(ci[2][0] - p[0], ci[2][1] - p[1]);
  if (side === "out") lenOut = Math.hypot(v[0], v[1]);
  else lenIn = Math.hypot(v[0], v[1]);
  co[1] = [p[0] + t[0] * lenOut, p[1] + t[1] * lenOut];
  ci[2] = [p[0] - t[0] * lenIn, p[1] - t[1] * lenIn];
  cubics[kOut] = co;
  cubics[kIn] = ci;
  return { nodes: curve.nodes.slice(), tan, cubics: repairSelfIntersections(cubics),
           lines: new Set(curve.lines), pinned: new Set(curve.pinned), sticky };
}

// ------------------------------------------------------------------ ajudantes do editor
/** Prévia de mover nós: `moves` = [[i, [x, y]], …] (com a simetria já resolvida). */
export function moveNodes(curve, moves) {
  const nodes = curve.nodes.slice();
  for (const [i, xy] of moves) nodes[i] = [+xy[0], +xy[1]];
  return rebuild(curve, nodes, curve.lines);
}

/** Espelho de um ponto em torno do eixo ('vertical' = reta x=c). */
export function mirrorPoint(pt, axis, c) {
  return axis === "vertical" ? [2 * c - pt[0], pt[1]] : [pt[0], 2 * c - pt[1]];
}

/** Ponto da curva mais perto de `xy`: {segment, t, xy, dist}. */
export function nearestOnCurve(cubics, xy, nsamp = 48) {
  let best = { segment: -1, t: 0, xy: null, dist: Infinity };
  cubics.forEach((b, k) => {
    for (let s = 0; s <= nsamp; s++) {
      const q = bezierPoint(b, s / nsamp);
      const d = Math.hypot(q[0] - xy[0], q[1] - xy[1]);
      if (d < best.dist) best = { segment: k, t: s / nsamp, xy: q, dist: d };
    }
  });
  if (best.segment < 0) return best;
  // refino por busca ternária em torno da melhor amostra
  const b = cubics[best.segment];
  let lo = Math.max(0, best.t - 1 / nsamp), hi = Math.min(1, best.t + 1 / nsamp);
  const f = (t) => { const q = bezierPoint(b, t); return Math.hypot(q[0] - xy[0], q[1] - xy[1]); };
  for (let it = 0; it < 40; it++) {
    const m1 = lo + (hi - lo) / 3, m2 = hi - (hi - lo) / 3;
    if (f(m1) < f(m2)) hi = m2; else lo = m1;
  }
  const t = (lo + hi) / 2;
  const q = bezierPoint(b, t);
  return { segment: best.segment, t, xy: q, dist: f(t) };
}
