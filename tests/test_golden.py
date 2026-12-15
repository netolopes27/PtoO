#!/usr/bin/env python3
# =============================================================================
# test_golden.py — regressão do pipeline (tests/golden/golden.json)
# -----------------------------------------------------------------------------
# Cada caso roda uma imagem com os parâmetros COMPLETOS (e as restrições, quando há)
# e tem de dar exatamente as métricas e o `d` do SVG gravados. Os casos são as
# receitas vencedoras das amostras, na foto e no traço (a IA, que depende do modelo,
# é conferida em test_defaults_real e no banco, test_aibench).
#
# Mudança deliberada de algoritmo regrava com
#   .venv/Scripts/python -m tests.test_golden --write
# e o commit traz a medição do porquê.
# =============================================================================

import hashlib
import json
import os
import re
import sys
import unittest

import cv2

from ptoo.imageio import load_image
from ptoo.pipeline import Edits, Params, Pipeline

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, "tests", "golden", "golden.json")


def load_golden():
    with open(GOLDEN, encoding="utf-8") as fh:
        return json.load(fh)


def run_case(case):
    p = Params.from_json(case["params"])
    e = Edits.from_json(case["edits"]) if case.get("edits") else None
    return Pipeline(load_image(os.path.join(ROOT, case["image"]))).run(p, e)


def record(result):
    """O que o golden guarda de um run (floats arredondados a 1e-6 mm)."""
    m = result.metrics
    r6 = lambda v: [round(float(x), 6) for x in v]
    (d,) = re.findall(r' d="([^"]+)"', result.svg("outline"))
    return {"beziers": m["beziers"], "obj_mm": r6(m["obj_mm"]), "pocket_mm": r6(m["pocket_mm"]),
            "clearance_mm": r6(m["clearance_mm"]), "contain": round(float(m["contain"]), 6),
            "svg_d_sha256": hashlib.sha256(d.encode("utf-8")).hexdigest()}


def write_golden():
    doc = load_golden()
    for name, case in doc["cases"].items():
        case.update(record(run_case(case)))
        print(name, case["beziers"], case["contain"])
    doc["generated_with"] = {"opencv": cv2.__version__}
    with open(GOLDEN, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=1)
        fh.write("\n")


class TestGolden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = load_golden()
        cls.got = {name: record(run_case(c)) for name, c in cls.doc["cases"].items()}

    def test_golden_says_its_opencv(self):
        self.assertEqual(self.doc["generated_with"]["opencv"].split(".")[0],
                         cv2.__version__.split(".")[0])

    def test_every_case_matches(self):
        for name, want in self.doc["cases"].items():
            got = self.got[name]
            with self.subTest(case=name):
                self.assertEqual(got["beziers"], want["beziers"])
                for key in ("obj_mm", "pocket_mm", "clearance_mm"):
                    for a, b in zip(got[key], want[key]):
                        self.assertAlmostEqual(a, b, delta=2e-6, msg=key)
                self.assertAlmostEqual(got["contain"], want["contain"], delta=2e-6)
                self.assertEqual(got["svg_d_sha256"], want["svg_d_sha256"])


if __name__ == "__main__":
    if "--write" in sys.argv:
        write_golden()
    else:
        unittest.main()
