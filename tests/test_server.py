#!/usr/bin/env python3
# =============================================================================
# test_server.py — o app web local (F2): servidor HTTP/JSON e o painel em dados
# -----------------------------------------------------------------------------
# O servidor sobe de verdade (127.0.0.1, porta livre, numa thread) e é exercitado
# por http.client; a retificação é simulada (cena sintética) para ser rápido. O
# front (JS) não é testado aqui — ele só desenha o que esta API devolve.
# =============================================================================

import dataclasses
import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest

from ptoo import pipeline as PL
from ptoo import presets
from ptoo.imageio import encode_png
from ptoo.pipeline import Params
from ptoo.server import WEB_DIR, App, Server
from tests.test_pipeline import fake_rectify, synthetic_rect_scene

FAST = {"smooth_mm": 2.0, "min_dist_mm": 6.0}


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.rect = synthetic_rect_scene()
        self.png = encode_png(self.rect)
        self.img = os.path.join(self.tmp, "peça.png")
        with open(self.img, "wb") as fh:
            fh.write(self.png)
        self.patch = fake_rectify(self.rect)
        self.patch.start()
        self.srv = Server(App())
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def req(self, method, path, body=None, ctype=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {}
        if host is not None:
            headers["Host"] = host
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
            ctype = ctype or "application/json"
        if ctype:
            headers["Content-Type"] = ctype
        conn.request(method, path, body=body, headers=headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, r.getheader("Content-Type") or "", data

    def jreq(self, method, path, body=None, **kw):
        status, _ctype, data = self.req(method, path, body, **kw)
        return status, json.loads(data.decode("utf-8"))


class TestStaticAndSecurity(ServerCase):
    def test_index_and_assets(self):
        status, ctype, data = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"/web/app.js", data)
        for name, mime in (("app.js", "text/javascript"), ("style.css", "text/css")):
            status, ctype, _ = self.req("GET", f"/web/{name}")
            self.assertEqual(status, 200, name)
            self.assertIn(mime, ctype)

    def test_no_path_traversal(self):
        for path in ("/web/../server.py", "/web/..%2Fserver.py", "/web/missing.js"):
            status, _ = self.jreq("GET", path)
            self.assertEqual(status, 404, path)

    def test_foreign_host_is_refused(self):
        status, doc = self.jreq("GET", "/api/state", host="evil.example:80")
        self.assertEqual((status, doc["error"]["code"]), (403, "bad_host"))
        status, _ = self.jreq("GET", "/api/state", host=f"localhost:{self.port}")
        self.assertEqual(status, 200)

    def test_post_needs_json_content_type(self):
        # Um <form> de outro site só manda text/plain/urlencoded/multipart: é recusado.
        status, doc = self.jreq("POST", "/api/open", b'{"path": "x"}', ctype="text/plain")
        self.assertEqual((status, doc["error"]["code"]), (400, "bad_request"))
        status, doc = self.jreq("POST", "/api/upload", self.png, ctype="text/plain")
        self.assertEqual(status, 400)

    def test_unknown_endpoint(self):
        self.assertEqual(self.jreq("GET", "/api/nope")[0], 404)
        self.assertEqual(self.jreq("POST", "/api/nope", {})[0], 404)

    def test_server_listens_only_on_loopback(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        self.assertTrue(self.srv.url.startswith("http://127.0.0.1:"))


class TestApiFlow(ServerCase):
    def test_open_run_images_save(self):
        status, doc = self.jreq("GET", "/api/state")
        self.assertEqual((status, doc["open"]), (200, False))
        status, info = self.jreq("POST", "/api/open", {"path": self.img})
        self.assertEqual((status, info["kind"], info["name"]), (200, "image", "peça"))
        status, st = self.jreq("POST", "/api/run", {"params": FAST})
        self.assertEqual(status, 200)
        self.assertEqual(st["rectified_size_px"], [400, 400])
        self.assertGreater(st["metrics"]["beziers"], 0)
        for name in ("rectified", "overlay"):
            status, ctype, data = self.req("GET", f"/api/{name}.png")
            self.assertEqual((status, ctype), (200, "image/png"))
            self.assertTrue(data.startswith(b"\x89PNG"))
        status, ctype, data = self.req("GET", "/api/outline.svg")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", ctype)
        status, doc = self.jreq("GET", "/api/state")
        self.assertTrue(doc["default_svg_path"].endswith("peça.svg"))
        self.assertTrue(doc["default_project_path"].endswith("peça.ptoo.json"))
        status, saved = self.jreq("POST", "/api/save", {})
        self.assertEqual(status, 200)
        with open(saved["path"], encoding="utf-8") as fh:
            self.assertEqual(fh.read().encode("utf-8"), data)
        self.assertTrue(os.path.isfile(saved["project"]))
        self.assertTrue(os.path.isfile(saved["overlay"]))
        # reabrir a imagem agora abre o projeto (com o estado já rodado)
        status, got = self.jreq("POST", "/api/open", {"path": self.img})
        self.assertEqual((status, got["kind"]), (200, "project"))
        self.assertEqual(got["state"]["cubics"], st["cubics"])
        self.assertEqual(got["state"]["project"], saved["project"])

    def test_upload_then_save_needs_a_path(self):
        status, info = self.jreq("POST", "/api/upload?name=up.png", self.png,
                                 ctype="application/octet-stream")
        self.assertEqual((status, info["name"], info["image"]), (200, "up", None))
        self.jreq("POST", "/api/run", {"params": FAST})
        status, doc = self.jreq("POST", "/api/save", {})
        self.assertEqual((status, doc["error"]["code"]), (400, "no_path"))
        out = os.path.join(self.tmp, "x.svg")
        status, doc = self.jreq("POST", "/api/save", {"path": out, "name": "x"})
        self.assertEqual((status, doc["project"]), (200, None))   # sem imagem em disco
        self.assertTrue(os.path.exists(out))

    def test_errors_come_back_as_json(self):
        status, doc = self.jreq("POST", "/api/run", {})
        self.assertEqual((status, doc["error"]["code"]), (400, "no_image"))
        status, doc = self.jreq("POST", "/api/open", {"path": os.path.join(self.tmp, "no.jpg")})
        self.assertEqual((status, doc["error"]["code"]), (400, "image_not_found"))
        self.jreq("POST", "/api/open", {"path": self.img})
        status, doc = self.jreq("POST", "/api/run", {"params": {"min_dist_mm": -1}})
        self.assertEqual((status, doc["error"]["code"]), (400, "bad_params"))
        status, doc = self.jreq("GET", "/api/rectified.png")
        self.assertEqual((status, doc["error"]["code"]), (400, "not_run"))
        status, doc = self.jreq("POST", "/api/upload", b"junk", ctype="application/octet-stream")
        self.assertEqual((status, doc["error"]["code"]), (400, "bad_image"))

    def test_edit_goes_through_the_session(self):
        self.jreq("POST", "/api/open", {"path": self.img})
        _, st = self.jreq("POST", "/api/run", {"params": FAST})
        status, st2 = self.jreq("POST", "/api/edit", {"op": "move", "i": 0, "xy": [5.0, -5.0]})
        self.assertEqual(status, 200)
        self.assertTrue(st2["edited"])
        self.assertEqual(st2["pinned"], [0])
        _, st3 = self.jreq("POST", "/api/run", {"params": FAST})   # reaplica o pin
        self.assertEqual(st3["edits"]["pins"], [[5.0, -5.0]])
        status, st4 = self.jreq("POST", "/api/rotate", {"deg": 1.5})
        self.assertEqual((status, st4["edits"]["rot_deg"]), (200, 1.5))
        _, st5 = self.jreq("POST", "/api/clear_constraints", {})
        self.assertEqual((st5["edits"]["pins"], st5["edits"]["rot_deg"]), ([], 1.5))
        status, doc = self.jreq("POST", "/api/rotate", {"deg": "a lot"})
        self.assertEqual((status, doc["error"]["code"]), (400, "bad_request"))

    def test_ai_points_go_through_the_session(self):
        from unittest import mock

        from ptoo import segment_ai as A
        from ptoo.pipeline import Pipeline
        from tests.test_segment_ai import FakeModel
        pl = Pipeline(self.rect)
        pl.run(Params(**FAST))
        truth = pl._memo["segment"][1]["mask"]
        ys, xs = truth.nonzero()
        inside = [float(xs.mean()) * 0.125, -float(ys.mean()) * 0.125, 1]
        with mock.patch.object(A, "get_model", return_value=FakeModel(truth)):
            self.jreq("POST", "/api/open", {"path": self.img})
            _, st = self.jreq("POST", "/api/run", {"params": {**FAST, "method": "ai"}})
            self.assertEqual((st["ai"]["prompt"], st["ai_points"]), ("box", []))
            status, st = self.jreq("POST", "/api/ai_points",
                                   {"points": [inside], "params": {**FAST, "method": "ai"}})
            self.assertEqual((status, st["ai"]["prompt"]), (200, "clicks"))
            self.assertEqual(st["params"]["ai_points"], [inside])
            status, doc = self.jreq("POST", "/api/ai_points", {"points": [[1, 2, 9]]})
            self.assertEqual((status, doc["error"]["code"]), (400, "bad_params"))

    def test_concurrent_runs_are_serialized(self):
        self.jreq("POST", "/api/open", {"path": self.img})
        results = []

        def go(md):
            results.append(self.jreq("POST", "/api/run", {"params": {**FAST, "min_dist_mm": md}}))
        threads = [threading.Thread(target=go, args=(md,)) for md in (3.0, 4.0, 5.0, 6.0)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual([s for s, _ in results], [200] * 4)


class TestUiSpec(unittest.TestCase):
    def test_every_field_is_a_params_field_once(self):
        # menos os cliques da IA, que vêm da ferramenta sobre a foto (F6.3)
        keys = [f["key"] for g in presets.GROUPS for f in g["fields"]]
        params = {f.name for f in dataclasses.fields(Params)}
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), params - {"ai_points"})

    def test_field_methods_are_lists_of_pipeline_methods(self):
        for g in presets.GROUPS:
            for f in g["fields"]:
                if "method" in f:
                    with self.subTest(field=f["key"]):
                        self.assertIsInstance(f["method"], list)
                        self.assertLessEqual(set(f["method"]), set(PL.METHODS))

    def test_choices_match_the_pipeline(self):
        d = Params()
        for g in presets.GROUPS:
            for f in g["fields"]:
                with self.subTest(field=f["key"]):
                    self.assertTrue(f["label"] and f["help"])
                    if f["kind"] == "choice":
                        for value, _label in f["choices"]:
                            Params(**{f["key"]: value})      # válido no Params
                        self.assertIn(getattr(d, f["key"]), [v for v, _ in f["choices"]])
                    if f["kind"] == "number":
                        self.assertLessEqual(f["min"], f["max"])

    def test_presets_are_valid_params(self):
        ids = [p["id"] for p in presets.PRESETS]
        self.assertEqual(ids[0], presets.START_PRESET)     # o app começa nela (F5.3)
        # F9.5: a IA é o ponto de partida (9 de 9 no banco; a foto, 1 de 9) e a foto fica
        # como comparação e reserva quando o modelo não está disponível
        self.assertEqual(presets.preset_params(presets.START_PRESET)["method"], "ai")
        self.assertEqual(presets.FALLBACK_PRESET, "photo_detailed")
        self.assertNotIn("method", presets.preset_params(presets.FALLBACK_PRESET))
        start = presets.preset_params(presets.START_PRESET)
        self.assertEqual({k: v for k, v in start.items() if k != "method"},
                         presets.preset_params(presets.FALLBACK_PRESET))
        self.assertIn("default", ids)                       # = `ptoo run` sem flags
        self.assertEqual(len(ids), len(set(ids)))
        for p in presets.PRESETS:
            with self.subTest(preset=p["id"]):
                Params.from_json(p["params"])
                self.assertTrue(p["label"] and p["help"])

    def test_spec_is_json_with_defaults(self):
        spec = json.loads(json.dumps(presets.ui_spec()))
        self.assertEqual(spec["defaults"], Params().to_json())
        self.assertEqual(spec["contain_limit"], 0.99)
        self.assertEqual(spec["max_cut_limit"], 0.3)
        self.assertEqual(spec["start_preset"], presets.START_PRESET)
        self.assertEqual(spec["fallback_preset"], presets.FALLBACK_PRESET)
        self.assertEqual(presets.preset_params("default"), {})
        with self.assertRaises(KeyError):
            presets.preset_params("nope")

    def test_web_files_exist(self):
        for name in ("index.html", "app.js", "editor.js", "curve.js", "style.css"):
            self.assertTrue(os.path.isfile(os.path.join(WEB_DIR, name)), name)


if __name__ == "__main__":
    unittest.main()
