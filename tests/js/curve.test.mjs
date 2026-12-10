// =============================================================================
// curve.test.mjs — a cópia JS da curva editável (ptoo/web/curve.js) contra a
// referência Python, pelos vetores de tests/golden/editcurve_vectors.json (D4).
// Rodar:  node --test tests/js/
// =============================================================================

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import * as C from "../../ptoo/web/curve.js";

const VECTORS = fileURLToPath(new URL("../golden/editcurve_vectors.json", import.meta.url));
const doc = JSON.parse(readFileSync(VECTORS, "utf-8"));

function close(a, b, tol, path = "$") {
  if (Array.isArray(a)) {
    if (!Array.isArray(b) || a.length !== b.length) return `${path}: length/type differs`;
    for (let k = 0; k < a.length; k++) {
      const err = close(a[k], b[k], tol, `${path}[${k}]`);
      if (err) return err;
    }
    return null;
  }
  if (a && typeof a === "object") {
    const ka = Object.keys(a).sort(), kb = Object.keys(b).sort();
    if (ka.join() !== kb.join()) return `${path}: keys differ (${ka} vs ${kb})`;
    for (const k of ka) {
      const err = close(a[k], b[k], tol, `${path}.${k}`);
      if (err) return err;
    }
    return null;
  }
  if (typeof a === "number") return Math.abs(a - b) <= tol ? null : `${path}: ${a} != ${b}`;
  return a === b ? null : `${path}: ${a} != ${b}`;
}

function run(c) {
  const prev = C.fromJson(c.prev);
  const op = c.op;
  if (op.kind === "rebuild") return C.rebuild(prev, op.nodes, op.lines, { touched: op.touched });
  if (op.kind === "handle") return C.setHandle(prev, op.i, op.side, op.xy);
  throw new Error(`unknown op ${op.kind}`);
}

test("there are shared vectors", () => {
  assert.ok(doc.cases.length >= 10);
});

for (const c of doc.cases) {
  test(`vector: ${c.name}`, () => {
    const got = C.toJson(run(c));
    assert.equal(close(got, c.want, doc.tol), null);
  });
}

test("fromCubics reproduces the fit exactly", () => {
  const c = C.fromJson(doc.cases[0].prev);
  const same = C.rebuild(c, c.nodes, c.lines);
  assert.deepEqual(same.cubics, c.cubics);
});

test("rebuild needs three nodes", () => {
  const c = C.fromJson(doc.cases[0].prev);
  assert.throws(() => C.rebuild(c, c.nodes.slice(0, 2), []), /at least 3 nodes/);
});

test("no free handle next to a straight segment", () => {
  const c = C.fromJson(doc.cases.find((v) => v.name === "straighten").want);
  const k = [...c.lines][0];
  assert.throws(() => C.setHandle(c, k, "out", [0, 0]), /no free handle/);
});

test("nearestOnCurve finds the point on the right segment", () => {
  const c = C.fromJson(doc.cases[0].prev);
  const q = C.bezierPoint(c.cubics[7], 0.37);
  const hit = C.nearestOnCurve(c.cubics, [q[0] + 1e-4, q[1]]);
  assert.equal(hit.segment, 7);
  assert.ok(Math.abs(hit.t - 0.37) < 1e-3);
  assert.ok(hit.dist < 2e-4);
});

test("moveNodes previews a move like rebuild", () => {
  const c = C.fromJson(doc.cases[0].prev);
  const v = doc.cases[0];
  const i = v.op.nodes.findIndex((p, k) => p[0] !== c.nodes[k][0] || p[1] !== c.nodes[k][1]);
  const got = C.moveNodes(c, [[i, v.op.nodes[i]]]);
  assert.equal(close(C.toJson(got), v.want, doc.tol), null);
});

test("mirrorPoint", () => {
  assert.deepEqual(C.mirrorPoint([3, 4], "vertical", 1), [-1, 4]);
  assert.deepEqual(C.mirrorPoint([3, 4], "horizontal", 1), [3, -2]);
});
