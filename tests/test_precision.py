#!/usr/bin/env python3
# =============================================================================
# test_precision.py — a precisão da foto e a folga que sai dela (precision.py)
# =============================================================================

import unittest

import cv2
import numpy as np

from ptoo import precision as P

PPMM = 8.0


def edge_scene(blur_px, size=400, r=120):
    """Disco escuro no papel, borda borrada por `blur_px` (sigma): `dist` e a máscara a 50 %."""
    img = np.zeros((size, size), np.float32)
    cv2.circle(img, (size // 2, size // 2), r, 100.0, -1, lineType=cv2.LINE_AA)
    if blur_px:
        img = cv2.GaussianBlur(img, (0, 0), blur_px)
    mask = (img >= 50.0).astype(np.uint8) * 255
    return mask, img


class TestEdgeRamp(unittest.TestCase):
    def test_a_softer_edge_is_a_wider_ramp(self):
        w1, cov1 = P.edge_ramp(*edge_scene(1.5), PPMM)
        w2, cov2 = P.edge_ramp(*edge_scene(4.0), PPMM)
        self.assertGreater(cov1, 0.95)
        self.assertGreater(cov2, 0.95)
        # gaussiana: do meio (50 %) a 25 % = 0,674 σ
        self.assertAlmostEqual(w1, 0.674 * 1.5 / PPMM, delta=0.04)
        self.assertAlmostEqual(w2, 0.674 * 4.0 / PPMM, delta=0.04)

    def test_without_contrast_there_is_no_ramp(self):
        mask, d = edge_scene(2.0)
        w, cov = P.edge_ramp(mask, d * 0.05, PPMM)          # 5 de contraste: abaixo de 12
        self.assertIsNone(w)
        self.assertLess(cov, P.EDGE_MIN_COVER)


class TestScale(unittest.TestCase):
    def test_what_the_sheet_and_the_ring_leave(self):
        ring = {"rms_mm": 0.05, "scale_pct": [-0.7, -0.6]}
        both = {"sheet": {"x_pct": -0.3, "y_pct": -0.5}, "ring": ring}
        self.assertAlmostEqual(P.scale_pct(both, 0.0), 0.1)
        self.assertAlmostEqual(P.scale_pct({"sheet": {"x_pct": -0.3}, "ring": ring}, 0.0),
                               P.SHEET_ONE_AXIS_PCT)
        self.assertAlmostEqual(P.scale_pct({"sheet": None, "ring": ring}, 0.0), P.PRINTER_PCT)
        self.assertAlmostEqual(P.scale_pct({"sheet": None, "ring": ring}, 120.0), 0.0)
        self.assertAlmostEqual(P.scale_pct(None, 120.0), P.LIFT_PCT)    # só marcadores


class TestEstimate(unittest.TestCase):
    def test_the_terms_add_in_quadrature_and_round_up(self):
        mask, d = edge_scene(3.0)
        refs = {"sheet": {"x_pct": -0.3, "y_pct": -0.5}, "ring": {"rms_mm": 0.05}}
        e = P.estimate(mask, d, 1 / PPMM, refs)
        total = np.sqrt(e["edge_mm"] ** 2 + e["frame_mm"] ** 2 + e["scale_mm"] ** 2
                        + e["pixel_mm"] ** 2)
        self.assertGreaterEqual(e["clearance_mm"], total - 1e-3)
        self.assertLess(e["clearance_mm"], total + 0.011)
        self.assertEqual(e["frame_mm"], 0.05)
        self.assertAlmostEqual(e["scale_mm"], 0.001 * 120 / PPMM, delta=0.01)   # 0,1 % × raio

    def test_an_edge_without_contrast_takes_the_fallback(self):
        mask, d = edge_scene(2.0)
        e = P.estimate(mask, d * 0.05, 1 / PPMM, None, 120.0)
        self.assertEqual(e["edge_mm"], P.EDGE_FALLBACK_MM)

    def test_a_softer_photo_needs_more_clearance(self):
        a = P.estimate(*edge_scene(1.5), 1 / PPMM)
        b = P.estimate(*edge_scene(5.0), 1 / PPMM)
        self.assertGreater(b["clearance_mm"], a["clearance_mm"])


if __name__ == "__main__":
    unittest.main()
