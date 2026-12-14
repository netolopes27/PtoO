#!/usr/bin/env python3
# =============================================================================
# test_project.py — o arquivo de projeto `.ptoo.json` (F4.1)
# -----------------------------------------------------------------------------
# Salvar e reabrir tem de devolver a MESMA sessão: parâmetros, restrições e a
# curva que estava na tela (bit a bit — WYSIWYG entre sessões).
# =============================================================================

import json
import os
import shutil

from ptoo import project as PR
from ptoo.pipeline import Edits, Params
from ptoo.session import Session, SessionError
from tests.test_cli import run_cli
from tests.test_session import FAST, SessionCase


def _text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _json(path):
    return json.loads(_text(path))


class TestProjectFile(SessionCase):
    def make(self, **kw):
        base = dict(image=self.img, name="peça", params=Params.from_json(FAST),
                    edits=Edits(pins=[(1.0, 2.0)]))
        base.update(kw)
        return PR.Project(**base)

    def test_paths(self):
        self.assertTrue(PR.is_project_path("a/b.PTOO.json"))
        self.assertFalse(PR.is_project_path("a/b.json"))
        self.assertEqual(PR.project_path(os.path.join("x", "foto.jpg")),
                         os.path.join("x", "foto.ptoo.json"))

    def test_roundtrip_with_relative_image(self):
        path = os.path.join(self.tmp, "peça.ptoo.json")
        PR.save_project(path, self.make())
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual((doc["format"], doc["version"]), (PR.FORMAT, PR.VERSION))
        self.assertEqual(doc["image"], "peça.png")            # relativo ao projeto
        self.assertEqual(doc["params"], Params.from_json(FAST).to_json())   # completo
        pj = PR.load_project(path)
        self.assertEqual(pj.image, os.path.normpath(self.img))
        self.assertEqual(pj.edits.pins, ((1.0, 2.0),))
        self.assertIsNone(pj.curve)
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_errors(self):
        def err(code, text):
            path = os.path.join(self.tmp, "x.ptoo.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            with self.assertRaises(PR.ProjectError) as cm:
                PR.load_project(path)
            self.assertEqual(cm.exception.code, code)
            self.assertNotRegex(cm.exception.message, "[ãõçáéíóúâêôà]")
            return cm.exception.message
        with self.assertRaises(PR.ProjectError) as cm:
            PR.load_project(os.path.join(self.tmp, "none.ptoo.json"))
        self.assertEqual(cm.exception.code, "project_not_found")
        err("bad_project", "{not json")
        err("bad_project", json.dumps({"format": "other", "version": 1}))
        self.assertIn("newer", err("bad_project", json.dumps(
            {"format": PR.FORMAT, "version": PR.VERSION + 1, "image": "a.png"})))
        err("bad_project", json.dumps({"format": PR.FORMAT, "version": 1}))
        err("bad_project", json.dumps({"format": PR.FORMAT, "version": 1, "image": "a.png",
                                       "params": {"clearance": 1}}))
        doc = self.make().to_json(self.tmp)
        doc["curve"] = {"nodes": [[0, 0]] * 3, "tan": [[1, 0]] * 3,
                        "cubics": [[[0, 0]] * 4] * 2}
        err("bad_project", json.dumps(doc))


class TestSessionProject(SessionCase):
    def edit_some(self):
        p = self.st["nodes"][2]
        self.s.edit({"op": "move", "i": 2, "xy": [p[0] + 0.6, p[1] - 0.3]})
        a, b = self.s.state()["nodes"][6], self.s.state()["nodes"][7]
        return self.s.edit({"op": "insert", "segment": 6,
                            "xy": [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]})

    def test_save_writes_svg_and_project_and_reopens_the_same_session(self):
        before = self.edit_some()
        self.assertEqual(before["free_edits"], 1)
        info = self.s.save()
        self.assertTrue(info["path"].endswith("peça.svg"))
        self.assertTrue(info["project"].endswith("peça.ptoo.json"))
        self.assertEqual(self.s.state()["project"], info["project"])
        other = Session()
        st = other.open_project(info["project"])
        self.assertEqual(st["cubics"], before["cubics"])            # bit a bit
        self.assertEqual(st["free_edits"], 1)
        self.assertEqual(st["params"], before["params"])
        self.assertEqual(st["edits"]["pins"], self.s.constraints()["pins"])
        self.assertEqual(other.svg("x"), self.s.svg("x"))
        self.assertEqual(st["project"], info["project"])
        doc = _json(info["project"])
        self.assertEqual(doc["svg"], "peça.svg")
        self.assertEqual(doc["metrics"]["beziers"], len(before["cubics"]))

    def test_unedited_project_has_no_curve(self):
        out = self.s.save_project()
        doc = _json(out["project"])
        self.assertNotIn("curve", doc)
        self.assertEqual(Session().open_project(out["project"])["cubics"], self.st["cubics"])

    def test_project_folder_can_move(self):
        self.edit_some()
        self.s.save()
        moved = os.path.join(self.tmp, "moved")
        os.makedirs(moved)
        for f in ("peça.png", "peça.ptoo.json"):
            shutil.copy(os.path.join(self.tmp, f), moved)
        st = Session().open_project(os.path.join(moved, "peça.ptoo.json"))
        self.assertEqual(st["image"], os.path.join(moved, "peça.png"))
        self.assertEqual(st["cubics"], self.s.state()["cubics"])

    def test_open_path_prefers_the_project_next_to_the_image(self):
        s2 = Session()
        self.assertEqual(s2.open_path(self.img)["kind"], "image")
        self.edit_some()
        self.s.save()
        got = Session().open_path(self.img)
        self.assertEqual(got["kind"], "project")
        self.assertTrue(got["state"]["edited"])

    def test_missing_image_and_uploads(self):
        out = self.s.save_project()["project"]
        os.remove(self.img)
        with self.assertRaises(SessionError) as cm:          # a mensagem traz o caminho (ç)
            Session().open_project(out)
        self.assertEqual(cm.exception.code, "image_not_found")
        junk = os.path.join(self.tmp, "notes.txt")
        with open(junk, "w", encoding="utf-8") as fh:
            fh.write("hello")
        self.assertError("bad_project", Session().open_project, junk)       # não é projeto
        up = Session()
        up.open_bytes(self._png_bytes(), name="up.png")
        up.run(FAST)
        self.assertError("no_path", up.save_project)
        self.assertError("no_path", up.save)
        info = up.save(os.path.join(self.tmp, "up.svg"))
        self.assertIsNone(info["project"])

    def _png_bytes(self):
        from ptoo.imageio import encode_png
        return encode_png(self.rect)


class TestRunCliProject(SessionCase):
    """`ptoo run` com projeto (a retificação simulada do SessionCase vale aqui também:
    a CLI roda no mesmo processo)."""

    def test_run_image_writes_a_project_and_never_overwrites_one(self):
        code, out, err = run_cli(["run", self.img, "--min-dist", "6", "--smooth-mm", "2"])
        self.assertEqual(code, 0, err)
        pj = os.path.join(self.tmp, "peça.ptoo.json")
        self.assertIn(f"project {pj}", out)
        doc = _json(pj)
        self.assertEqual(doc["params"]["min_dist_mm"], 6.0)
        self.assertEqual(doc["svg"], "peça.svg")
        before = _text(pj)
        code, out, err = run_cli(["run", self.img, "--min-dist", "3"])
        self.assertEqual(code, 0, err)
        self.assertIn("was not changed", err)
        self.assertEqual(_text(pj), before)
        os.remove(pj)
        code, _, err = run_cli(["run", self.img, "--no-project"])
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(pj))

    def test_run_project_uses_its_curve_or_reapplies_its_edits(self):
        p = self.st["nodes"][2]
        pin = [p[0] + 0.6, p[1] - 0.3]
        self.s.edit({"op": "move", "i": 2, "xy": pin})
        saved = self.s.save()
        svg_before = _text(saved["path"])
        os.remove(saved["path"])
        project_before = _text(saved["project"])
        code, out, err = run_cli(["run", saved["project"], "--json", "--no-overlay"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["svg"], saved["path"])
        self.assertEqual(_text(saved["path"]), svg_before)   # WYSIWYG
        self.assertIsNone(doc["project"])                     # F9.4: nada a gravar nele
        self.assertEqual(_text(saved["project"]), project_before)
        # com uma flag: só aquele parâmetro muda e o pin continua
        code, out, err = run_cli(["run", saved["project"], "--json", "--no-overlay",
                                  "--min-dist", "5"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["params"]["min_dist_mm"], 5.0)
        self.assertEqual(doc["params"]["smooth_mm"], FAST["smooth_mm"])
        self.assertEqual(doc["edits"]["pins"], [pin])
        # F9.4: o projeto de entrada só é regravado com --save-project (rodar um projeto
        # de samples/ para olhar regravava o projeto, duas vezes no mesmo dia)
        self.assertIsNone(doc["project"])
        self.assertEqual(_text(saved["project"]), project_before)
        self.assertIn("--save-project", err)
        code, out, err = run_cli(["run", saved["project"], "--json", "--no-overlay",
                                  "--min-dist", "5", "--save-project"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["project"], saved["project"])
        self.assertEqual(_json(saved["project"])["params"]["min_dist_mm"], 5.0)

    def test_save_project_needs_a_project(self):
        code, _, err = run_cli(["run", self.img, "--save-project"])
        self.assertEqual(code, 2)
        self.assertIn("--save-project", err)

    def test_run_missing_project(self):
        code, _, err = run_cli(["run", os.path.join(self.tmp, "none.ptoo.json")])
        self.assertEqual(code, 2)
        self.assertIn("ERROR: cannot read project", err)


class TestV1SidecarInSession(SessionCase):
    def write_sidecar(self, doc):
        path = PR.v1_adjust_path(self.img)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return path

    def test_first_run_applies_the_v1_sidecar(self):
        p = self.st["nodes"][3]
        pin = [p[0] + 0.5, p[1]]
        self.write_sidecar({"rot_deg": 0.0, "pan_mm": 0.4, "center": None, "pins": [pin]})
        s = Session()
        s.open(self.img)
        st = s.run(FAST)
        self.assertEqual(st["edits"]["pins"], [pin])
        codes = [n["code"] for n in st["notices"]]
        self.assertIn("v1_adjust_imported", codes)
        self.assertIn("v1_pan_ignored", codes)
        st = s.run(FAST)                       # o reajuste segue com o pin, sem repetir o aviso
        self.assertEqual(st["edits"]["pins"], [pin])
        self.assertNotIn("v1_adjust_imported", [n["code"] for n in st["notices"]])
        self.assertEqual(s.run(FAST, {})["edits"]["pins"], [])     # edits explícito vence

    def test_project_wins_over_the_sidecar(self):
        self.s.save_project()
        self.write_sidecar({"pins": [[0.0, 0.0]]})
        st = Session().open_path(self.img)["state"]
        self.assertEqual(st["edits"]["pins"], [])

    def test_unreadable_sidecar_is_reported_and_skipped(self):
        path = PR.v1_adjust_path(self.img)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        s = Session()
        s.open(self.img)
        st = s.run(FAST)
        self.assertEqual(st["edits"]["pins"], [])
        self.assertIn("v1_adjust_unreadable", [n["code"] for n in st["notices"]])


class TestRunCurveIsNotStored(SessionCase):
    def test_project_of_an_unedited_constrained_run_has_no_curve(self):
        p = self.st["nodes"][3]
        self.s.edit({"op": "move", "i": 3, "xy": [p[0] + 0.5, p[1]]})
        self.s.run(FAST)                       # curva do run, com o pin, sem edição nova
        out = self.s.save_project()["project"]
        doc = _json(out)
        self.assertNotIn("curve", doc)
        self.assertEqual(len(doc["edits"]["pins"]), 1)
        self.assertEqual(Session().open_project(out)["cubics"], self.s.state()["cubics"])



class TestSaveWritesCheckOverlay(SessionCase):
    def test_save_writes_the_overlay_of_the_current_curve(self):
        info = self.s.save()
        self.assertEqual(info["overlay"], os.path.join(self.tmp, "_overlay_peça.png"))
        with open(info["overlay"], "rb") as fh:
            first = fh.read()
        self.assertTrue(first.startswith(b"\x89PNG"))
        p = self.st["nodes"][3]
        self.s.edit({"op": "move", "i": 3, "xy": [p[0] + 3.0, p[1]]})
        info = self.s.save()
        with open(info["overlay"], "rb") as fh:
            self.assertNotEqual(fh.read(), first)           # mostra a curva EDITADA
        self.assertNotEqual(self.s.check_overlay_png(), self.s.overlay_png())
        up = Session()
        up.open_bytes(self._png(), name="up.png")
        up.run(FAST)
        out = up.save(os.path.join(self.tmp, "o", "up.svg"))
        self.assertTrue(os.path.isfile(out["overlay"]))
        self.assertTrue(out["overlay"].endswith("_overlay_up.png"))

    def _png(self):
        from ptoo.imageio import encode_png
        return encode_png(self.rect)



class TestRunCliPreset(SessionCase):
    def test_preset_is_the_same_as_its_flags_and_flags_win(self):
        from ptoo import presets
        code, _, err = run_cli(["run", self.img, "--preset", "photo_fine", "--min-dist", "3",
                                "--no-overlay"])
        self.assertEqual(code, 0, err)
        got = _json(os.path.join(self.tmp, "peça.ptoo.json"))["params"]
        want = Params().replace(**{**presets.preset_params("photo_fine"),
                                   "min_dist_mm": 3.0}).to_json()
        self.assertEqual(got, want)

    def test_unknown_preset_is_a_usage_error(self):
        code, _, err = run_cli(["run", self.img, "--preset", "nope"])
        self.assertEqual(code, 2)
        self.assertIn("photo_detailed", err)
