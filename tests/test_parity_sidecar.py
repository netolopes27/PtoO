#!/usr/bin/env python3
# =============================================================================
# test_parity_sidecar.py — paridade com a v1 COM o sidecar .adjust.json (F4.2)
# -----------------------------------------------------------------------------
# Golden: tests/golden/v1_sidecar_metrics.json, gerado rodando a v1 congelada nas
# amostras que tinham sidecar (one_blade, pi_up, zoerax), com o sidecar ao lado da
# foto. O conteúdo do sidecar está DENTRO do golden (`adjust`), então o teste não
# depende dos arquivos em samples/. A v2 roda a mesma receita com as restrições
# vindas do importador (project.edits_from_v1_adjust) e tem de bater:
# métricas dentro da tolerância de impressão e o `d` do SVG byte a byte. Como no
# test_parity, a v1 rodou no OpenCV 4.13: a comparação usa os warps da v1
# (tests/v1_warps.py); o pipeline de verdade no OpenCV 5 vai no golden da v2.
# =============================================================================

import hashlib
import json
import os
import re
import shutil
import tempfile
import unittest

from ptoo import project as PR
from ptoo.imageio import load_image
from ptoo.pipeline import Pipeline
from ptoo.session import Session
from tests.test_parity import ROOT, TOL_CONTAIN, TOL_MM, params_from_v1_args
from tests.v1_warps import v1_warps

GOLDEN = os.path.join(ROOT, "tests", "golden", "v1_sidecar_metrics.json")


def load_cases():
    with open(GOLDEN, encoding="utf-8") as fh:
        return json.load(fh)["cases"]


class TestImporter(unittest.TestCase):
    def test_every_golden_sidecar_imports(self):
        for name, case in load_cases().items():
            with self.subTest(case=name):
                edits, notes = PR.edits_from_v1_adjust(case["adjust"])
                self.assertEqual(len(edits.pins), len(case["adjust"]["pins"]))
                self.assertEqual(len(edits.segments), len(case["adjust"].get("segments", [])))
                self.assertEqual(edits.rot_deg, case["adjust"]["rot_deg"])
                self.assertEqual(notes, [])                  # pan_mm = 0 nos três

    def test_pan_is_dropped_with_a_note(self):
        edits, notes = PR.edits_from_v1_adjust({"rot_deg": 0, "pan_mm": 1.5, "center": None,
                                                "pins": [[1, 2]]})
        self.assertEqual(edits.pins, ((1.0, 2.0),))
        self.assertEqual(len(notes), 1)
        self.assertIn("pan", notes[0])

    def test_bad_sidecars(self):
        for doc in ([], {"rot_deg": 2.0}, {"pins": [[1]]},
                    {"segments": [{"a": [0, 0], "b": [1, 1], "cubic": [[0, 0]]}]}):
            with self.subTest(doc=doc), self.assertRaises(PR.ProjectError) as cm:
                PR.edits_from_v1_adjust(doc)
            self.assertEqual(cm.exception.code, "bad_project")

    # Equivalentes de leitura dos testes de sidecar da v1 (test_constraints.py); os de
    # ida-e-volta não se aplicam: a v2 grava projetos, não sidecars (test_project.py).
    def test_legacy_sidecars(self):
        e, _ = PR.edits_from_v1_adjust({"rot_deg": 1.5, "pan_mm": 0.0, "center": [3, 4]})
        self.assertEqual((e.rot_deg, e.center, e.pins, e.segments), (1.5, (3.0, 4.0), (), ()))
        e, notes = PR.edits_from_v1_adjust({"rot_deg": 0.0, "pan_mm": 0.7})   # só pan: sem center
        self.assertTrue(e.is_empty)
        self.assertEqual(len(notes), 1)
        seg = {"a": [0, 0], "b": [3, 0], "line": True, "cubic": [[0, 0], [1, 0], [2, 0], [3, 0]]}
        e, _ = PR.edits_from_v1_adjust({"segments": [seg]})                  # só segmentos
        self.assertFalse(e.is_empty)
        self.assertEqual(e.segments[0]["line"], True)

    def test_missing_or_corrupt_file(self):
        import tempfile
        d = tempfile.mkdtemp()
        try:
            with self.assertRaises(PR.ProjectError) as cm:
                PR.import_v1_adjust(os.path.join(d, "x.adjust.json"))
            self.assertEqual(cm.exception.code, "project_not_found")
            bad = os.path.join(d, "y.adjust.json")
            with open(bad, "w", encoding="utf-8") as fh:
                fh.write("{oops")
            with self.assertRaises(PR.ProjectError) as cm:
                PR.import_v1_adjust(bad)
            self.assertEqual(cm.exception.code, "bad_project")
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)

    def test_paths(self):
        self.assertEqual(PR.v1_adjust_path(os.path.join("a", "x.jpg")),
                         os.path.join("a", "x.adjust.json"))


class TestParityWithV1Sidecar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases()
        cls.results = {}
        cls.session_svg = {}
        cls.tmp = tempfile.mkdtemp()
        for name, case in cls.cases.items():
            edits, _ = PR.edits_from_v1_adjust(case["adjust"])
            img = load_image(os.path.join(ROOT, case["image"]))
            params = params_from_v1_args(case["v1_args"])
            with v1_warps(case["image"]):
                cls.results[name] = Pipeline(img).run(params, edits)
            # o caminho do usuário: foto + sidecar numa pasta, a sessão aplica sozinha
            photo = os.path.join(cls.tmp, name + os.path.splitext(case["image"])[1])
            shutil.copyfile(os.path.join(ROOT, case["image"]), photo)
            with open(PR.v1_adjust_path(photo), "w", encoding="utf-8") as fh:
                json.dump(case["adjust"], fh)
            ses = Session()
            ses.open(photo)
            with v1_warps(case["image"]):
                ses.run(params)
            cls.session_svg[name] = ses.svg(name)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_metrics_match_v1(self):
        for name, case in self.cases.items():
            m = self.results[name].metrics
            with self.subTest(case=name):
                self.assertEqual(case["exit_code"], 0)
                self.assertEqual((m["mode"], m["beziers"]), (case["mode"], case["beziers"]))
                for key in ("obj_mm", "pocket_mm", "clearance_mm"):
                    for want, got in zip(case[key], m[key]):
                        self.assertLessEqual(abs(want - got), TOL_MM, f"{key}: {m[key]}")
                self.assertLessEqual(abs(case["contain"] - m["contain"]), TOL_CONTAIN)

    def test_only_zoerax_touches_the_edge_of_the_white_area(self):
        """A zoerax encosta ~21 mm na borda de baixo da área branca (medido na F5.4): o aviso
        sai só para ela; as métricas acima seguem iguais às da v1 (é só um aviso)."""
        for name, res in self.results.items():
            got = [n.data["sides"] for n in res.notices if n.code == "outline_at_image_edge"]
            with self.subTest(case=name):
                if name == "zoerax":
                    self.assertEqual(list(got[0]), ["bottom"])
                    self.assertAlmostEqual(got[0]["bottom"], 21.0, delta=2.0)
                else:
                    self.assertEqual(got, [])

    def test_emitted_curve_is_byte_identical_to_v1(self):
        for name, case in self.cases.items():
            for how, svg in (("pipeline", self.results[name].svg(name)),
                             ("session", self.session_svg[name])):
                with self.subTest(case=name, via=how):
                    d = re.findall(r' d="([^"]+)"', svg)
                    self.assertEqual(hashlib.sha256(d[0].encode("utf-8")).hexdigest(),
                                     case["svg_d_sha256"])


if __name__ == "__main__":
    unittest.main()
