#!/usr/bin/env python3
# =============================================================================
# test_parity.py — paridade da v2 com a v1 (F1.10) e golden da v2 no OpenCV 5 (D7)
# -----------------------------------------------------------------------------
# Duas verificações sobre os mesmos 11 casos:
#
# 1. PARIDADE COM A V1. A v1 rodou no OpenCV 4.13; no 5.x só os warps (retificação e
#    giro) mudam o resultado (medido na F6.1). Com os warps da v1 (tests/v1_warps.py: a
#    homografia que a v1 achou + o warpPerspective/warpAffine do 4.x emulados byte a
#    byte), o pipeline da v2 tem de dar EXATAMENTE o golden da v1.
# 2. GOLDEN DA V2 (tests/golden/v2_metrics.json): o pipeline de verdade, no OpenCV
#    5.x, contra a saída gravada dele mesmo — métricas e `d` do SVG exatos. Mudança
#    deliberada de algoritmo regrava com `python -m tests.test_parity --write-v2-golden`
#    e explica no commit.
#
# Na paridade com a v1, cada caso de tests/golden/v1_metrics.json é rodado pela v2 com a mesma receita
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
# A paridade é EXATA nos 11 casos (F1.10; e no OpenCV 5 com os warps da v1);
# a tolerância das métricas existe só para absorver o arredondamento do golden.
# =============================================================================

import hashlib
import json
import os
import re
import sys
import unittest

import cv2

from ptoo import __main__ as cli
from ptoo.imageio import load_image
from ptoo.pipeline import Params, Pipeline

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, "tests", "golden", "v1_metrics.json")
V2_GOLDEN = os.path.join(ROOT, "tests", "golden", "v2_metrics.json")
SIDECAR_GOLDEN = os.path.join(ROOT, "tests", "golden", "v1_sidecar_metrics.json")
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


def load_v2_golden():
    with open(V2_GOLDEN, encoding="utf-8") as fh:
        return json.load(fh)


def svg_d_sha(result, name):
    d = re.findall(r' d="([^"]+)"', result.svg(name))
    assert len(d) == 1
    return hashlib.sha256(d[0].encode("utf-8")).hexdigest()


def v2_record(result, name):
    """O que o golden da v2 guarda de um run (floats arredondados a 1e-6 mm)."""
    m = result.metrics
    r6 = lambda v: [round(float(x), 6) for x in v]
    return {"mode": m["mode"], "beziers": m["beziers"], "obj_mm": r6(m["obj_mm"]),
            "pocket_mm": r6(m["pocket_mm"]), "clearance_mm": r6(m["clearance_mm"]),
            "contain": round(float(m["contain"]), 6), "svg_d_sha256": svg_d_sha(result, name)}


def v2_runs():
    """Os runs que o golden da v2 cobre: os 11 casos da v1 e os 3 com sidecar."""
    from ptoo import project as PR
    runs = {}
    for name, case in load_golden().items():
        runs[name] = (case["image"], params_from_v1_args(case["v1_args"]), None)
    with open(SIDECAR_GOLDEN, encoding="utf-8") as fh:
        for name, case in json.load(fh)["cases"].items():
            edits, _ = PR.edits_from_v1_adjust(case["adjust"])
            runs[f"{name}+sidecar"] = (case["image"], params_from_v1_args(case["v1_args"]), edits)
    return runs


def write_v2_golden():
    cases = {}
    for name, (image, params, edits) in v2_runs().items():
        res = Pipeline(load_image(os.path.join(ROOT, image))).run(params, edits)
        cases[name] = v2_record(res, name.split("+")[0])
        print(name, cases[name]["beziers"], cases[name]["contain"])
    doc = {"about": "Output of the v2 pipeline itself on OpenCV 5.x for the v1 golden recipes "
                    "(and the 3 v1 sidecars): the regression reference of v2 (decision D7). "
                    "Parity with v1 is checked separately, with the v1 rectification.",
           "generated_with": {"opencv": cv2.__version__}, "cases": cases}
    with open(V2_GOLDEN, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=1)
        fh.write("\n")


class TestRecipeTranslation(unittest.TestCase):
    def test_every_golden_recipe_parses(self):
        for name, case in load_golden().items():
            with self.subTest(case=name):
                params_from_v1_args(case["v1_args"])

    def test_traced_maps_to_trace_method_with_auto_level(self):
        p = params_from_v1_args(["--traced", "--min-dist", "4"])
        self.assertEqual((p.method, p.effective_level, p.min_dist_mm), ("trace", "auto", 4.0))


class TestParityWithV1(unittest.TestCase):
    """Com os warps da v1, a v2 dá exatamente o que a v1 imprimiu e gravou."""

    @classmethod
    def setUpClass(cls):
        from tests.v1_warps import v1_warps
        cls.cases = load_golden()
        cls.results = {}
        for name, case in cls.cases.items():
            img = load_image(os.path.join(ROOT, case["image"]))
            with v1_warps(case["image"]):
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
                self.assertEqual(svg_d_sha(self.results[name], name), case["svg_d_sha256"])


class TestV2Golden(unittest.TestCase):
    """O pipeline de verdade (OpenCV 5.x) contra a saída gravada dele (D7)."""

    @classmethod
    def setUpClass(cls):
        cls.golden = load_v2_golden()
        cls.runs = v2_runs()
        cls.got = {}
        for name, (image, params, edits) in cls.runs.items():
            res = Pipeline(load_image(os.path.join(ROOT, image))).run(params, edits)
            cls.got[name] = v2_record(res, name.split("+")[0])

    def test_golden_covers_every_run_and_says_its_opencv(self):
        self.assertEqual(set(self.golden["cases"]), set(self.runs))
        self.assertEqual(self.golden["generated_with"]["opencv"].split(".")[0],
                         cv2.__version__.split(".")[0])

    def test_every_run_matches_the_v2_golden(self):
        for name, want in self.golden["cases"].items():
            got = self.got[name]
            with self.subTest(case=name):
                self.assertEqual((got["mode"], got["beziers"]), (want["mode"], want["beziers"]))
                for key in ("obj_mm", "pocket_mm", "clearance_mm"):
                    for a, b in zip(got[key], want[key]):
                        self.assertAlmostEqual(a, b, delta=2e-6, msg=key)
                self.assertAlmostEqual(got["contain"], want["contain"], delta=2e-6)
                self.assertEqual(got["svg_d_sha256"], want["svg_d_sha256"])


if __name__ == "__main__":
    if "--write-v2-golden" in sys.argv:
        write_v2_golden()
    else:
        unittest.main()
