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
from tests.test_segment_ai import _real_model_dir
from unittest import mock

PER_PART = ("val_frac", "symmetry", "corner_radius_mm")
MIN_CONTAIN = 0.998          # medido: 0,9991 (pi_up) no OpenCV 5.1; 0,9983 (trena) no 4.13
MIN_CLEARANCE_MM = -0.35     # medido: −0,327 mm no 5.1 (multímetro, = a receita vencedora da v1)
THERMPRO = os.path.join(ROOT, "tests", "fixtures", "thermpro.jpg")
TIGHT_MIN_CONTAIN = 0.998    # F8.1, medido com keep_bumps: 0,9986 (trena); sem ele, 0,9783
TIGHT_MAX_CUT_MM = 1.0       # F8.1, medido com keep_bumps: 0,92 mm (trena); sem ele, 17,7 mm (Pi)


AI_MIN_CONTAIN = 0.9999      # F9.5, medido: 1,0000 nas 8
AI_MAX_CUT_MM = 0.45         # F9.5, medido: 0,40 mm (pi_down); a foto chegava a 1,51
AI_MIN_CLEARANCE_MM = -0.15  # F9.5, medido: −0,10 mm (trena)


class TestStartPresetOnSamples(unittest.TestCase):
    """A predefinição da FOTO — inicial até a F9.5, hoje a reserva sem o modelo."""

    @classmethod
    def setUpClass(cls):
        cls.metrics = {}
        base = presets.preset_params(presets.FALLBACK_PRESET)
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


@unittest.skipUnless(_real_model_dir(), "MobileSAM model files not available locally")
class TestAiStartPresetOnSamples(unittest.TestCase):
    """F9.5: a predefinição inicial (IA, sem cliques) nas 8 amostras. Contra a própria
    segmentação — as medidas reais estão no banco (bench/parts.json, test_aibench)."""

    @classmethod
    def setUpClass(cls):
        cls.metrics = {}
        base = presets.preset_params(presets.START_PRESET)
        with mock.patch.dict(os.environ, {"PTOO_MODEL_DIR": _real_model_dir()}):
            for f in sorted(glob.glob(os.path.join(ROOT, "samples", "*.ptoo.json"))):
                proj = PR.load_project(f)
                per_part = {k: getattr(proj.params, k) for k in PER_PART}
                p = Params().replace(**{**base, **per_part})
                cls.metrics[os.path.basename(f)] = Pipeline(load_image(proj.image)).run(p).metrics

    def test_every_sample_is_held_with_shallow_cuts(self):
        self.assertEqual(len(self.metrics), 8)
        for name, m in self.metrics.items():
            with self.subTest(sample=name):
                self.assertGreaterEqual(m["contain"], AI_MIN_CONTAIN)
                self.assertLessEqual(m["max_cut_mm"], AI_MAX_CUT_MM)
                self.assertGreaterEqual(min(m["clearance_mm"]), AI_MIN_CLEARANCE_MM)


class TestTightPresetOnSamples(unittest.TestCase):
    """F8.1: o photo_tight sem `mask_smooth_keep_bumps` comia saliências em silêncio — no Pi o
    conector inteiro (corte de 17,7 mm, contém 0,98), na trena 3,8 mm, no thermpro o degrau
    lateral (0,56 mm com contém 0,9999). Com ele: contém ≥ 0,9986 e corte ≤ 0,92 mm nas 8."""

    @classmethod
    def setUpClass(cls):
        cls.metrics = {}
        base = presets.preset_params("photo_tight")
        for f in sorted(glob.glob(os.path.join(ROOT, "samples", "*.ptoo.json"))):
            proj = PR.load_project(f)
            per_part = {k: getattr(proj.params, k) for k in PER_PART}
            p = Params().replace(**{**base, **per_part})
            cls.metrics[os.path.basename(f)] = Pipeline(load_image(proj.image)).run(p).metrics
        cls.thermpro = Pipeline(load_image(THERMPRO)).run(Params().replace(**base)).metrics

    def test_it_keeps_bumps(self):
        self.assertTrue(presets.preset_params("photo_tight")["mask_smooth_keep_bumps"])

    def test_every_sample_is_held_without_deep_cuts(self):
        self.assertEqual(len(self.metrics), 8)
        for name, m in self.metrics.items():
            with self.subTest(sample=name):
                self.assertGreaterEqual(m["contain"], TIGHT_MIN_CONTAIN)
                self.assertLessEqual(m["max_cut_mm"], TIGHT_MAX_CUT_MM)

    def test_thermpro_step_is_not_eaten(self):
        self.assertLessEqual(self.thermpro["max_cut_mm"], 0.3)


if __name__ == "__main__":
    unittest.main()
