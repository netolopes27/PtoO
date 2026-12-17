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
from ptoo.geom import bbox
from ptoo.imageio import write_image
from ptoo.session import Session, SessionError
from ptoo.svg import _svg_from_cubics
from tests.test_cli import run_cli
from tests.test_pipeline import THERMPRO_JPG, fake_rectify, synthetic_rect_scene

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
FAST = {"method": "photo", "smooth_mm": 2.0, "min_dist_mm": 6.0}   # sem o modelo da IA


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

    def test_open_hands_the_exif_camera_to_the_pipeline(self):
        # F8.3: a focal do EXIF chega à retificação (a pose); a cena PNG não tem EXIF
        self.assertIsNone(self.s._pipeline.camera)
        self.assertIsNone(self.st["camera"])
        self.assertIsNone(self.st["parallax"])
        cam = {"focal_35mm": 23.0, "frame_px": [400, 400]}
        with mock.patch("ptoo.imageio.read_camera", return_value=cam), \
                mock.patch("ptoo.session.read_camera", return_value=cam):
            s = Session()
            s.open(self.img)
            self.assertEqual(s._pipeline.camera["focal_35mm"], 23.0)
            with open(self.img, "rb") as fh:
                s.open_bytes(fh.read(), name="upload.png")
            self.assertEqual(s._pipeline.camera["frame_px"], [400, 400])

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
        self.assertNotIn("mode", doc["metrics"])               # só existe o pocket

    def test_images_are_png(self):
        self.assertTrue(self.s.rectified_png().startswith(PNG_MAGIC))
        self.assertTrue(self.s.overlay_png().startswith(PNG_MAGIC))

    def test_sessions_are_independent(self):
        other = Session()
        other.open(self.img)
        other.run({"min_dist_mm": 3.0, "smooth_mm": 2.0})
        self.assertEqual(self.s.state()["params"]["min_dist_mm"], 6.0)
        self.assertIsNot(other._pipeline, self.s._pipeline)


class TestHeightPoints(SessionCase):
    """F8.4: os pontos de altura entram como o usuário os vê (após nível e giro) e são
    guardados no referencial da segmentação, como os cliques da IA."""

    def test_screen_points_are_stored_in_segmentation_coordinates(self):
        self.s.rotate(5.0)
        seg_pt = (35.0, -25.0)
        screen = self.s.result.segment_to_display_mm(seg_pt)
        st = self.s.set_height_points([[screen[0], screen[1], 7.5]])
        (stored,) = st["params"]["height_points"]
        np.testing.assert_allclose(stored[:2], seg_pt, atol=1e-3)
        self.assertEqual(stored[2], 7.5)
        np.testing.assert_allclose(st["height_points"][0][:2], screen, atol=1e-3)
        self.assertEqual(st["edits"]["rot_deg"], 5.0)
        self.assertEqual(st["params"]["method"], "photo")       # não troca o método
        st = self.s.set_height_points([])
        self.assertEqual((st["params"]["height_points"], st["height_points"]), ([], []))

    def test_bad_points_are_session_errors(self):
        for bad in ([[1, 2]], [[1, 2, 0]], [["a", 2, 3]], "x"):
            with self.subTest(points=bad):
                self.assertError("bad_params", self.s.set_height_points, bad)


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

    def test_run_with_empty_edits_discards_everything(self):
        self.s.edit({"op": "move", "i": 0, "xy": [1.0, -1.0]})
        st = self.s.run(FAST, {})
        self.assertFalse(st["edited"])
        self.assertEqual(st["cubics"], self.st["cubics"])

    def test_free_edits_are_counted_and_lost_on_rerun(self):
        a, b = self.st["cubics"][2][0], self.st["cubics"][2][3]
        st = self.s.edit({"op": "insert", "segment": 2,
                          "xy": [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]})
        self.assertEqual(st["free_edits"], 1)
        st = self.s.run(FAST)                       # nada fixado: volta ao ajuste
        self.assertEqual(st["free_edits"], 0)
        self.assertFalse(st["edited"])
        self.assertEqual(st["cubics"], self.st["cubics"])

    def test_rerun_keeps_constraints(self):
        # design.md §Edições e reajuste: um run sem `edits` reaplica as restrições da curva editada.
        sil = self.s.result.silhouette
        far = max(sil, key=lambda q: q[0])
        pin = [far[0] + 0.8, far[1]]
        i = min(range(len(self.st["nodes"])),
                key=lambda k: np.hypot(self.st["nodes"][k][0] - pin[0],
                                       self.st["nodes"][k][1] - pin[1]))
        self.s.edit({"op": "move", "i": i, "xy": pin})
        st = self.s.run(dict(FAST, min_dist_mm=5.0))
        self.assertEqual(st["edits"]["pins"], [pin])
        self.assertTrue(st["edited"])
        # F7.3: o pin solto (sem segmento) volta como NÓ exato da curva, não marcador
        self.assertEqual([st["nodes"][i] for i in st["pinned"]], [pin])
        self.assertEqual(st["extra_pins"], [])
        self.assertEqual(st["cubics"], [[list(p) for p in b]          # WYSIWYG: é a saída
                                        for b in self.s.result.cubics])  # do ajuste, intacta
        self.assertEqual(st["free_edits"], 0)
        # reset volta à curva DESTE run (com o pin), não à de antes
        st2 = self.s.edit({"op": "reset"})
        self.assertEqual(st2["cubics"], st["cubics"])
        st3 = self.s.clear_constraints()
        self.assertEqual(st3["edits"]["pins"], [])
        self.assertFalse(st3["edited"])

    def test_undo_redo(self):
        st1 = self.s.edit({"op": "move", "i": 0, "xy": [1.0, -1.0]})
        st2 = self.s.edit({"op": "move", "i": 1, "xy": [2.0, -2.0]})
        self.assertTrue(st2["can_undo"])
        self.assertFalse(st2["can_redo"])
        u = self.s.edit({"op": "undo"})
        self.assertEqual(u["cubics"], st1["cubics"])
        self.assertTrue(u["can_redo"])
        u = self.s.edit({"op": "undo"})
        self.assertEqual(u["cubics"], self.st["cubics"])
        self.assertFalse(u["edited"])
        self.assertError("nothing_to_undo", self.s.edit, {"op": "undo"})
        r = self.s.edit({"op": "redo"})
        self.assertEqual(r["cubics"], st1["cubics"])
        self.s.edit({"op": "toggle_pin", "i": 3})    # edição nova apaga o redo
        self.assertError("nothing_to_redo", self.s.edit, {"op": "redo"})
        self.assertFalse(self.s.state()["can_redo"])

    def test_reset_is_undoable(self):
        st1 = self.s.edit({"op": "move", "i": 0, "xy": [1.0, -1.0]})
        self.s.edit({"op": "reset"})
        self.assertEqual(self.s.edit({"op": "undo"})["cubics"], st1["cubics"])

    def test_edit_is_local(self):
        # mexer num nó não re-traça a curva inteira: longe dele, a curva é a do ajuste
        n = len(self.st["cubics"])
        if n < 8:
            self.skipTest("curve too short")
        p = self.st["nodes"][4]
        st = self.s.edit({"op": "move", "i": 4, "xy": [p[0] + 0.3, p[1]]})
        same = [k for k in range(n) if st["cubics"][k] == self.st["cubics"][k]]
        self.assertEqual(len(same), n - 4)

    def test_handle_edit_pins_the_node_and_neighbors(self):
        c = self.st["cubics"]
        i = 3
        p = c[i][0]
        h = [p[0] + (c[i][1][0] - p[0]) * 1.5, p[1] + (c[i][1][1] - p[1]) * 1.5 + 0.3]
        st = self.s.edit({"op": "handle", "i": i, "side": "out", "xy": h})
        self.assertAlmostEqual(st["cubics"][i][1][0], h[0])
        self.assertAlmostEqual(st["cubics"][i][1][1], h[1])
        n = len(c)
        self.assertEqual(set(st["pinned"]), {(i - 1) % n, i, (i + 1) % n})
        self.assertIn(i, st["curve"]["sticky"])
        segs = self.s.constraints()["segments"]
        self.assertEqual(len(segs), 2)               # os dois trechos saem literais
        self.assertError("bad_request", self.s.edit,
                         {"op": "handle", "i": i, "side": "up", "xy": h})

    def test_straighten_pins_its_endpoints(self):
        st = self.s.edit({"op": "straighten", "i": 0, "j": 2})
        k = st["lines"][0]
        n = len(st["nodes"])
        self.assertIn(k, st["pinned"])
        self.assertIn((k + 1) % n, st["pinned"])
        segs = self.s.constraints()["segments"]
        self.assertEqual([s["line"] for s in segs], [True])

    def test_rotate(self):
        p = self.st["nodes"][0]
        self.s.edit({"op": "move", "i": 0, "xy": [p[0] + 0.5, p[1]]})
        st = self.s.rotate(2.0)
        self.assertEqual(st["edits"]["rot_deg"], 2.0)
        c = st["edits"]["center"]
        pin = st["edits"]["pins"][0]
        # o pin girou +2° em torno do pivô
        a0 = np.arctan2(p[1] - c[1], p[0] + 0.5 - c[0])
        a1 = np.arctan2(pin[1] - c[1], pin[0] - c[0])
        self.assertAlmostEqual(np.degrees(a1 - a0), 2.0, places=6)
        st = self.s.rotate(0.0)                      # volta: pin no lugar original
        self.assertAlmostEqual(st["edits"]["pins"][0][0], p[0] + 0.5, places=9)
        self.assertEqual(st["edits"]["rot_deg"], 0.0)
        self.assertError("bad_request", self.s.rotate, "x")

    def test_mirror_needs_an_axis(self):
        self.assertIsNone(self.st["symmetry"]["axis"])
        self.assertError("bad_request", self.s.edit, {"op": "mirror", "keep": "high"})

    def test_symmetric_edits_move_the_pair(self):
        st = self.s.run(dict(FAST, symmetry="vertical"), {})
        sym = st["symmetry"]
        self.assertEqual(sym["axis"], "vertical")
        st = self.s.edit({"op": "mirror", "keep": "high"})
        self.assertTrue(st["symmetry"]["active"])
        self.assertEqual(st["free_edits"], 1)
        n = len(st["nodes"])
        i = next(k for k in range(n) if abs(st["nodes"][k][0] - sym["c"]) > 1.0)
        p = st["nodes"][i]
        st = self.s.edit({"op": "move", "i": i, "xy": [p[0] + 0.4, p[1] + 0.2]})
        j = (n - i) % n
        q = st["nodes"][j]
        self.assertAlmostEqual(q[0], 2 * sym["c"] - (p[0] + 0.4), places=9)
        self.assertAlmostEqual(q[1], p[1] + 0.2, places=9)
        self.assertTrue(st["symmetry"]["active"])
        self.assertEqual(set(st["pinned"]), {i, j})

    def test_symmetry_axis_turns_with_the_part(self):
        # O eixo do editor é o da peça no quadro desenhado: 90° troca vertical↔horizontal,
        # 180° o mantém; um giro fora de múltiplos de 90° deixa o eixo oblíquo, e o editor
        # (que só espelha em eixo vertical/horizontal) fica sem eixo.
        self.s.run(dict(FAST, symmetry="vertical"), {})
        for deg, axis in ((90.0, "horizontal"), (-90.0, "horizontal"), (180.0, "vertical"),
                          (2.0, None)):
            with self.subTest(deg=deg):
                st = self.s.rotate(deg)
                self.assertEqual(st["symmetry"]["axis"], axis)
        st = self.s.rotate(90.0)
        x0, y0, x1, y1 = bbox([tuple(p) for p in st["silhouette"]])
        self.assertAlmostEqual(st["symmetry"]["c"], 0.5 * (y0 + y1), places=6)
        st = self.s.edit({"op": "mirror", "keep": "high"})
        self.assertTrue(st["symmetry"]["active"])
        st = self.s.rotate(2.0)
        self.assertError("bad_request", self.s.edit, {"op": "mirror", "keep": "high"})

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

    def test_edited_curve_reports_how_deep_it_cuts_the_part(self):
        # F8.1: o corte máximo é medido na curva editada, e o aviso acompanha.
        self.assertLess(self.st["metrics"]["max_cut_mm"], 0.3)
        self.assertNotIn("pocket_cuts_part", [n["code"] for n in self.st["notices"]])
        c = self.st["cubics"]
        cx = sum(b[0][0] for b in c) / len(c)
        cy = sum(b[0][1] for b in c) / len(c)
        x, y = c[0][0]
        k = 2.0 / ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5          # 2 mm para dentro
        st = self.s.edit({"op": "move", "i": 0, "xy": [x - k * (x - cx), y - k * (y - cy)]})
        self.assertGreater(st["metrics"]["max_cut_mm"], 0.5)
        (w,) = [n for n in st["notices"] if n["code"] == "pocket_cuts_part"]
        self.assertEqual(w["data"]["depth_mm"], round(st["metrics"]["max_cut_mm"], 2))


@unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
class TestRunCli(unittest.TestCase):
    RECIPE = ["--method", "photo", "--min-dist-mm", "4", "--symmetry", "vertical"]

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
        line = [ln for ln in out.splitlines() if "POCKET" in ln][-1]
        self.assertRegex(out.strip().splitlines()[-1],
                         r"clearance [\d.]+ mm per side \(photo\): edge [\d.]+, ring")
        self.assertRegex(line, r"POCKET \d+ beziers \| obj [\d.]+x[\d.]+ \| pocket "
                               r"[\d.]+x[\d.]+ \(clearance [+-][\d.]+/[+-][\d.]+\) \| "
                               r"contains [\d.]+ \| max cut [\d.]+ mm \| firm \d+%")
        with open(svg, encoding="utf-8") as fh:
            w = float(re.search(r'width="([\d.]+)mm"', fh.read()).group(1))
        pw = float(re.search(r"pocket ([\d.]+)x", line).group(1))
        self.assertAlmostEqual(w, pw, delta=0.01)

    def test_json_output_and_no_overlay(self):
        out_svg = os.path.join(self.tmp, "o", "x.svg")
        code, out, err = run_cli(["run", self.img, "--out", out_svg, "--no-overlay",
                                  "--json", "--min-dist-mm", "6"])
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
        code, _, err = run_cli(["run", self.img, "--min-dist-mm", "-1"])
        self.assertEqual(code, 2)
        blank = os.path.join(self.tmp, "blank.png")
        write_image(blank, np.full((300, 400, 3), 255, np.uint8))
        code, _, err = run_cli(["run", blank])
        self.assertEqual(code, 3)
        self.assertIn("ERROR:", err)

    def test_empty_outline_exits_4(self):
        with mock.patch.object(PL, "fit_closed_beziers_anchored", return_value=([], {"shape": None})):
            code, _, err = run_cli(["run", self.img, "--min-dist-mm", "7"])
        self.assertEqual(code, 4)
        self.assertIn("nothing written", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "thermpro.svg")))


if __name__ == "__main__":
    unittest.main()
