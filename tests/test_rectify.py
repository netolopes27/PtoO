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
from tests.scenes import aruco_scene, camera_scene, page_image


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
            return R.camera_pose(ip, mp, gray.shape)["tilt_deg"]     # focal no chute

        flat, warped = tilt(0.0), tilt(0.06)
        self.assertLess(flat, 3.0)                 # cena frontal ≈ nadir
        self.assertGreater(warped, flat + 3.0)     # keystone → inclinação aparente

    def test_flat_scene_emits_no_warning(self):
        with diag.collect() as notes:
            R.rectify(aruco_scene(CT.default_layout()))
        self.assertEqual(notes, [])


def _f35_for(f_px, size):
    """A focal equivalente 35 mm que dá `f_px` num quadro `size` (sensor 4:3, a convenção
    do rectify)."""
    return f_px * R.FULL_FRAME_DIAG_MM / (max(size) * 1.25)


class TestCameraPose(unittest.TestCase):
    """F8.3: a base + a focal do EXIF dão a pose da câmera — a altura H do centro óptico sobre
    o papel e o ponto sob ela (o nadir), no referencial da segmentação (mm, Y para cima)."""

    LAYOUT = CT.default_layout()

    def pose(self, img, camera):
        return R.rectify_photo(img, camera=camera)["camera"]

    def test_height_and_nadir_from_the_exif_focal(self):
        size = (2400, 1800)
        img = camera_scene(self.LAYOUT, 2600.0, 400.0, (148.5, 105.0), size=size)
        cam = self.pose(img, {"focal_35mm": _f35_for(2600.0, size), "frame_px": list(size)})
        self.assertEqual(cam["focal_from"], "exif")
        self.assertAlmostEqual(cam["height_mm"], 400.0, delta=4.0)
        x0, y0 = self.LAYOUT["inner_rect"][:2]
        self.assertAlmostEqual(cam["nadir_mm"][0], 148.5 - x0, delta=2.0)
        self.assertAlmostEqual(cam["nadir_mm"][1], -(105.0 - y0), delta=2.0)
        self.assertLess(cam["tilt_deg"], 0.5)

    def test_tilted_camera(self):
        size = (3200, 2400)
        img = camera_scene(self.LAYOUT, 2600.0, 400.0, (148.5, 105.0), tilt_deg=8.0, size=size)
        cam = self.pose(img, {"focal_35mm": _f35_for(2600.0, size), "frame_px": [2400, 3200]})
        self.assertEqual(cam["focal_from"], "exif")              # o quadro de pé também vale
        self.assertAlmostEqual(cam["tilt_deg"], 8.0, delta=0.5)
        self.assertAlmostEqual(cam["height_mm"], 400.0, delta=8.0)

    def test_cropped_or_unknown_photo_guesses_the_focal(self):
        size = (2400, 1800)
        img = camera_scene(self.LAYOUT, 2600.0, 400.0, (148.5, 105.0), size=size)
        for camera in (None, {"focal_35mm": 23.0, "frame_px": [4000, 1800]}):
            cam = self.pose(img, camera)
            self.assertEqual(cam["focal_from"], "guess")
            self.assertAlmostEqual(cam["focal_px"], 1.2 * 2400)
            self.assertAlmostEqual(cam["height_mm"], 400.0 * 1.2 * 2400 / 2600, delta=8.0)

    def test_tilt_warning_comes_from_the_pose(self):
        size = (3200, 2400)
        img = camera_scene(self.LAYOUT, 2600.0, 400.0, (148.5, 105.0), tilt_deg=8.0, size=size)
        with diag.collect() as notes:
            R.rectify_photo(img, camera={"focal_35mm": _f35_for(2600.0, size),
                                         "frame_px": list(size)})
        tilted = [n for n in notes if n.code == "photo_tilted"]
        self.assertEqual(len(tilted), 1)
        self.assertAlmostEqual(tilted[0].data["tilt_deg"], 8.0, delta=0.5)


class TestPrintedBaseScale(unittest.TestCase):
    """F8.3: a impressora pode encolher a folha (a do usuário: −0,5 %). O vão dos 5 primeiros
    marcadores da fileira de cima, medido no paquímetro (`base_span_mm`), corrige a escala."""

    LAYOUT = CT.default_layout()

    def object_width_mm(self, img, **kw):
        out = R.rectify_photo(img, **kw)
        red = cv2.inRange(out["rect"], (0, 0, 120), (90, 120, 255))
        xs = np.nonzero(red.any(axis=0))[0]
        return (xs.max() - xs.min() + 1) * out["mmpp"]

    def test_nominal_span_is_the_one_on_the_drawing(self):
        self.assertAlmostEqual(R.base_span_nominal(self.LAYOUT), 120.4, places=6)

    def test_measured_span_restores_the_real_size(self):
        img = page_image(self.LAYOUT, 8.0, print_scale=0.995, obj_mm=(60.0, 30.0))
        trust = self.object_width_mm(img)
        fixed = self.object_width_mm(img, base_span_mm=120.4 * 0.995)
        self.assertAlmostEqual(trust, 60.0 / 0.995, delta=0.15)       # 0,3 mm a mais
        self.assertAlmostEqual(fixed, 60.0, delta=0.15)

    def test_absurd_span_is_refused(self):
        img = page_image(self.LAYOUT, 6.0)
        for bad in (100.0, 140.0):
            with self.assertRaises(ValueError):
                R.rectify_photo(img, base_span_mm=bad)


if __name__ == "__main__":
    unittest.main()
