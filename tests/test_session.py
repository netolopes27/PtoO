#!/usr/bin/env python3
# =============================================================================
# test_session.py — a API única (session.py) e o adaptador `ptoo run` (F1.9)
# -----------------------------------------------------------------------------
# A sessão é testada sobre uma cena sintética (retificação simulada, rápida); a
# CLI roda de verdade sobre a foto do thermpro com a receita do golden.
# =============================================================================

import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np

from ptoo import pipeline as PL
from ptoo.imageio import write_image
from ptoo.session import Session, SessionError
from ptoo.svg import _svg_from_cubics
from tests.test_cli import run_cli
from tests.test_pipeline import THERMPRO_JPG, fake_rectify, synthetic_rect_scene

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
FAST = {"smooth_mm": 2.0, "min_dist_mm": 6.0}


class SessionCase(unittest.TestCase):
    """Sessão aberta sobre a cena sintética, já rodada com parâmetros rápidos."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.img = os.path.join(self.tmp, "peça.png")      # acento: I/O unicode-safe
        self.rect = synthetic_rect_scene()
        write_image(self.img, self.rect)
        self.patch = fake_rectify(self.rect)
        self.patch.start()
        self.s = Session()
        self.s.open(self.img)
        self.st = self.s.run(FAST)

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assertError(self, code, fn, *a, **kw):
        with self.assertRaises(SessionError) as cm:
            fn(*a, **kw)
        self.assertEqual(cm.exception.code, code)
        self.assertNotRegex(cm.exception.message, "[ãõçáéíóúâêôà]")   # D3: inglês
        return cm.exception


class TestOpenAndRun(SessionCase):
    def test_open_reports_image(self):
        info = Session().open(self.img)
        self.assertEqual(info["name"], "peça")
        self.assertEqual(info["size_px"], [400, 400])

    def test_open_bytes(self):
        with open(self.img, "rb") as fh:
            data = fh.read()
        s = Session()
        info = s.open_bytes(data, name="upload.png")
        self.assertEqual((info["name"], info["image"]), ("upload", None))
        self.assertIsNone(s.default_svg_path())
        st = s.run(FAST)
        self.assertEqual(st["cubics"], self.st["cubics"])
        self.assertError("bad_image", Session().open_bytes, b"not an image", "x.png")
        self.assertTrue(self.s.default_svg_path().endswith("peça.svg"))

    def test_state_has_what_the_app_draws(self):
        self.assertEqual(self.st["rectified_size_px"], [400, 400])
        self.assertGreater(len(self.st["silhouette"]), 8)
        self.assertEqual(len(self.st["silhouette"][0]), 2)

    def test_errors_have_stable_codes(self):
        self.assertError("image_not_found", Session().open, os.path.join(self.tmp, "x.jpg"))
        self.assertError("no_image", Session().run)
        s = Session()
        s.open(self.img)
        self.assertError("not_run", s.edit, {"op": "move", "i": 0, "xy": [0, 0]})
        self.assertError("not_run", s.svg)
        self.assertError("bad_params", self.s.run, {"min_dist_mm": -1})
        self.assertError("bad_params", self.s.run, {"clearance": 1})

    def test_grid_not_found(self):
        self.patch.stop()
        try:
            s = Session()
            s.open(self.img)                  # sem marcadores: retificação real falha
            self.assertError("grid_not_found", s.run)
        finally:
            self.patch.start()

    def test_state_is_json(self):
        doc = json.loads(json.dumps(self.st))
        self.assertFalse(doc["edited"])
        self.assertEqual(doc["params"]["min_dist_mm"], 6.0)
        self.assertEqual(len(doc["cubics"]), doc["metrics"]["beziers"])
        self.assertEqual(doc["metrics"]["mode"], "pocket")

    def test_images_are_png(self):
        self.assertTrue(self.s.rectified_png().startswith(PNG_MAGIC))
        self.assertTrue(self.s.overlay_png().startswith(PNG_MAGIC))

    def test_sessions_are_independent(self):
        other = Session()
        other.open(self.img)
        other.run({"min_dist_mm": 3.0, "smooth_mm": 2.0})
        self.assertEqual(self.s.state()["params"]["min_dist_mm"], 6.0)
        self.assertIsNot(other._pipeline, self.s._pipeline)


class TestEdit(SessionCase):
    def test_move_pins_node_and_retraces_through_it(self):
        xy = [self.st["cubics"][0][0][0] + 1.0, self.st["cubics"][0][0][1] - 0.5]
        st = self.s.edit({"op": "move", "i": 0, "xy": xy})
        self.assertTrue(st["edited"])
        self.assertTrue(st["metrics"]["edited"])
        self.assertEqual(st["pinned"], [0])
        self.assertAlmostEqual(st["cubics"][0][0][0], xy[0])
        self.assertAlmostEqual(st["cubics"][0][0][1], xy[1])
        self.assertAlmostEqual(st["cubics"][-1][3][0], xy[0])     # fechado

    def test_svg_is_exactly_the_current_curve(self):
        self.s.edit({"op": "move", "i": 1, "xy": [10.0, -10.0]})
        self.assertEqual(self.s.svg("x"), _svg_from_cubics(self.s.cubics, "x"))
        out = os.path.join(self.tmp, "sub", "out.svg")
        info = self.s.save_svg(out, name="x")
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.s.svg("x"))
        self.assertEqual(info["beziers"], len(self.s.cubics))

    def test_insert_delete_and_min_nodes(self):
        n = len(self.st["cubics"])
        a, b = self.st["cubics"][0][0], self.st["cubics"][0][3]
        mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
        st = self.s.edit({"op": "insert", "segment": 0, "xy": mid})
        self.assertEqual(len(st["nodes"]), n + 1)
        st = self.s.edit({"op": "delete", "i": 1})
        self.assertEqual(len(st["nodes"]), n)
        while len(self.s.state()["nodes"]) > 3:
            self.s.edit({"op": "delete", "i": 0})
        self.assertError("min_nodes", self.s.edit, {"op": "delete", "i": 0})

    def test_straighten_and_toggle_pin(self):
        st = self.s.edit({"op": "straighten", "i": 0, "j": 1})
        self.assertEqual(len(st["lines"]), 1)
        st = self.s.edit({"op": "toggle_pin", "i": 2})
        self.assertIn(2, st["pinned"])
        st = self.s.edit({"op": "toggle_pin", "i": 2})
        self.assertNotIn(2, st["pinned"])
        self.assertError("bad_request", self.s.edit, {"op": "straighten", "i": 0, "j": 0})

    def test_bad_ops(self):
        self.assertError("bad_request", self.s.edit, {"op": "explode"})
        self.assertError("bad_request", self.s.edit, "move")
        self.assertError("bad_request", self.s.edit, {"op": "move", "i": 999, "xy": [0, 0]})
        self.assertError("bad_request", self.s.edit, {"op": "move", "i": 0, "xy": "here"})
        self.assertError("bad_request", self.s.edit, {"op": "align", "sel": [0, 1],
                                                      "axis": "diagonal"})

    def test_reset_returns_to_the_fit(self):
        self.s.edit({"op": "move", "i": 0, "xy": [1.0, -1.0]})
        st = self.s.edit({"op": "reset"})
        self.assertFalse(st["edited"])
        self.assertEqual(st["cubics"], self.st["cubics"])

    def test_run_discards_free_edits(self):
        self.s.edit({"op": "move", "i": 0, "xy": [1.0, -1.0]})
        st = self.s.run(FAST)
        self.assertFalse(st["edited"])
        self.assertEqual(st["cubics"], self.st["cubics"])

    def test_constraints_feed_back_into_run(self):
        # Nó movido vira pin; reajustar com as restrições faz a silhueta passar por ele.
        sil = self.s.result.silhouette
        far = max(sil, key=lambda q: q[0])
        pin = [far[0] + 0.8, far[1]]
        i = min(range(len(self.st["cubics"])),
                key=lambda k: np.hypot(self.st["cubics"][k][0][0] - pin[0],
                                       self.st["cubics"][k][0][1] - pin[1]))
        self.s.edit({"op": "move", "i": i, "xy": pin})
        edits = self.s.constraints()
        self.assertEqual(edits["pins"], [pin])
        json.dumps(edits)
        self.s.run(FAST, edits)
        self.assertIn(tuple(pin), self.s.result.silhouette)
        self.assertEqual(self.s.state()["edits"]["pins"], [pin])

    def test_edited_metrics_measure_the_edited_curve(self):
        before = self.st["metrics"]["contain"]
        c = self.st["cubics"]
        cx = sum(b[0][0] for b in c) / len(c)
        cy = sum(b[0][1] for b in c) / len(c)
        st = self.s.edit({"op": "move", "i": 0, "xy": [cx, cy]})   # puxa um nó p/ dentro
        self.assertLess(st["metrics"]["contain"], before)
        self.assertIn("pocket_undercontained", [n["code"] for n in st["notices"]])


@unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
class TestRunCli(unittest.TestCase):
    RECIPE = ["--shadow", "remove", "--smooth-mm", "2.5", "--pocket-eps", "0",
              "--mask-smooth-mm", "2", "--min-dist", "4", "--symmetry", "vertical"]

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.img = os.path.join(self.tmp, "thermpro.jpg")
        shutil.copy(THERMPRO_JPG, self.img)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_writes_svg_and_overlay_and_prints_metrics(self):
        code, out, err = run_cli(["run", self.img] + self.RECIPE)
        self.assertEqual(code, 0, err)
        svg = os.path.join(self.tmp, "thermpro.svg")
        self.assertTrue(os.path.exists(svg))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "_overlay_thermpro.png")))
        line = out.strip().splitlines()[-1]
        self.assertRegex(line, r"POCKET \d+ beziers \| obj [\d.]+x[\d.]+ \| pocket "
                               r"[\d.]+x[\d.]+ \(clearance [+-][\d.]+/[+-][\d.]+\) \| "
                               r"contains [\d.]+ \| firm \d+%")
        with open(svg, encoding="utf-8") as fh:
            w = float(re.search(r'width="([\d.]+)mm"', fh.read()).group(1))
        pw = float(re.search(r"pocket ([\d.]+)x", line).group(1))
        self.assertAlmostEqual(w, pw, delta=0.01)

    def test_json_output_and_no_overlay(self):
        out_svg = os.path.join(self.tmp, "o", "x.svg")
        code, out, err = run_cli(["run", self.img, "--out", out_svg, "--no-overlay",
                                  "--json", "--min-dist", "6"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["svg"], out_svg)
        self.assertIsNone(doc["overlay"])
        self.assertEqual(doc["params"]["min_dist_mm"], 6.0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "o", "_overlay_x.png")))

    def test_exit_codes(self):
        code, _, err = run_cli(["run", os.path.join(self.tmp, "missing.jpg")])
        self.assertEqual(code, 2)
        self.assertIn("ERROR: cannot read image", err)
        code, _, err = run_cli(["run", self.img, "--min-dist", "-1"])
        self.assertEqual(code, 2)
        blank = os.path.join(self.tmp, "blank.png")
        write_image(blank, np.full((300, 400, 3), 255, np.uint8))
        code, _, err = run_cli(["run", blank])
        self.assertEqual(code, 3)
        self.assertIn("ERROR:", err)

    def test_empty_outline_exits_4(self):
        with mock.patch.object(PL, "fit_closed_beziers_anchored", return_value=([], {"shape": None})):
            code, _, err = run_cli(["run", self.img, "--min-dist", "7"])
        self.assertEqual(code, 4)
        self.assertIn("nothing written", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "thermpro.svg")))


if __name__ == "__main__":
    unittest.main()
