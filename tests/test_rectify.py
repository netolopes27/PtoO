#!/usr/bin/env python3
# =============================================================================
# test_rectify.py — nível B: retificação ArUco sobre cenas sintéticas
# -----------------------------------------------------------------------------
# Portado de TestRectifyAruco/TestScaleAndHomography da v1. O rectify deve
# devolver o miolo branco num canvas métrico de escala uniforme e abortar sem
# marcadores. Os testes de tamanho do objeto recuperado (que precisam da
# segmentação) entram com a F1.3.
# =============================================================================

import unittest

import cv2
import numpy as np

from ptoo import diag, geom, rectify as R, target as CT
from tests.scenes import aruco_scene


class TestHomography(unittest.TestCase):
    def test_homography_recovers_corners(self):
        src = [(0, 0), (100, 0), (100, 50), (0, 50)]
        dst = [(10, 5), (210, 8), (205, 110), (8, 95)]
        H = R.homography_from_corners(src, dst)
        got = geom.apply_homography(H, src)
        for (gx, gy), (dx, dy) in zip(got, dst):
            self.assertAlmostEqual(gx, dx, places=3)
            self.assertAlmostEqual(gy, dy, places=3)


class TestRectifyAruco(unittest.TestCase):
    def test_canvas_is_metric_and_uniform(self):
        layout = CT.default_layout()
        img = aruco_scene(layout)
        rect, mmpp_x, mmpp_y, conf = R.rectify(img)
        self.assertAlmostEqual(conf, 1.0, places=6)          # todos os marcadores
        self.assertAlmostEqual(mmpp_x, mmpp_y, places=9)     # escala uniforme
        self.assertAlmostEqual(mmpp_x, 1.0 / R.PX_PER_MM, places=9)
        x0, y0, x1, y1 = layout["inner_rect"]
        self.assertEqual(rect.shape[1], int(round((x1 - x0) * R.PX_PER_MM)))
        self.assertEqual(rect.shape[0], int(round((y1 - y0) * R.PX_PER_MM)))

    def test_aborts_without_markers(self):
        blank = np.full((400, 600, 3), 255, np.uint8)
        with self.assertRaises(R.GridDetectionError) as cm:
            R.rectify(blank)
        self.assertIn("ArUco markers detected", str(cm.exception))   # inglês (D3)

    def test_tilt_zero_when_flat_positive_when_warped(self):
        layout = CT.default_layout()

        def tilt(warp):
            gray = cv2.cvtColor(aruco_scene(layout, warp=warp), cv2.COLOR_BGR2GRAY)
            c, ids = R.detect_markers(gray, layout["dict"])
            ip, mp = R.aruco_correspondences(c, ids, layout)
            # Mesmo contrato do rectify: a homografia imagem→mm já resolvida é
            # INVERTIDA e passada (sem um segundo RANSAC dentro da estimativa).
            Hmat, _ = cv2.findHomography(ip, mp, cv2.RANSAC, 3.0)
            return R.estimate_tilt_deg(np.linalg.inv(Hmat), gray.shape)

        flat, warped = tilt(0.0), tilt(0.06)
        self.assertLess(flat, 3.0)                 # cena frontal ≈ nadir
        self.assertGreater(warped, flat + 3.0)     # keystone → inclinação aparente

    def test_flat_scene_emits_no_warning(self):
        with diag.collect() as notes:
            R.rectify(aruco_scene(CT.default_layout()))
        self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
