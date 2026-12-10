#!/usr/bin/env python3
# =============================================================================
# test_parity.py — paridade da v2 com a v1 (F1.10)
# -----------------------------------------------------------------------------
# Cada caso de tests/golden/v1_metrics.json é rodado pela v2 com a mesma receita
# (as flags da v1 passam pelo parser do `ptoo run`, então a tradução de flags é
# testada junto) e comparado com o que a v1 imprimiu. Tolerância declarada:
#
#   - nº de Béziers, modo e modelo de forma: IGUAIS;
#   - obj/pocket/folga (mm): |Δ| <= TOL_MM, um arredondamento da impressão da
#     v1 (duas casas) — a v1 imprime com 2 casas, então 0.005 é o erro máximo
#     de leitura e 0.011 deixa margem para o arredondamento dos dois lados;
#   - contém: |Δ| <= TOL_CONTAIN (meia unidade da 4ª casa impressa, idem);
#   - firme: o mesmo percentual inteiro;
#   - a curva EMITIDA: o atributo d do SVG tem o mesmo SHA-256 que o da v1
#     (svg_d_sha256 do golden) — paridade exata, byte a byte.
#
# A paridade hoje é EXATA nos 11 casos (medido na F1.10); a tolerância das
# métricas existe só para absorver o arredondamento do golden. O hash do d é o
# guarda estrito: uma mudança DELIBERADA de algoritmo atualiza o golden junto,
# com a medição no commit.
# =============================================================================

import hashlib
import json
import os
import re
import unittest

from ptoo import __main__ as cli
from ptoo.imageio import load_image
from ptoo.pipeline import Params, Pipeline

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, "tests", "golden", "v1_metrics.json")
TOL_MM = 0.011
TOL_CONTAIN = 0.00011

# flags da v1 que mudaram de nome na v2
V1_FLAG_MAP = {"--traced": ["--method", "trace"]}


def params_from_v1_args(v1_args):
    """Receita da v1 → Params da v2, pelo MESMO parser e tabela do `ptoo run`."""
    argv = ["run", "x.jpg"]
    for a in v1_args:
        argv += V1_FLAG_MAP.get(a, [a])
    args = cli.build_parser().parse_args(argv)
    return Params(**{field: getattr(args, flag) for flag, field in cli.RUN_PARAMS
                     if getattr(args, flag) is not None})


def load_golden():
    with open(GOLDEN, encoding="utf-8") as fh:
        return json.load(fh)["cases"]


class TestRecipeTranslation(unittest.TestCase):
    def test_every_golden_recipe_parses(self):
        for name, case in load_golden().items():
            with self.subTest(case=name):
                params_from_v1_args(case["v1_args"])

    def test_traced_maps_to_trace_method_with_auto_level(self):
        p = params_from_v1_args(["--traced", "--min-dist", "4"])
        self.assertEqual((p.method, p.effective_level, p.min_dist_mm), ("trace", "auto", 4.0))


class TestParityWithV1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_golden()
        cls.results = {}
        for name, case in cls.cases.items():
            img = load_image(os.path.join(ROOT, case["image"]))
            cls.results[name] = Pipeline(img).run(params_from_v1_args(case["v1_args"]))

    def test_every_case_matches_v1(self):
        for name, case in self.cases.items():
            m = self.results[name].metrics
            with self.subTest(case=name):
                self.assertEqual(case["exit_code"], 0)
                self.assertEqual(m["mode"], case["mode"])
                self.assertEqual(m["beziers"], case["beziers"])
                for key in ("obj_mm", "pocket_mm", "clearance_mm"):
                    if case.get(key) is None:
                        continue
                    for want, got in zip(case[key], m[key]):
                        self.assertLessEqual(abs(want - got), TOL_MM, f"{key}: {m[key]}")
                if case.get("contain") is not None:
                    self.assertLessEqual(abs(case["contain"] - m["contain"]), TOL_CONTAIN)
                extras = case.get("extras") or {}
                if "firme" in extras:
                    self.assertEqual(f"{m['firm_frac']:.0%}", extras["firme"])
                else:
                    self.assertNotIn("firm_frac", m)
                if "shape" in extras:
                    shp = m["shape"]
                    self.assertEqual(f"{shp['shape']} r={shp['r']:.2f} infl +{shp['infl']:.2f}",
                                     extras["shape"])

    def test_emitted_curve_is_byte_identical_to_v1(self):
        for name, case in self.cases.items():
            with self.subTest(case=name):
                d = re.findall(r' d="([^"]+)"', self.results[name].svg(name))
                self.assertEqual(len(d), 1)
                self.assertEqual(hashlib.sha256(d[0].encode("utf-8")).hexdigest(),
                                 case["svg_d_sha256"])


if __name__ == "__main__":
    unittest.main()
