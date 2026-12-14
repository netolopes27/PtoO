#!/usr/bin/env python3
# =============================================================================
# test_constraints.py — restrições do usuário: giro, pins, segmentos fixos
# -----------------------------------------------------------------------------
# Portado de test_photo_to_outline.py da v1 (método a método, por script):
# `P.x` virou o módulo da v2 que define `x`. Métodos que dependem do pipeline
# (generate_outline, polygon_to_svg, cache do fit) entram com a F1.7.
# =============================================================================

import contextlib  # noqa: F401
import io  # noqa: F401
import math  # noqa: F401
import os  # noqa: F401
import unittest

import numpy as np  # noqa: F401

from ptoo import constraints as K  # noqa: F401
from ptoo import diag  # noqa: F401
from ptoo import contour as C  # noqa: F401
from ptoo import geom as G  # noqa: F401
from ptoo import imageio as IO  # noqa: F401
from ptoo import maskops as M  # noqa: F401
from ptoo import rectify as R  # noqa: F401
from ptoo import segment_photo as SP  # noqa: F401
from ptoo import segment_trace as ST  # noqa: F401
from ptoo import svg as SV  # noqa: F401
from ptoo import target as CT  # noqa: F401
from ptoo.fit import anchored as F  # noqa: F401
from ptoo.fit import anchors as FA  # noqa: F401
from ptoo.fit import contained as FC  # noqa: F401
from ptoo.fit import primitives as FP  # noqa: F401
from ptoo.fit import shapes as FS  # noqa: F401
from ptoo.fit import symmetry as FY  # noqa: F401
from tests.scenes import aruco_scene as _aruco_scene  # noqa: F401
from tests.shapes import rectangle, regular_polygon  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THERMPRO_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro.jpg")
THERMPRO_TRACED_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro_traced.jpg")


def _line_cubic(a, b):
    """Cúbica DEGENERADA na corda a→b (mesmo formato que o editor exporta p/ um
    trecho marcado como reta)."""
    return ((float(a[0]), float(a[1])),
            (a[0] + (b[0] - a[0]) / 3.0, a[1] + (b[1] - a[1]) / 3.0),
            (a[0] + 2.0 * (b[0] - a[0]) / 3.0, a[1] + 2.0 * (b[1] - a[1]) / 3.0),
            (float(b[0]), float(b[1])))


class TestManualAdjust(unittest.TestCase):
    """Ajuste manual PERSISTENTE (sidecar `<foto>.adjust.json`): o pan/rotate feito no
    editor (--edit) é salvo ao Finalize e REAPLICADO em toda execução da CLI sobre a
    mesma foto — roundtrip do sidecar, remoção quando zerado, a matriz de giro
    (fonte única com a view do editor) e o replay do pan no pipeline real."""

    def test_rot_affine_matches_node_rotation(self):
        # A matriz pixel→pixel do giro tem de reproduzir EXATAMENTE a rotação dos nós
        # em mm (Y p/ cima) que o editor aplica: mm→px → M → px→mm == R(φ) em torno do
        # centro, com anisotropia mmpp_x ≠ mmpp_y incluída.
        mmpp_x, mmpp_y = 0.2, 0.25
        center, phi, pt = (10.0, -8.0), 12.0, (14.0, -3.0)
        M = K.adjust_rot_affine(phi, center, mmpp_x, mmpp_y)
        px = np.array([pt[0] / mmpp_x, -pt[1] / mmpp_y, 1.0])
        ox, oy = M @ px
        got = (ox * mmpp_x, -oy * mmpp_y)
        a = math.radians(phi)
        ca, sa = math.cos(a), math.sin(a)
        want = (center[0] + (pt[0] - center[0]) * ca - (pt[1] - center[1]) * sa,
                center[1] + (pt[0] - center[0]) * sa + (pt[1] - center[1]) * ca)
        self.assertAlmostEqual(got[0], want[0], places=9)
        self.assertAlmostEqual(got[1], want[1], places=9)

    def test_rot_affine_zero_is_identity(self):
        M = K.adjust_rot_affine(0.0, (5.0, -5.0), 0.2, 0.2)
        want = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        self.assertTrue(np.allclose(M, want, atol=1e-12))


class TestPins(unittest.TestCase):
    """Pontos FIXOS do contorno (pins, v0.15): nós que o usuário reposicionou no
    --edit são salvos no sidecar e REAPLICADOS em toda execução — apply_pins deforma
    a silhueta extraída p/ passar EXATAMENTE por cada pin, com decaimento cos² ao
    longo do arco (PIN_FALLOFF_MM). É o canal p/ o usuário corrigir a segmentação
    (ex.: sombra que inflou a borda) de forma persistente."""

    @staticmethod
    def _square(step=0.1, side=10.0):
        # perímetro CCW denso do quadrado (0,0)-(side,-side) — Y p/ cima, quadrante
        # y ≤ 0, como a silhueta real (extract_outline: y = -py·mmpp)
        pts = []
        n = int(round(side / step))
        for i in range(n):                       # base: (0,-side) → (side,-side)
            pts.append((i * step, -side))
        for i in range(n):                       # direita: sobe
            pts.append((side, -side + i * step))
        for i in range(n):                       # topo: volta
            pts.append((side - i * step, 0.0))
        for i in range(n):                       # esquerda: desce
            pts.append((0.0, -i * step))
        return pts

    def test_empty_pins_is_noop_copy(self):
        sil = self._square()
        out = K.apply_pins(sil, [])
        self.assertEqual(out, sil)
        self.assertIsNot(out, sil)

    def test_pin_hits_exactly_and_decays_along_arc(self):
        sil = self._square()
        # pin: meio da base (5,−10) puxado 1 mm p/ DENTRO (sombra corrigida)
        j = min(range(len(sil)), key=lambda i: (sil[i][0] - 5.0) ** 2
                + (sil[i][1] + 10.0) ** 2)
        pin = (sil[j][0], sil[j][1] + 1.0)
        out = K.apply_pins(sil, [pin], falloff_mm=6.0)
        self.assertEqual(len(out), len(sil))
        # o vértice mais próximo vai EXATAMENTE ao pin (w=1 no centro da janela)
        self.assertAlmostEqual(out[j][0], pin[0], places=9)
        self.assertAlmostEqual(out[j][1], pin[1], places=9)
        # a 3 mm de arco (metade da janela) o peso cos² vale 0.5
        k = j + 30                               # 30 passos de 0.1 mm pela base
        d = math.hypot(out[k][0] - sil[k][0], out[k][1] - sil[k][1])
        self.assertAlmostEqual(d, 0.5, places=6)
        # além da janela (≥ 6 mm de arco) nada se move
        far = (j + len(sil) // 2) % len(sil)
        self.assertEqual(out[far], sil[far])

    def test_two_pins_apply_both(self):
        sil = self._square()
        j0 = min(range(len(sil)), key=lambda i: (sil[i][0] - 5.0) ** 2
                 + (sil[i][1] + 10.0) ** 2)      # meio da base
        j1 = min(range(len(sil)), key=lambda i: (sil[i][0] - 5.0) ** 2
                 + sil[i][1] ** 2)               # meio do topo (lado oposto)
        pins = [(sil[j0][0], sil[j0][1] + 0.8), (sil[j1][0], sil[j1][1] - 0.6)]
        out = K.apply_pins(sil, pins, falloff_mm=4.0)
        self.assertAlmostEqual(out[j0][1], pins[0][1], places=9)
        self.assertAlmostEqual(out[j1][1], pins[1][1], places=9)


class TestLonePinsOnOutput(unittest.TestCase):
    """F7.3: o ajuste não conhece pins — um pin SOLTO (não é ponta de segmento fixo) só
    deformava a silhueta e a curva emitida passava a 0,1–1,3 mm dele, sem nó ali.
    `emit_lone_pins` corta a curva no ponto mais próximo e encaixa o nó EXATO no pin
    (ou encaixa o nó vizinho, se ele está a ≤ LONE_PIN_NODE_MM)."""

    SQ = [_line_cubic((0, -10), (10, -10)), _line_cubic((10, -10), (10, 0)),
          _line_cubic((10, 0), (0, 0)), _line_cubic((0, 0), (0, -10))]

    def test_pin_mid_segment_splits_it_with_a_node_exactly_on_the_pin(self):
        out = K.emit_lone_pins(self.SQ, [(5.0, -10.3)], [])
        self.assertEqual(len(out), 5)
        self.assertEqual(out[0][3], (5.0, -10.3))
        self.assertEqual(out[1][0], (5.0, -10.3))
        self.assertEqual((out[0][0], out[1][3]), (self.SQ[0][0], self.SQ[0][3]))
        self.assertEqual(out[2:], self.SQ[1:])

    def test_pin_next_to_a_node_moves_that_node(self):
        out = K.emit_lone_pins(self.SQ, [(10.2, -9.8)], [])
        self.assertEqual(len(out), 4)
        self.assertEqual((out[0][3], out[1][0]), ((10.2, -9.8), (10.2, -9.8)))
        # a ponta da emenda (a cúbica 3 → 0, nó compartilhado no fim da lista)
        out = K.emit_lone_pins(self.SQ, [(0.1, -10.1)], [])
        self.assertEqual((out[3][3], out[0][0]), ((0.1, -10.1), (0.1, -10.1)))

    def test_pins_already_on_nodes_and_segment_ends_are_left_alone(self):
        self.assertEqual(K.emit_lone_pins(self.SQ, [(10.0, 0.0)], []), self.SQ)
        seg = {"a": (5.0, -10.3), "b": (10.0, -10.0), "line": True,
               "cubic": _line_cubic((5.0, -10.3), (10.0, -10.0))}
        self.assertEqual(K.emit_lone_pins(self.SQ, [(5.0, -10.3)], [seg]), self.SQ)
        self.assertEqual(K.emit_lone_pins([], [(1.0, 1.0)], []), [])


class TestFixedSegments(unittest.TestCase):
    """Segmentos FIXOS (v0.18): trecho do contorno com as DUAS pontas pinned é salvo
    no sidecar (geometria exata + flag de reta) e REAPLICADO em toda execução —
    apply_segments costura a geometria salva na silhueta e splice_fixed_cubics
    emite as cúbicas salvas LITERALMENTE na saída (o algoritmo não adiciona nós
    nem deforma o trecho protegido)."""

    @staticmethod
    def _bumped_square(step=0.1, side=10.0, x0=4.0, x1=6.0, depth=2.0):
        # quadrado CCW denso (Y p/ cima, y ≤ 0) com um CALOMBO p/ fora na base
        # entre x0 e x1 (sombra que inflou a borda) — o alvo do segmento fixo.
        pts = []
        n = int(round(side / step))
        for i in range(n):                       # base: (0,-side) → (side,-side)
            x = i * step
            y = -side - (depth if x0 < x < x1 else 0.0)
            pts.append((x, y))
        for i in range(n):                       # direita: sobe
            pts.append((side, -side + i * step))
        for i in range(n):                       # topo: volta
            pts.append((side - i * step, 0.0))
        for i in range(n):                       # esquerda: desce
            pts.append((0.0, -i * step))
        return pts

    def test_apply_segments_replaces_bumped_arc(self):
        sil = self._bumped_square()
        a, b = (2.0, -10.0), (8.0, -10.0)        # pontas FORA do calombo (já na sil)
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = K.apply_segments(sil, [seg])
        self.assertIn(a, out)                    # pontas EXATAS na silhueta nova
        self.assertIn(b, out)
        # o arco entre a e b virou a corda salva (calombo removido)…
        ia, ib = out.index(a), out.index(b)
        n = len(out)
        def arc(i0, i1):
            pts, k = [out[i0]], i0
            while k != i1:
                k = (k + 1) % n
                pts.append(out[k])
            return pts
        devs = [max(G._dist_point_seg(p, a, b) for p in cand)
                for cand in (arc(ia, ib), arc(ib, ia))]
        self.assertLess(min(devs), 1e-6)
        # …e o lado oposto (topo) ficou INTACTO
        self.assertIn((5.0, 0.0), out)

    def test_apply_segments_handles_cw_silhouette(self):
        # A escolha do arco é por MENOR DESVIO à geometria salva — funciona com a
        # silhueta em qualquer orientação (CW inclusive).
        sil = list(reversed(self._bumped_square()))
        a, b = (2.0, -10.0), (8.0, -10.0)
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = K.apply_segments(sil, [seg])
        self.assertIn(a, out)
        self.assertIn(b, out)
        base_pts = [p for p in out if abs(p[1] + 10.0) < 1e-9 and 2.0 <= p[0] <= 8.0]
        self.assertGreater(len(base_pts), 2)     # a corda está lá…
        self.assertFalse(any(p[1] < -10.0 - 1e-9 for p in out))   # …e o calombo saiu

    def test_apply_segments_far_segment_is_skipped(self):
        # Costura recusada (desvio > SEG_SPLICE_DEV_MM): avisa e devolve a silhueta
        # intacta (fallback = comportamento v0.17, só pins).
        sil = self._bumped_square()
        a, b = (200.0, -200.0), (260.0, -200.0)  # longe de tudo
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        with diag.collect() as notes:
            out = K.apply_segments(sil, [seg])
        self.assertEqual(out, sil)
        self.assertTrue(notes and all(n.code.startswith("fixed_segment_") for n in notes))


if __name__ == "__main__":
    unittest.main()
