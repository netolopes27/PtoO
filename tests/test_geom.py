#!/usr/bin/env python3
# =============================================================================
# test_geom.py — nível A: geometria pura (ptoo.geom), sem imagem
# -----------------------------------------------------------------------------
# Portado da suíte da v1 (test_photo_to_outline.py, classes do nível A) — só os
# testes cujas funções moram no geom. Os que dependem de funções do pipeline
# (enforce_min_radius, coverage, homography_from_corners, reparo global de
# auto-interseção) chegam junto com os módulos delas na F1.
# =============================================================================

import math
import unittest

import numpy as np

from ptoo import geom as G
from tests.shapes import rectangle, regular_polygon


class TestPolygonBasics(unittest.TestCase):
    def test_signed_area_ccw_positive(self):
        # Retângulo CCW → área com sinal positiva = +w*h.
        a = G.signed_area(rectangle(4, 2))
        self.assertAlmostEqual(a, 8.0, places=6)

    def test_signed_area_cw_negative(self):
        a = G.signed_area(list(reversed(rectangle(4, 2))))
        self.assertAlmostEqual(a, -8.0, places=6)

    def test_polygon_area_absolute(self):
        self.assertAlmostEqual(G.polygon_area(list(reversed(rectangle(4, 2)))), 8.0, places=6)

    def test_ensure_ccw(self):
        cw = list(reversed(rectangle(4, 2)))
        self.assertGreater(G.signed_area(G.ensure_ccw(cw)), 0)
        ccw = rectangle(4, 2)
        self.assertGreater(G.signed_area(G.ensure_ccw(ccw)), 0)

    def test_bbox_and_size(self):
        pts = rectangle(10, 4, cx=5, cy=-3)
        self.assertEqual(G.bbox(pts), (0.0, -5.0, 10.0, -1.0))
        w, h = G.size(pts)
        self.assertAlmostEqual(w, 10.0)
        self.assertAlmostEqual(h, 4.0)

    def test_is_closed_and_dedup(self):
        pts = rectangle(4, 2)
        self.assertFalse(G.is_closed(pts))
        closed = pts + [pts[0]]
        self.assertTrue(G.is_closed(closed))
        self.assertEqual(len(G.dedup_closing_point(closed)), len(pts))


class TestSimplifyAndSmooth(unittest.TestCase):
    def test_douglas_peucker_removes_colinear(self):
        # Pontos colineares extra devem sumir, preservando os cantos.
        pts = [(0, 0), (1, 0), (2, 0), (3, 0), (3, 3), (0, 3)]
        out = G.douglas_peucker(pts, eps=0.01)
        self.assertLess(len(out), len(pts))
        # bbox preservada
        self.assertEqual(G.bbox(out), G.bbox(pts))

    def test_chaikin_reduces_max_corner_sharpness(self):
        # Quadrado tem cantos de 90°; Chaikin deve abrir o ângulo mínimo.
        sq = rectangle(10, 10)
        before = min(G.corner_angles(sq, closed=True))
        after = min(G.corner_angles(G.chaikin(sq, iterations=3, closed=True), closed=True))
        self.assertGreater(after, before)

    def test_chaikin_keeps_polygon_closed_and_ccw(self):
        sq = G.ensure_ccw(rectangle(10, 10))
        out = G.chaikin(sq, iterations=2, closed=True)
        self.assertGreater(G.signed_area(out), 0)

    def test_corner_radii_small_at_sharp_corner(self):
        # Num quadrado os 4 cantos têm raio osculador pequeno; lados ~infinito.
        sq = G.resample_uniform(rectangle(20, 20), step=2.0, closed=True)
        self.assertLess(G.min_corner_radius(sq), 2.0)

    def test_resample_uniform_spacing(self):
        out = G.resample_uniform(rectangle(10, 10), step=1.0, closed=True)
        d = []
        for i in range(len(out)):
            x0, y0 = out[i]
            x1, y1 = out[(i + 1) % len(out)]
            d.append(math.hypot(x1 - x0, y1 - y0))
        self.assertLess(max(d), 1.5)


class TestBezierFit(unittest.TestCase):
    def test_fits_circle_with_few_curves(self):
        # Um círculo cabe em poucas cúbicas e o ajuste é fiel.
        circ = regular_polygon(120, 20)
        cub = G.fit_closed_beziers(circ, tol=0.1)
        self.assertLessEqual(len(cub), 12)
        flat = G.flatten_beziers(cub, seg=16)
        # erro radial pequeno
        errs = [abs(math.hypot(x, y) - 20) for (x, y) in flat]
        self.assertLess(max(errs), 0.3)

    def test_bezier_point_endpoints(self):
        bez = ((0, 0), (1, 2), (2, 2), (3, 0))
        self.assertEqual(G.bezier_point(bez, 0.0), (0, 0))
        self.assertEqual(G.bezier_point(bez, 1.0), (3, 0))

    def test_corner_detected_on_square(self):
        rp = G.resample_uniform(rectangle(40, 40), 0.5, closed=True)
        corners = G._corner_indices(rp, angle_thresh=40, win=3)
        self.assertEqual(len(corners), 4)


class TestScaleAndHomography(unittest.TestCase):
    def test_px_per_mm(self):
        self.assertAlmostEqual(G.px_per_mm(45.0, 10.0), 4.5, places=6)
        self.assertAlmostEqual(G.mm_per_px(45.0, 10.0), 10.0 / 45.0, places=6)

    def test_apply_homography_known_matrix(self):
        # Novo na v2 (o da v1 dependia de homography_from_corners, que vem na F1.2):
        # escala 2× + translação (3, -1) e uma projetiva pura conferida à mão.
        H = np.array([[2.0, 0.0, 3.0], [0.0, 2.0, -1.0], [0.0, 0.0, 1.0]])
        got = G.apply_homography(H, [(0, 0), (1, 2)])
        self.assertEqual([tuple(map(float, p)) for p in got], [(3.0, -1.0), (5.0, 3.0)])
        Hp = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.5, 0.0, 1.0]])
        (x, y), = G.apply_homography(Hp, [(2.0, 4.0)])
        self.assertAlmostEqual(x, 1.0)   # w = 0.5·2 + 1 = 2
        self.assertAlmostEqual(y, 2.0)


class TestSelfIntersectionGuard(unittest.TestCase):
    """Contorno SIMPLES (sem auto-sobreposição): um caminho fechado que se cruza tem
    dentro/fora ambíguo → pocket inválido para o boolean a jusante."""
    LOOP = ((0.0, 0.0), (6.0, 2.0), (-4.0, 2.0), (2.0, 0.0))   # handles cruzados → laço
    ARC = ((0.0, 0.0), (1.0, 2.0), (3.0, 2.0), (4.0, 0.0))     # arco simples

    def test_cubic_is_simple_detects_loop(self):
        self.assertFalse(G._cubic_is_simple(self.LOOP))
        self.assertTrue(G._cubic_is_simple(self.ARC))

    def test_cap_handles_removes_loop(self):
        # Limitar o handle a 0.40·corda já desfaz o laço do ajuste base.
        self.assertTrue(G._cubic_is_simple(G._cap_handles(self.LOOP)))

    def test_shrink_keeps_endpoints_and_tangent_direction(self):
        # Encurtar handles preserva pontas (p0,p3) e a DIREÇÃO da tangente (mantém G1).
        b = G._shrink_handles(self.ARC, 0.5)
        self.assertEqual((b[0], b[3]), (self.ARC[0], self.ARC[3]))
        v0 = (self.ARC[1][0] - self.ARC[0][0], self.ARC[1][1] - self.ARC[0][1])
        v1 = (b[1][0] - b[0][0], b[1][1] - b[0][1])
        self.assertAlmostEqual(v0[0] * v1[1] - v0[1] * v1[0], 0.0, places=9)  # colineares
        self.assertLess(math.hypot(*v1), math.hypot(*v0))                     # mais curto


if __name__ == "__main__":
    unittest.main()
