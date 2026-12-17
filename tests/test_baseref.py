#!/usr/bin/env python3
# =============================================================================
# test_baseref.py — F8.7: a folha A4 e o anel-guia como réguas da foto
# -----------------------------------------------------------------------------
# A homografia dos marcadores erra a escala da peça de dois jeitos que a foto
# real do medidor de raios mostrou: a impressora encolhe a base (~0,4 %) e a
# periferia da folha levanta (o miolo fica ~0,7 % mais longe da câmera que os
# marcadores). As bordas da folha A4 (297 × 210) dão a escala da impressora; o
# anel-guia impresso (r 68) dá a escala local do miolo. Cenas sintéticas de
# câmera pinhole sobre uma mesa cinza.
# =============================================================================

import unittest

import cv2
import numpy as np

from ptoo import baseref as B, rectify as R, target as CT
from tests.scenes import camera_scene

LAYOUT = CT.default_layout()
F_PX, HEIGHT = 2000.0, 400.0          # 5 px/mm: a folha inteira cabe em 2400 × 1800


def _scene(**kw):
    kw.setdefault("nadir_mm", (148.5, 105.0))
    return camera_scene(LAYOUT, F_PX, HEIGHT, kw.pop("nadir_mm"), **kw)


def _object_mm(r):
    """(lado maior, lado menor) em mm do retângulo escuro no miolo retificado."""
    gray = cv2.cvtColor(r["rect"], cv2.COLOR_BGR2GRAY)
    m = (gray < 150).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    cs, _ = cv2.findContours((lab == i).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    (_c, (w, h), _a) = cv2.minAreaRect(max(cs, key=len))
    # o polígono passa pelo centro dos pixels da borda: +1 px no lado
    return tuple(sorted(((w + 1) * r["mmpp"], (h + 1) * r["mmpp"]), reverse=True))


class TestLayoutRing(unittest.TestCase):
    def test_the_ring_is_centred_on_the_white_area(self):
        x0, y0, x1, y1 = LAYOUT["inner_rect"]
        ring = LAYOUT["ring"]
        self.assertEqual((ring["cx"], ring["cy"]), ((x0 + x1) / 2, (y0 + y1) / 2))
        self.assertEqual(ring["r"], 68.0)      # o anel da base já impressa


class TestSheetScale(unittest.TestCase):
    """A folha A4 tem 297 × 210: medida nas unidades dos marcadores, dá a escala com que a
    impressora imprimiu a base, por eixo."""

    def test_the_sheet_gives_the_printer_scale_per_axis(self):
        img = _scene(print_scale=(0.995, 0.993))
        rep = R.rectify_photo(img)["base_refs"]
        self.assertAlmostEqual(rep["sheet"]["x_pct"], -0.5, delta=0.06)
        self.assertAlmostEqual(rep["sheet"]["y_pct"], -0.7, delta=0.06)

    def test_with_the_printer_scale_the_part_keeps_its_real_size(self):
        img = _scene(print_scale=0.993, obj_mm=(60.0, 30.0))
        L, W = _object_mm(R.rectify_photo(img))
        self.assertAlmostEqual(L, 60.0, delta=0.15)
        self.assertAlmostEqual(W, 30.0, delta=0.15)
        L0, _ = _object_mm(R.rectify_photo(img, base_refs="off"))
        self.assertAlmostEqual(L0, 60.0 / 0.993, delta=0.15)    # sem a folha: a impressão

    def test_no_sheet_edge_in_the_photo_no_sheet_scale(self):
        img = _scene(print_scale=0.993, table=(255, 255, 255))   # folha branca na mesa branca
        self.assertIsNone(R.rectify_photo(img)["base_refs"]["sheet"])

    def test_a_measured_base_span_wins_over_the_sheet(self):
        img = _scene(print_scale=0.993)
        span = R.base_span_nominal(LAYOUT) * 0.993
        r = R.rectify_photo(img, base_span_mm=span)
        self.assertIsNone(r["base_refs"]["sheet"])
        L, _ = _object_mm(r)
        self.assertAlmostEqual(L, 40.0, delta=0.15)


class TestRingScale(unittest.TestCase):
    """O anel-guia fica perto da peça: o miolo que a foto mostra menor que os marcadores (a
    periferia da folha levantou) volta ao tamanho real pela escala do anel."""

    def test_the_ring_restores_the_centre_scale(self):
        img = _scene(ring=True, center_scale=0.993, obj_mm=(60.0, 30.0))
        r = R.rectify_photo(img)
        ring = r["base_refs"]["ring"]
        self.assertIsNotNone(ring)
        self.assertLess(ring["rms_mm"], 0.1)
        for v in ring["scale_pct"]:
            self.assertAlmostEqual(v, -0.7, delta=0.08)
        L, W = _object_mm(r)
        self.assertAlmostEqual(L, 60.0, delta=0.15)
        self.assertAlmostEqual(W, 30.0, delta=0.15)

    def test_the_ring_and_the_sheet_compose(self):
        img = _scene(ring=True, print_scale=0.995, center_scale=0.993, obj_mm=(60.0, 30.0))
        L, W = _object_mm(R.rectify_photo(img))
        self.assertAlmostEqual(L, 60.0, delta=0.15)
        self.assertAlmostEqual(W, 30.0, delta=0.15)

    def test_a_part_over_most_of_the_ring_leaves_the_markers(self):
        img = _scene(ring=True, center_scale=0.993, obj_mm=(150.0, 120.0))
        r = R.rectify_photo(img)
        self.assertIsNone(r["base_refs"]["ring"])

    def test_off_is_the_marker_homography(self):
        img = _scene(ring=True, center_scale=0.993, obj_mm=(60.0, 30.0))
        r = R.rectify_photo(img, base_refs="off")
        self.assertIsNone(r["base_refs"])
        L, _ = _object_mm(r)
        L1, _ = _object_mm(R.rectify_photo(img))
        self.assertAlmostEqual(L / L1, 0.993, delta=0.0025)     # o miolo menor, como a foto


class TestConic(unittest.TestCase):
    def test_an_ellipse_maps_back_to_the_unit_circle(self):
        t = np.linspace(0, 2 * np.pi, 200, endpoint=False)
        a = np.radians(30)
        Rm = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
        pts = (Rm @ np.vstack([70 * np.cos(t), 66 * np.sin(t)])).T + [150, 100]
        S, c = B.ellipse_to_circle(pts)
        self.assertTrue(np.allclose(c, [150, 100], atol=1e-6))
        rad = np.linalg.norm((pts - c) @ S.T, axis=1)
        self.assertTrue(np.allclose(rad, 1.0, atol=1e-6))
        self.assertTrue(np.allclose(S, S.T))      # sem giro: só escala e cisalhamento


if __name__ == "__main__":
    unittest.main()
