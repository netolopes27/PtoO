#!/usr/bin/env python3
# =============================================================================
# test_samples.py — as amostras de samples/ como projetos .ptoo.json
# -----------------------------------------------------------------------------
# Cada foto tem o seu projeto: com a receita do golden (tests/golden/golden.json) e, nos
# casos `<nome>_edited`, as restrições dele; ou, num projeto da IA (o golden roda sem o
# modelo: as peças só da IA e as que trocaram a foto pela IA), com os parâmetros do caso
# dela no banco (bench/parts.json), que confere o pocket contra a peça real. Não roda o pipeline: as curvas são conferidas em
# test_golden.py e test_aibench.py.
# =============================================================================

import glob
import os
import unittest

from ptoo import project as PR
from ptoo.pipeline import Edits, Params
from tests import aibench as B
from tests.test_golden import ROOT, load_golden

SAMPLES = os.path.join(ROOT, "samples")


class TestSampleProjects(unittest.TestCase):
    def test_every_photo_has_a_project(self):
        photos = sorted(glob.glob(os.path.join(SAMPLES, "*.jpg")))
        self.assertGreater(len(photos), 0)
        for photo in photos:
            with self.subTest(photo=os.path.basename(photo)):
                self.assertTrue(os.path.isfile(PR.project_path(photo)))

    def test_projects_follow_the_golden_or_the_bench(self):
        cases = load_golden()["cases"]
        bench = {os.path.normcase(c.image): c for c in B.load()}
        for path in sorted(glob.glob(os.path.join(SAMPLES, "*" + PR.SUFFIX))):
            pj = PR.load_project(path)
            name = os.path.basename(path)[:-len(PR.SUFFIX)]
            with self.subTest(project=name):
                self.assertEqual(pj.image, os.path.join(SAMPLES, name + ".jpg"))
                if name not in cases or pj.params.method == "ai":   # IA: o banco
                    case = bench[os.path.normcase(pj.image)]
                    self.assertEqual(pj.params, B.params_for(case))
                    self.assertIsNone(pj.curve)
                    self.assertEqual(pj.edits, Edits())
                    continue
                self.assertEqual(pj.params, Params.from_json(cases[name]["params"]))
                self.assertIsNone(pj.curve)                  # sem edição: segue o pipeline
                edited = cases.get(name + "_edited")
                self.assertEqual(pj.edits, Edits.from_json(edited["edits"]) if edited
                                 else Edits())


if __name__ == "__main__":
    unittest.main()
