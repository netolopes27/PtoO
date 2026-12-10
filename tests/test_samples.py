#!/usr/bin/env python3
# =============================================================================
# test_samples.py — as amostras de samples/ como projetos .ptoo.json (F4.3, D6)
# -----------------------------------------------------------------------------
# Cada foto tem o seu projeto, com a receita do golden e, onde havia sidecar da
# v1, as restrições dele (o conteúdo original está no golden com sidecar). Não
# roda o pipeline: a paridade das curvas já é conferida em test_parity*.py.
# =============================================================================

import glob
import json
import os
import unittest

from ptoo import project as PR
from tests.test_parity import ROOT, params_from_v1_args

SAMPLES = os.path.join(ROOT, "samples")


def _golden(name):
    with open(os.path.join(ROOT, "tests", "golden", name), encoding="utf-8") as fh:
        return json.load(fh)["cases"]


class TestSampleProjects(unittest.TestCase):
    def test_every_photo_has_a_project_and_no_v1_sidecar_is_left(self):
        photos = sorted(glob.glob(os.path.join(SAMPLES, "*.jpg")))
        self.assertGreater(len(photos), 0)
        for photo in photos:
            with self.subTest(photo=os.path.basename(photo)):
                self.assertTrue(os.path.isfile(PR.project_path(photo)))
        self.assertEqual(glob.glob(os.path.join(SAMPLES, "*" + PR.V1_SUFFIX)), [])

    def test_projects_follow_the_golden_recipes_and_sidecars(self):
        recipes = _golden("v1_metrics.json")
        sidecars = _golden("v1_sidecar_metrics.json")
        for path in sorted(glob.glob(os.path.join(SAMPLES, "*" + PR.SUFFIX))):
            pj = PR.load_project(path)
            name = os.path.basename(path)[:-len(PR.SUFFIX)]
            with self.subTest(project=name):
                self.assertEqual(pj.image, os.path.join(SAMPLES, name + ".jpg"))
                self.assertTrue(os.path.isfile(pj.image))
                self.assertEqual(pj.params, params_from_v1_args(recipes[name]["v1_args"]))
                self.assertIsNone(pj.curve)                  # sem edição: segue o pipeline
                if name in sidecars:
                    want, _ = PR.edits_from_v1_adjust(sidecars[name]["adjust"])
                    self.assertEqual(pj.edits, want)
                else:
                    self.assertTrue(pj.edits.is_empty)


if __name__ == "__main__":
    unittest.main()
