#!/usr/bin/env python3
# =============================================================================
# test_presets_real.py — a predefinição inicial do app contra as amostras (F5.3)
# -----------------------------------------------------------------------------
# A revisão das predefinições com o uso real escolheu a START_PRESET por medição:
# rodada nas 8 fotos de samples/ (com o limiar de brilho, o eixo de simetria e o
# raio de canto de cada peça, que nenhuma predefinição sabe), o pocket contém a
# peça (≥ 0,998) e nunca fica mais de 0,26 mm menor que ela em largura ou altura.
# No OpenCV 5.1 (D7) a retificação mais precisa move esses números: pior contém
# 0,9991 (pi_up) e pior folga −0,327 mm (multímetro) — a mesma da receita vencedora
# da v1 rodada no 5.1 (tests/golden/v2_metrics.json). Este teste segura a escolha:
# mudar a predefinição não pode piorar isso.
# =============================================================================

import glob
import os
import unittest

from ptoo import presets
from ptoo import project as PR
from ptoo.imageio import load_image
from ptoo.pipeline import Params, Pipeline
from tests.test_parity import ROOT

PER_PART = ("val_frac", "symmetry", "corner_radius_mm")
MIN_CONTAIN = 0.998          # medido: 0,9991 (pi_up) no OpenCV 5.1; 0,9983 (trena) no 4.13
MIN_CLEARANCE_MM = -0.35     # medido: −0,327 mm no 5.1 (multímetro, = a receita vencedora da v1)


class TestStartPresetOnSamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = {}
        base = presets.preset_params(presets.START_PRESET)
        for f in sorted(glob.glob(os.path.join(ROOT, "samples", "*.ptoo.json"))):
            proj = PR.load_project(f)
            per_part = {k: getattr(proj.params, k) for k in PER_PART}
            p = Params().replace(**{**base, **per_part})
            cls.metrics[os.path.basename(f)] = Pipeline(load_image(proj.image)).run(p).metrics

    def test_every_sample_is_held(self):
        self.assertEqual(len(self.metrics), 8)
        for name, m in self.metrics.items():
            with self.subTest(sample=name):
                self.assertEqual(m["mode"], "pocket")
                self.assertGreaterEqual(m["contain"], MIN_CONTAIN)
                self.assertGreaterEqual(min(m["clearance_mm"]), MIN_CLEARANCE_MM)


if __name__ == "__main__":
    unittest.main()
