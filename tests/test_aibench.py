#!/usr/bin/env python3
# =============================================================================
# test_aibench.py — o banco de testes da IA (F9.1)
# -----------------------------------------------------------------------------
# Três blocos:
#   A. A pontuação (sem modelo): polígono da placa, ponto fora do pocket, região
#      fora do pocket, faixa de medida, referencial da segmentação.
#   B. Os dados de bench/parts.json: cada peça tem foto, referências e expectativa.
#   C. Com o modelo de verdade (pula sem ele, como em test_segment_ai): a IA sem
#      cliques em cada peça dá o resultado esperado ("pass"/"fail"). Uma peça que
#      passa a acertar ou a errar faz o teste falhar de propósito: atualize a
#      expectativa (e o histórico) no mesmo commit da mudança.
# =============================================================================

import math
import os
import unittest
from unittest import mock

from tests import aibench as B
from tests.test_segment_ai import _real_model_dir

SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, -10.0), (0.0, -10.0)]


def _case(refs, size=None):
    return B.Case(name="t", image="x.jpg", params={}, refs=[B.Ref(**r) for r in refs],
                  size=size, expect="pass", note="")


class TestGeometry(unittest.TestCase):
    def test_rrect_has_the_size_and_rounded_corners(self):
        poly = B.rrect_polygon((42.5, -28.0), (85.0, 56.0), 0.0, 3.0)
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        self.assertAlmostEqual(max(xs) - min(xs), 85.0, delta=0.01)
        self.assertAlmostEqual(max(ys) - min(ys), 56.0, delta=0.01)
        # o canto vivo (0, 0) fica fora do canto arredondado por r·(√2 − 1)
        self.assertAlmostEqual(B.point_miss(poly, (0.0, 0.0)), 3.0 * (math.sqrt(2) - 1), delta=0.05)

    def test_rrect_turns_with_the_angle(self):
        poly = B.rrect_polygon((0.0, 0.0), (20.0, 10.0), 90.0, 0.0)
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        self.assertAlmostEqual(max(xs) - min(xs), 10.0, delta=0.01)
        self.assertAlmostEqual(max(ys) - min(ys), 20.0, delta=0.01)

    def test_point_miss_is_zero_inside_and_the_distance_outside(self):
        self.assertEqual(B.point_miss(SQUARE, (5.0, -5.0)), 0.0)
        self.assertAlmostEqual(B.point_miss(SQUARE, (12.0, -5.0)), 2.0, delta=1e-6)


class TestScore(unittest.TestCase):
    def test_all_inside_passes(self):
        s = B.score(_case([{"label": "p", "kind": "point", "at": (5, -5)},
                           {"label": "r", "kind": "rrect", "center": (5, -5), "size": (6, 6)}]),
                    SQUARE)
        self.assertTrue(s["ok"])
        self.assertEqual([i["miss_mm"] for i in s["items"]], [0.0, 0.0])

    def test_a_point_outside_fails_with_its_distance(self):
        s = B.score(_case([{"label": "hook", "kind": "point", "at": (11, -5)}]), SQUARE)
        self.assertFalse(s["ok"])
        self.assertAlmostEqual(s["items"][0]["miss_mm"], 1.0, delta=1e-6)
        self.assertEqual(s["worst"]["label"], "hook")

    def test_a_region_sticking_out_fails_with_its_depth(self):
        s = B.score(_case([{"label": "board", "kind": "rrect", "center": (5, -5),
                            "size": (13, 6), "tol": 0.5}]), SQUARE)
        self.assertFalse(s["ok"])
        self.assertAlmostEqual(s["items"][0]["miss_mm"], 1.5, delta=0.15)

    def test_the_tolerance_is_per_reference(self):
        s = B.score(_case([{"label": "p", "kind": "point", "at": (10.4, -5), "tol": 0.5}]), SQUARE)
        self.assertTrue(s["ok"])
        s = B.score(_case([{"label": "p", "kind": "point", "at": (10.4, -5)}]), SQUARE)
        self.assertFalse(s["ok"])                          # padrão: o limite do aviso, 0,3 mm

    def test_size_ranges(self):
        ok = B.score(_case([], {"w": [9.5, 10.5], "h": [9.5, 10.5]}), SQUARE)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["size_mm"], [10.0, 10.0])
        small = B.score(_case([], {"h": [10.5, 12]}), SQUARE)
        self.assertFalse(small["ok"])
        self.assertEqual(small["worst"]["label"], "height")


class TestSegmentFrame(unittest.TestCase):
    def test_the_pocket_is_mapped_back_through_the_result(self):
        class R:
            cubics = [((0, 0), (1, 0), (2, 0), (3, 0))]

            @staticmethod
            def display_to_segment_mm(p):
                return (p[0] + 100.0, p[1])
        poly = B.pocket_in_segment_frame(R)
        self.assertEqual(poly[0], (100.0, 0.0))
        self.assertTrue(all(100.0 <= x <= 103.0 and y == 0.0 for x, y in poly))


class TestParallaxRefs(unittest.TestCase):
    """F8.3: com a paralaxe corrigida, o pocket está no mundo físico; a referência lida na foto
    a z mm do papel vai para lá pela mesma conta (nadir, H)."""

    def case(self):
        return B.Case(name="x", image="x.jpg", params={}, refs=[
            B.Ref(label="top", kind="point", at=(110.0, -50.0), z_mm=40.0),
            B.Ref(label="paper", kind="point", at=(110.0, -50.0)),
            B.Ref(label="box", kind="rrect", center=(110.0, -50.0), size=(20.0, 10.0), r=2.0,
                  z_mm=40.0)])

    def result(self, parallax):
        return mock.Mock(parallax=parallax, camera={"nadir_mm": [100.0, -50.0]})

    def test_refs_shrink_toward_the_nadir_by_their_height(self):
        c = B.with_parallax(self.case(), self.result({"height_mm": 400.0}))
        top, paper, box = c.refs
        self.assertAlmostEqual(top.at[0], 109.0)            # 10 mm do nadir × 0,9
        self.assertEqual(paper.at, (110.0, -50.0))          # no papel não muda
        self.assertAlmostEqual(box.center[0], 109.0)
        self.assertAlmostEqual(box.size[0], 18.0)
        self.assertAlmostEqual(box.r, 1.8)

    def test_without_correction_the_case_is_unchanged(self):
        c = self.case()
        self.assertIs(B.with_parallax(c, self.result(None)), c)

    def test_negative_height_is_refused(self):
        with self.assertRaises(ValueError):
            B.Ref(label="x", kind="point", at=(0, 0), z_mm=-1.0)


class TestBenchData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = B.load()

    def test_the_ten_parts(self):
        self.assertEqual(sorted(c.name for c in self.cases),
                         ["HD_2.5", "case_usb", "multitester", "one_blade",
                          "pi", "pi_down", "radius_finder", "thermpro", "trena", "zoerax"])

    def test_every_case_is_well_formed(self):
        for c in self.cases:
            with self.subTest(part=c.name):
                self.assertTrue(os.path.isfile(c.image), c.image)
                self.assertGreater(len(c.refs), 0)
                self.assertIn(c.expect, ("pass", "fail"))
                if c.expect == "fail":
                    self.assertTrue(c.note, "a known failure says why")
                labels = [r.label for r in c.refs]
                self.assertEqual(len(labels), len(set(labels)))
                for r in c.refs:
                    self.assertLess(r.at[1] if r.kind == "point" else r.center[1], 0)

    def test_pi_connectors_carry_the_drawing_heights(self):
        """F8.2: a altura de cada conector acima da placa, do desenho oficial do Pi 3 B — o que
        a correção de paralaxe (F8.3) vai usar."""
        want = {"USB top tip": 16.0, "USB bottom tip": 16.0, "Ethernet tip": 13.5,
                "HDMI": 6.5, "audio jack": 6.0}
        for c in self.cases:
            if c.name.startswith("pi_"):
                with self.subTest(part=c.name):
                    got = {r.label: r.z_board_mm for r in c.refs if r.z_board_mm is not None}
                    self.assertEqual(got, want)
        with self.assertRaises(ValueError):
            B.Ref(label="x", kind="point", at=(0, -1), z_board_mm=-1)

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            B.Ref(label="x", kind="circle", at=(0, 0))


@unittest.skipUnless(_real_model_dir(), "MobileSAM model files not available locally")
class TestBenchWithTheRealModel(unittest.TestCase):
    """A IA sem cliques em cada peça do banco dá o resultado registrado."""

    @classmethod
    def setUpClass(cls):
        cls.env = mock.patch.dict(os.environ, {"PTOO_MODEL_DIR": _real_model_dir()})
        cls.env.start()
        cls.runs = {c.name: (c, B.run_case(c)[2]) for c in B.load()}

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()

    def test_every_part_matches_its_expectation(self):
        for name, (case, s) in self.runs.items():
            with self.subTest(part=name):
                got = "pass" if s["ok"] else "fail"
                self.assertEqual(got, case.expect,
                                 f"{name}: expected {case.expect}, got {got} "
                                 f"(worst: {s['worst']}) — update bench/parts.json")


if __name__ == "__main__":
    unittest.main()
