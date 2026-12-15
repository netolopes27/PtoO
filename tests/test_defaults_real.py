#!/usr/bin/env python3
# =============================================================================
# test_defaults_real.py — os defaults de Params contra as 8 amostras reais
# -----------------------------------------------------------------------------
# Cada amostra roda com os defaults + o que é da peça (limiar de brilho, eixo de
# simetria, raio de canto), que nenhum default sabe. Medido contra a própria
# segmentação; as medidas reais estão no banco (bench/parts.json, test_aibench).
#   - a IA (o default; com o modelo local): contém 1,0000 nas 8, corte ≤ 0,40 mm
#     (pi_down), folga ≥ −0,10 mm (trena);
#   - a foto (a reserva sem o modelo): contém ≥ 0,9991 (pi_up), folga ≥ −0,327 mm
#     (multímetro).
# Mudar um default não pode piorar isso.
# =============================================================================

import glob
import os
import unittest
from unittest import mock

from ptoo import project as PR
from ptoo.imageio import load_image
from ptoo.pipeline import Params, Pipeline
from tests.test_golden import ROOT
from tests.test_segment_ai import _real_model_dir

PER_PART = ("val_frac", "symmetry", "corner_radius_mm")
PHOTO_MIN_CONTAIN = 0.998
PHOTO_MIN_CLEARANCE_MM = -0.35
AI_MIN_CONTAIN = 0.9999
AI_MAX_CUT_MM = 0.45
AI_MIN_CLEARANCE_MM = -0.15


def run_samples(**changes):
    out = {}
    for f in sorted(glob.glob(os.path.join(ROOT, "samples", "*.ptoo.json"))):
        proj = PR.load_project(f)
        p = Params(**{k: getattr(proj.params, k) for k in PER_PART}, **changes)
        out[os.path.basename(f)] = Pipeline(load_image(proj.image)).run(p).metrics
    return out


class TestPhotoOnSamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = run_samples(method="photo")

    def test_every_sample_is_held(self):
        self.assertEqual(len(self.metrics), 8)
        for name, m in self.metrics.items():
            with self.subTest(sample=name):
                self.assertGreaterEqual(m["contain"], PHOTO_MIN_CONTAIN)
                self.assertGreaterEqual(min(m["clearance_mm"]), PHOTO_MIN_CLEARANCE_MM)


@unittest.skipUnless(_real_model_dir(), "MobileSAM model files not available locally")
class TestAiOnSamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, {"PTOO_MODEL_DIR": _real_model_dir()}):
            cls.metrics = run_samples()

    def test_every_sample_is_held_with_shallow_cuts(self):
        self.assertEqual(len(self.metrics), 8)
        for name, m in self.metrics.items():
            with self.subTest(sample=name):
                self.assertGreaterEqual(m["contain"], AI_MIN_CONTAIN)
                self.assertLessEqual(m["max_cut_mm"], AI_MAX_CUT_MM)
                self.assertGreaterEqual(min(m["clearance_mm"]), AI_MIN_CLEARANCE_MM)


if __name__ == "__main__":
    unittest.main()
