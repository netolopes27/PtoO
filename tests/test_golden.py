#!/usr/bin/env python3
# =============================================================================
# test_golden.py — integridade do golden da v1 (tests/golden/v1_metrics.json)
# -----------------------------------------------------------------------------
# O golden é DADO: métricas da v1 congelada (sem sidecar) em cada amostra, com a
# receita usada. Ele é gerado uma vez por um rascunho em scratch/ que roda a v1;
# aqui só se garante que o arquivo está bem formado e que cada imagem citada
# existe na v2 — a paridade em si é a F1.10.
# =============================================================================

import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, "tests", "golden", "v1_metrics.json")


def load_golden():
    with open(GOLDEN, encoding="utf-8") as fh:
        return json.load(fh)


class TestGoldenFile(unittest.TestCase):
    def setUp(self):
        self.doc = load_golden()

    def test_has_cases_and_provenance(self):
        self.assertEqual(self.doc["units"], "mm")
        self.assertEqual(self.doc["generated_with"]["v1_tag"], "v1-final")
        self.assertGreaterEqual(len(self.doc["cases"]), 10)

    def test_every_case_is_complete(self):
        for name, c in self.doc["cases"].items():
            with self.subTest(case=name):
                self.assertEqual(c["exit_code"], 0)
                self.assertEqual(c["mode"], "pocket")
                self.assertIsInstance(c["v1_args"], list)
                self.assertTrue(c["recipe_source"])
                self.assertGreater(c["beziers"], 0)
                for key in ("obj_mm", "pocket_mm", "clearance_mm"):
                    self.assertEqual(len(c[key]), 2)
                self.assertTrue(0.9 <= c["contain"] <= 1.0)
                self.assertRegex(c["svg_d_sha256"], r"^[0-9a-f]{64}$")

    def test_images_exist_in_v2_tree(self):
        for name, c in self.doc["cases"].items():
            with self.subTest(case=name):
                self.assertFalse(c["image"].startswith("v1"))
                self.assertTrue(os.path.isfile(os.path.join(ROOT, c["image"])), c["image"])

    def test_no_sidecar_in_recipes(self):
        # O golden mede o pipeline; restrições (.adjust.json) têm paridade própria na F4.
        for name, c in self.doc["cases"].items():
            with self.subTest(case=name):
                self.assertNotIn("--edit", c["v1_args"])
                self.assertNotIn("--in2", c["v1_args"])


if __name__ == "__main__":
    unittest.main()
