#!/usr/bin/env python3
# =============================================================================
# test_defaults_real.py — os defaults de Params contra as amostras reais
# -----------------------------------------------------------------------------
# Cada amostra roda com os defaults + o que é da peça (limiar de brilho, eixo de
# simetria, raio de canto), que nenhum default sabe. Medido contra a própria
# segmentação; as medidas reais estão no banco (bench/parts.json, test_aibench).
#   - a IA (o default, com o nível automático e a borda ao meio-contraste, F9.4; com o
#     modelo local), nas 9 (2026-12-16): contém ≥ 0,99986 e corte ≤ 0,23 mm (os dois na
#     trena: o canto vivo do pé, que a borda nova alcança e a suavização recua; sem o refino,
#     1,0 e 0,00), folga ≥ 0,22 mm (HD);
#   - a foto (a reserva sem o modelo), nas 5 amostras do golden: contém ≥ 0,9991 (trena),
#     folga ≥ −0,098 mm (trena). O HD de 2,5" é peça só da IA: a foto dá folga de
#     −0,37 mm e corta a norma (SFF-8201) em 4,2 mm — o banco é que o segura.
# Mudar um default não pode piorar isso.
# =============================================================================

import glob
import os
import unittest
from unittest import mock

from ptoo import project as PR
from ptoo.imageio import load_image
from ptoo.pipeline import Params, Pipeline
from tests.test_golden import ROOT, load_golden
from tests.test_segment_ai import _real_model_dir

PER_PART = ("val_frac", "symmetry", "corner_radius_mm")
PHOTO_MIN_CONTAIN = 0.998
PHOTO_MIN_CLEARANCE_MM = -0.35
AI_MIN_CONTAIN = 0.9998
AI_MAX_CUT_MM = 0.45
AI_MIN_CLEARANCE_MM = -0.20


def run_samples(golden_only=False, **changes):
    out = {}
    golden = load_golden()["cases"]
    for f in sorted(glob.glob(os.path.join(ROOT, "samples", "*.ptoo.json"))):
        if golden_only and os.path.basename(f)[:-len(PR.SUFFIX)] not in golden:
            continue
        proj = PR.load_project(f)
        p = Params(**{k: getattr(proj.params, k) for k in PER_PART}, **changes)
        out[os.path.basename(f)] = Pipeline(load_image(proj.image)).run(p).metrics
    return out


class TestPhotoOnSamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = run_samples(golden_only=True, method="photo")

    def test_every_sample_is_held(self):
        self.assertEqual(len(self.metrics), 5)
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
        self.assertEqual(len(self.metrics), 9)
        for name, m in self.metrics.items():
            with self.subTest(sample=name):
                self.assertGreaterEqual(m["contain"], AI_MIN_CONTAIN)
                self.assertLessEqual(m["max_cut_mm"], AI_MAX_CUT_MM)
                self.assertGreaterEqual(min(m["clearance_mm"]), AI_MIN_CLEARANCE_MM)


if __name__ == "__main__":
    unittest.main()
