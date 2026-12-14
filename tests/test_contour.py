#!/usr/bin/env python3
# =============================================================================
# test_contour.py — contorno em mm, raio mínimo e métricas (coverage/aspereza)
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



class TestSimplifyAndSmooth(unittest.TestCase):
    def test_enforce_min_radius(self):
        sq = G.resample_uniform(rectangle(40, 40), step=1.0, closed=True)
        r_min = 3.0
        out = C.enforce_min_radius(sq, r_min=r_min, closed=True)
        # tolerância: a discretização do arco deixa o raio osculador ~r_min
        self.assertGreaterEqual(G.min_corner_radius(out), r_min * 0.8)


class TestFitAndSmoothness(unittest.TestCase):
    def test_coverage_full_when_contained(self):
        outer = rectangle(20, 20)
        inner = rectangle(10, 10)
        self.assertAlmostEqual(C.coverage(outer, inner), 1.0, places=2)

    def test_coverage_partial_when_poking_out(self):
        outer = rectangle(20, 20)
        inner = rectangle(30, 4)  # transborda nas laterais
        self.assertLess(C.coverage(outer, inner), 0.8)

    def test_roughness_zero_for_smooth_circle(self):
        circ = regular_polygon(360, 20)
        self.assertLess(C.boundary_roughness(circ, win_mm=2.0), 0.05)

    def test_roughness_high_for_jagged(self):
        # Dente-de-serra sobre um círculo: aspereza deve ser claramente alta.
        jag = []
        for k in range(360):
            r = 20 + (0.8 if k % 2 else -0.8)
            ang = 2 * math.pi * k / 360
            jag.append((r * math.cos(ang), r * math.sin(ang)))
        self.assertGreater(C.boundary_roughness(jag, win_mm=2.0), 0.3)


class TestCoverageTolerance(unittest.TestCase):
    """v0.6: `coverage(..., tol_mm=)` mede o contém com tolerância de PROFUNDIDADE —
    penetração rasa (≤ tol, a serrilha de ruído da referência CRUA) não conta; um corte
    profundo (feature real perdida, ex.: o gancho da trena) continua furando o gate."""

    def test_shallow_sliver_forgiven(self):
        inner = rectangle(20, 20)
        outer = rectangle(19.75, 20, cx=-0.125)     # corta 0.25 mm na borda direita
        self.assertLess(C.coverage(outer, inner, ppm=16.0), 0.995)
        self.assertGreaterEqual(C.coverage(outer, inner, ppm=16.0, tol_mm=0.3), 0.9999)

    def test_deep_cut_still_flagged(self):
        inner = rectangle(20, 20)
        outer = rectangle(16, 20, cx=-2.0)          # corta 2 mm — feature perdida
        self.assertLess(C.coverage(outer, inner, ppm=16.0, tol_mm=0.3), 0.99)

    def test_default_tol_zero_unchanged(self):
        inner = rectangle(20, 20)
        outer = rectangle(19.75, 20, cx=-0.125)
        self.assertAlmostEqual(C.coverage(outer, inner, ppm=16.0),
                               C.coverage(outer, inner, ppm=16.0, tol_mm=0.0), places=9)


class TestMaxCut(unittest.TestCase):
    """F8.1: `max_cut` = profundidade (mm) do ponto da peça mais fundo FORA do pocket, e onde.
    O `coverage` é fração de área: um degrau de 0,4 × 10 mm cortado mal o move (thermpro:
    0,9999). A profundidade é o que diz se a peça entra."""

    def test_contained_part_has_no_cut(self):
        depth, at = C.max_cut(rectangle(20, 20), rectangle(10, 10))
        self.assertLess(depth, 0.1)

    def test_shallow_long_cut_is_measured_by_depth(self):
        inner = rectangle(20, 20)
        outer = rectangle(19.6, 20, cx=-0.2)        # corta 0,4 mm em toda a borda direita
        self.assertGreater(C.coverage(outer, inner, tol_mm=C.CONTAIN_TOL_MM), 0.99)
        depth, (x, _y) = C.max_cut(outer, inner)
        self.assertAlmostEqual(depth, 0.4, delta=0.1)
        self.assertGreater(x, 9.0)                   # o corte é na borda direita (x = +10)

    def test_bump_cut_is_found_where_it_is(self):
        # Peça = quadrado + um degrau de 1 × 8 mm à esquerda; pocket = só o quadrado.
        part = [(-10, -10), (10, -10), (10, 10), (-10, 10), (-10, 4), (-11, 4), (-11, -4),
                (-10, -4)]
        depth, (x, y) = C.max_cut(rectangle(20, 20), part)
        self.assertAlmostEqual(depth, 1.0, delta=0.1)
        self.assertLess(x, -10.5)
        self.assertLess(abs(y), 4.5)

    def test_one_pixel_spike_is_noise(self):
        # Espinho de 0,2 mm de largura e 1 mm para fora: ruído da segmentação crua.
        part = [(-10, -10), (10, -10), (10, -0.1), (11, -0.1), (11, 0.1), (10, 0.1), (10, 10),
                (-10, 10)]
        depth, _at = C.max_cut(rectangle(20, 20), part)
        self.assertLess(depth, 0.15)


if __name__ == "__main__":
    unittest.main()
