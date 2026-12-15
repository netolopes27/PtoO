#!/usr/bin/env python3
# =============================================================================
# test_holes.py — furos de parafuso no pocket (design.md §Furos)
# -----------------------------------------------------------------------------
# Os furos são círculos [x, y, d] (mm, Y para cima, referencial da tela) que a sessão
# guarda à parte da curva: entram no desfazer, no projeto, no SVG (camada própria),
# na conferência e no MCP; acompanham a peça num giro e sobrevivem a um novo run.
# `snap` centra cada um no círculo que a foto mostra perto dele.
# =============================================================================

import os
import re
import shutil
import tempfile
import unittest

import cv2
import numpy as np

from ptoo import mcp_server as M
from ptoo.geom import bbox, flatten_beziers
from ptoo.imageio import decode_image, write_image
from ptoo.session import Session
from ptoo.svg import render_check_overlay
from tests.test_mcp import ToolCase, call
from tests.test_pipeline import fake_rectify, synthetic_rect_scene
from tests.test_session import FAST, SessionCase

HOLE = [25.0, -25.0, 3.4]                 # no meio da peça (x 15..35, y -10..-40)


def inside(cubics, xy):
    poly = np.asarray(flatten_beziers(cubics), np.float32).reshape(-1, 1, 2)
    return cv2.pointPolygonTest(poly, (float(xy[0]), float(xy[1])), True)


class TestSessionHoles(SessionCase):
    def holes(self, holes, **kw):
        return self.s.edit({"op": "holes", "holes": holes, **kw})

    def test_starts_without_holes(self):
        self.assertEqual(self.st["holes"], [])

    def test_set_replaces_the_list(self):
        st = self.holes([HOLE, [30.0, -35.0, 3.0]])
        self.assertEqual(st["holes"], [HOLE, [30.0, -35.0, 3.0]])
        st = self.holes([HOLE])
        self.assertEqual(st["holes"], [HOLE])
        self.assertFalse(st["edited"])            # a curva não mudou

    def test_undo_and_redo(self):
        self.holes([HOLE])
        self.s.edit({"op": "move", "i": 0, "xy": self.st["nodes"][0]})
        self.assertEqual(self.s.edit({"op": "undo"})["holes"], [HOLE])
        self.assertEqual(self.s.edit({"op": "undo"})["holes"], [])
        self.assertEqual(self.s.edit({"op": "redo"})["holes"], [HOLE])

    def test_bad_holes(self):
        for bad in ("x", [[1, 2]], [[1, 2, 0]], [[1, 2, -3]], [[1, 2, 60]],
                    [[1, float("nan"), 3]]):
            with self.subTest(holes=bad):
                self.assertError("bad_request", self.holes, bad)

    def test_hole_outside_the_pocket_warns(self):
        st = self.holes([[34.5, -25.0, 3.4]])     # a 0,5 mm da borda: o furo sai do pocket
        codes = [n["code"] for n in st["notices"]]
        self.assertIn("hole_outside_pocket", codes)
        self.assertNotIn("hole_outside_pocket",
                         [n["code"] for n in self.holes([HOLE])["notices"]])

    def test_survive_a_new_run_and_follow_the_part_when_turned(self):
        off = [30.0, -35.0, 3.0]                  # fora do centro do giro (25, −25)
        self.holes([off])
        st = self.s.run({**FAST, "smooth_mm": 1.0})
        self.assertEqual(st["holes"], [off])
        st = self.s.rotate(90)
        (x, y, d), = st["holes"]
        self.assertEqual(d, 3.0)
        self.assertAlmostEqual(x, 35.0, delta=0.5)         # girou junto com a peça
        self.assertAlmostEqual(y, -20.0, delta=0.5)
        self.assertGreater(inside(self.s.cubics, (x, y)), 4.0)
        st = self.s.rotate(0)
        for a, b in zip(st["holes"][0], off):
            self.assertAlmostEqual(a, b, places=3)

    def test_svg_has_a_holes_layer(self):
        self.holes([HOLE])
        text = self.s.svg("x")
        x0, y0, x1, y1 = bbox(flatten_beziers(self.s.cubics))
        m = re.search(r'<g id="holes"[^>]*>\s*<circle cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"',
                      text)
        self.assertIsNotNone(m, text)
        cx, cy, r = map(float, m.groups())
        self.assertAlmostEqual(cx, HOLE[0] - x0, places=2)
        self.assertAlmostEqual(cy, y1 - HOLE[1], places=2)
        self.assertAlmostEqual(r, 1.7, places=3)
        self.holes([])
        self.assertNotIn('id="holes"', self.s.svg("x"))

    def test_check_overlay_draws_the_holes(self):
        self.holes([HOLE])
        img = decode_image(self.s.check_overlay_png())
        r = self.s.result
        plain = render_check_overlay(r.rectified, r.mask, self.s.cubics, r.mm_per_px)
        self.assertGreater(int(np.abs(img.astype(int) - plain.astype(int)).sum()), 0)

    def test_project_keeps_them(self):
        self.holes([HOLE])
        info = self.s.save(os.path.join(self.tmp, "out.svg"))
        s2 = Session()
        st = s2.open_project(info["project"])
        self.assertEqual(st["holes"], [HOLE])
        self.assertEqual(s2.svg("x"), self.s.svg("x"))


class TestSnap(unittest.TestCase):
    """Na foto, um furo de Ø 2,75 mm (claro, sobre a peça escura) em (25, −25) mm."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        rect = synthetic_rect_scene()
        cv2.circle(rect, (200, 200), 11, (235, 235, 235), -1, cv2.LINE_AA)
        img = os.path.join(self.tmp, "furo.png")
        write_image(img, rect)
        self.patch = fake_rectify(rect)
        self.patch.start()
        self.s = Session()
        self.s.open(img)
        self.s.run(FAST)

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_snap_centers_on_the_circle_of_the_photo(self):
        st = self.s.edit({"op": "holes", "holes": [[25.9, -24.2, 3.4]], "snap": True})
        (x, y, d), = st["holes"]
        self.assertAlmostEqual(x, 25.0, delta=0.15)
        self.assertAlmostEqual(y, -25.0, delta=0.15)
        self.assertEqual(d, 3.4)                  # o diâmetro é o pedido, não o da foto

    def test_snap_only_the_listed_holes(self):
        st = self.s.edit({"op": "holes", "holes": [[25.9, -24.2, 3.4], [25.9, -24.2, 3.0]],
                          "snap": [1]})
        self.assertEqual(st["holes"][0], [25.9, -24.2, 3.4])
        self.assertAlmostEqual(st["holes"][1][0], 25.0, delta=0.15)
        for bad in ([2], [True], "yes", [-1]):
            with self.subTest(snap=bad), self.assertRaises(Exception) as cm:
                self.s.edit({"op": "holes", "holes": [[25.0, -25.0, 3.4]], "snap": bad})
            self.assertEqual(cm.exception.code, "bad_request")

    def test_snap_keeps_a_hole_with_no_circle_near(self):
        st = self.s.edit({"op": "holes", "holes": [[20.0, -35.0, 3.4]], "snap": True})
        self.assertEqual(st["holes"], [[20.0, -35.0, 3.4]])


class TestMcpHoles(ToolCase):
    def test_edit_holes_and_summary(self):
        self.open()
        err, (doc,), _ = call(self.s, "ptoo_edit", op="holes", holes=[HOLE])
        self.assertFalse(err, doc)
        self.assertEqual(doc["holes"], [HOLE])
        err, (doc,), _ = call(self.s, "ptoo_status")
        self.assertEqual(doc["holes"], [HOLE])

    def test_view_draws_them(self):
        self.open()
        _, _, (before,) = call(self.s, "ptoo_view")
        call(self.s, "ptoo_edit", op="holes", holes=[HOLE])
        _, _, (after,) = call(self.s, "ptoo_view")
        self.assertGreater(int(np.abs(after.astype(int) - before.astype(int)).sum()), 0)

    def test_no_holes_no_key(self):
        self.assertNotIn("holes", self.open())


if __name__ == "__main__":
    unittest.main()
