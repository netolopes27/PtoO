#!/usr/bin/env python3
# =============================================================================
# test_editcurve.py — curva editável com re-traçado LOCAL (F3)
# -----------------------------------------------------------------------------
# Duas propriedades seguram o desenho:
#   1. numa curva toda Catmull-Rom, o re-traçado local dá EXATAMENTE o que o
#      re-traçado global da v1 (editcore.cubics_through_nodes) daria;
#   2. numa curva vinda do ajuste, uma edição só mexe nos trechos vizinhos — o
#      resto continua bit a bit a curva ajustada.
# =============================================================================

import math
import unittest

from ptoo import editcore as E
from ptoo import editcurve as EC


def circle(n=12, r=20.0, phase=0.13):
    return [(r * math.cos(2 * math.pi * k / n + phase), r * math.sin(2 * math.pi * k / n + phase))
            for k in range(n)]


def wobbly(n=16):
    """Polígono irregular CCW (raio variando) — tangentes não triviais."""
    return [((20 + 4 * math.sin(3 * k)) * math.cos(2 * math.pi * k / n),
             (20 + 4 * math.sin(3 * k)) * math.sin(2 * math.pi * k / n)) for k in range(n)]


def cr_curve(nodes, lines=()):
    return EC.from_cubics(E.cubics_through_nodes(nodes, frozenset(lines)), lines)


def fit_like(nodes):
    """Curva 'do ajuste': G1, mas com handles mais longos que o Catmull-Rom (como as
    cúbicas estufadas do pocket) — qualquer re-traçado global a mudaria."""
    cubs = []
    for b in E.cubics_through_nodes(nodes):
        p0, c1, c2, p3 = b
        cubs.append((p0, (p0[0] + 1.15 * (c1[0] - p0[0]), p0[1] + 1.15 * (c1[1] - p0[1])),
                     (p3[0] + 1.15 * (c2[0] - p3[0]), p3[1] + 1.15 * (c2[1] - p3[1])), p3))
    return EC.from_cubics(cubs)


class TestCurveBasics(unittest.TestCase):
    def assertCubicsClose(self, a, b, tol=1e-9):
        self.assertEqual(len(a), len(b))
        for ba, bb in zip(a, b):
            for p, q in zip(ba, bb):
                self.assertLess(math.hypot(p[0] - q[0], p[1] - q[1]), tol)

    def test_from_cubics_reproduces_the_fit(self):
        c = fit_like(wobbly())
        same = EC.rebuild(c, c.nodes, c.lines)
        self.assertEqual(same.cubics, c.cubics)          # nada mudou → nada refeito

    def test_tangents_read_from_cubics(self):
        c = cr_curve(circle())
        for i, t in enumerate(c.tan):
            self.assertLess(math.hypot(*[a - b for a, b in zip(t, EC.catmull_tangent(c.nodes, i))]),
                            1e-12)

    def test_too_few_nodes(self):
        c = cr_curve(circle(4))
        with self.assertRaises(ValueError):
            EC.rebuild(c, c.nodes[:2], set())

    def test_json_roundtrip(self):
        c = EC.set_handle(cr_curve(wobbly()), 3, "out", (30.0, 10.0))
        c.pinned = {1, 3}
        self.assertEqual(EC.EditCurve.from_json(c.to_json()), c)


class TestEquivalentToGlobalRetrace(TestCurveBasics):
    """Numa curva Catmull-Rom, local == global (v1)."""

    def check(self, nodes_after, lines_after=()):
        want = E.cubics_through_nodes(nodes_after, frozenset(lines_after))
        return want

    def test_move(self):
        nodes = wobbly()
        c = cr_curve(nodes)
        new = E.move_node(nodes, 5, (nodes[5][0] + 2.0, nodes[5][1] - 1.0))
        got = EC.rebuild(c, new, set())
        self.assertCubicsClose(got.cubics, E.cubics_through_nodes(new))

    def test_insert_and_delete(self):
        nodes = wobbly()
        c = cr_curve(nodes)
        a, b = nodes[7], nodes[8]
        ins = E.insert_node(nodes, 7, ((a[0] + b[0]) / 2 + 0.5, (a[1] + b[1]) / 2))
        got = EC.rebuild(c, ins, set())
        self.assertCubicsClose(got.cubics, E.cubics_through_nodes(ins))
        dele = E.delete_node(ins, 3)
        got2 = EC.rebuild(got, dele, set())
        self.assertCubicsClose(got2.cubics, E.cubics_through_nodes(dele))

    def test_straighten(self):
        nodes = wobbly()
        c = cr_curve(nodes)
        new, lines, seg = E.straighten_between(nodes, set(), 2, 5)
        got = EC.rebuild(c, new, lines)
        self.assertCubicsClose(got.cubics, E.cubics_through_nodes(new, frozenset(lines)))
        # e a reta sai reta
        p0, c1, c2, p3 = got.cubics[seg]
        cross = (p3[0] - p0[0]) * (c1[1] - p0[1]) - (p3[1] - p0[1]) * (c1[0] - p0[0])
        self.assertAlmostEqual(cross, 0.0, places=9)

    def test_sequence_of_moves(self):
        nodes = wobbly(20)
        c = cr_curve(nodes)
        for i, d in ((2, (1, 0)), (9, (0, -2)), (3, (-1, 1)), (19, (0.5, 0.5))):
            nodes = E.move_node(nodes, i, (nodes[i][0] + d[0], nodes[i][1] + d[1]))
            c = EC.rebuild(c, nodes, set())
        self.assertCubicsClose(c.cubics, E.cubics_through_nodes(nodes))


class TestLocality(TestCurveBasics):
    def test_move_touches_only_the_four_neighbor_segments(self):
        nodes = wobbly(16)
        c = fit_like(nodes)
        i = 8
        new = E.move_node(nodes, i, (nodes[i][0] + 1.5, nodes[i][1]))
        got = EC.rebuild(c, new, set())
        changed = {k for k in range(16) if got.cubics[k] != c.cubics[k]}
        self.assertEqual(changed, {6, 7, 8, 9})          # trechos i−2 … i+1
        self.assertEqual(got.tan[5], c.tan[5])           # fronteira mantém a tangente

    def test_g1_at_the_boundary(self):
        nodes = wobbly(16)
        c = fit_like(nodes)
        got = EC.rebuild(c, E.move_node(nodes, 8, (nodes[8][0] + 1.5, nodes[8][1])), set())
        for k in range(16):                              # todo nó continua suave
            p = got.nodes[k]
            cin, cout = got.cubics[(k - 1) % 16][2], got.cubics[k][1]
            v1 = EC._unit((p[0] - cin[0], p[1] - cin[1]))
            v2 = EC._unit((cout[0] - p[0], cout[1] - p[1]))
            self.assertAlmostEqual(v1[0] * v2[0] + v1[1] * v2[1], 1.0, places=6, msg=k)

    def test_insert_is_local(self):
        nodes = wobbly(16)
        c = fit_like(nodes)
        a, b = nodes[4], nodes[5]
        new = E.insert_node(nodes, 4, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        got = EC.rebuild(c, new, set())
        kept = [k for k in range(17) if got.cubics[k] in c.cubics]
        self.assertEqual(len(kept), 17 - 4)              # 4 trechos refeitos (i−2 … i+1)


class TestHandles(TestCurveBasics):
    def test_handle_drag_keeps_g1_and_sticks(self):
        nodes = wobbly(12)
        c = cr_curve(nodes)
        p, t = c.nodes[4], c.tan[4]
        ang = math.radians(10)                           # alça girada 10° da tangente
        h = (p[0] + 2.0 * (t[0] * math.cos(ang) - t[1] * math.sin(ang)),
             p[1] + 2.0 * (t[0] * math.sin(ang) + t[1] * math.cos(ang)))
        got = EC.set_handle(c, 4, "out", h)
        self.assertIn(4, got.sticky)
        cin, cout = got.cubics[3][2], got.cubics[4][1]
        self.assertAlmostEqual(cout[0], h[0])
        self.assertAlmostEqual(cout[1], h[1])
        cross = (cout[0] - p[0]) * (p[1] - cin[1]) - (cout[1] - p[1]) * (p[0] - cin[0])
        self.assertAlmostEqual(cross, 0.0, places=9)     # colineares: G1
        # um vizinho que se move não apaga a alça do usuário
        moved = E.move_node(got.nodes, 5, (got.nodes[5][0] + 1, got.nodes[5][1]))
        again = EC.rebuild(got, moved, set())
        self.assertEqual(again.tan[4], got.tan[4])
        self.assertIn(4, again.sticky)

    def test_in_handle(self):
        c = cr_curve(wobbly(12))
        p = c.nodes[2]
        got = EC.set_handle(c, 2, "in", (p[0] - 2.0, p[1]))
        self.assertAlmostEqual(got.cubics[1][2][0], p[0] - 2.0)
        self.assertEqual(got.tan[2], (1.0, 0.0))

    def test_no_free_handle_next_to_a_line(self):
        nodes = wobbly(12)
        new, lines, _seg = E.straighten_between(nodes, set(), 2, 3)
        c = cr_curve(new, lines)
        with self.assertRaises(ValueError):
            EC.set_handle(c, 3, "out", (0, 0))
        with self.assertRaises(ValueError):
            EC.set_handle(c, 5, "out", c.nodes[5])        # alça em cima do nó


if __name__ == "__main__":
    unittest.main()
