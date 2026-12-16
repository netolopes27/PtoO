#!/usr/bin/env python3
# =============================================================================
# test_mcp.py — o servidor MCP (mcp_server.py)
# -----------------------------------------------------------------------------
# A. protocolo: JSON-RPC em stdio, negociação de versão, erros, notificações;
# B. ferramentas sobre a sessão, com a cena sintética (rectify falso, sem foto);
# C. a vista: enquadramento, zoom, mapeamento px ↔ mm igual ao desenho;
# D. ponta a ponta: `python -m ptoo mcp` num subprocesso com uma amostra real.
# Nenhum teste baixa o modelo da IA (o da IA usa o modelo falso de test_segment_ai).
# =============================================================================

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from ptoo import mcp_server as M
from ptoo.imageio import encode_png
from ptoo.pipeline import Params
from ptoo.session import Session
from tests.test_pipeline import fake_rectify, synthetic_rect_scene

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def rpc(server, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


def call(server, name, **args):
    """tools/call → (isError, [textos decodificados como JSON quando der], [imagens BGR])."""
    resp = rpc(server, "tools/call", {"name": name, "arguments": args})
    assert "result" in resp, resp
    res = resp["result"]
    texts, images = [], []
    for c in res["content"]:
        if c["type"] == "text":
            try:
                texts.append(json.loads(c["text"]))
            except json.JSONDecodeError:
                texts.append(c["text"])
        else:
            assert c["mimeType"] == "image/jpeg"
            buf = np.frombuffer(base64.b64decode(c["data"]), np.uint8)
            images.append(cv2.imdecode(buf, cv2.IMREAD_COLOR))
    return res["isError"], texts, images


# =============================================================================
# A. PROTOCOLO
# =============================================================================
class TestProtocol(unittest.TestCase):
    def setUp(self):
        self.s = M.McpServer()

    def test_initialize_negotiates_the_version(self):
        r = rpc(self.s, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "t", "version": "0"}})["result"]
        self.assertEqual(r["protocolVersion"], "2025-06-18")
        self.assertEqual(r["serverInfo"]["name"], "ptoo")
        self.assertIn("tools", r["capabilities"])
        self.assertIn("ptoo_view", r["instructions"])
        r = rpc(self.s, "initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual(r["protocolVersion"], M.PROTOCOL_VERSIONS[0])

    def test_ping_and_notifications(self):
        self.assertEqual(rpc(self.s, "ping")["result"], {})
        self.assertIsNone(self.s.handle({"jsonrpc": "2.0",
                                         "method": "notifications/initialized"}))
        self.assertIsNone(self.s.handle_line('{"jsonrpc":"2.0","method":"x"}'))
        self.assertIsNone(self.s.handle_line("   "))

    def test_errors(self):
        self.assertEqual(rpc(self.s, "resources/list")["error"]["code"], M.METHOD_NOT_FOUND)
        doc = json.loads(self.s.handle_line("{not json"))
        self.assertEqual((doc["id"], doc["error"]["code"]), (None, M.PARSE_ERROR))
        self.assertEqual(self.s.handle({"id": 3, "method": "ping"})["error"]["code"],
                         M.INVALID_REQUEST)
        self.assertEqual(self.s.handle({"jsonrpc": "2.0", "id": 4, "method": "ping",
                                        "params": [1]})["error"]["code"], M.INVALID_PARAMS)
        r = rpc(self.s, "tools/call", {"name": "rm_rf", "arguments": {}})
        self.assertEqual(r["error"]["code"], M.INVALID_PARAMS)

    def test_batch_array_gets_an_array(self):
        out = json.loads(self.s.handle_line(json.dumps([
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"}])))
        self.assertEqual([r["id"] for r in out], [1, 2])

    def test_a_bug_in_a_tool_is_an_internal_error_not_a_crash(self):
        with mock.patch.object(M.McpServer, "call_tool", side_effect=RuntimeError("boom")):
            with mock.patch("sys.stderr", io.StringIO()):
                r = rpc(self.s, "tools/call", {"name": "ptoo_status", "arguments": {}})
        self.assertEqual(r["error"]["code"], M.INTERNAL_ERROR)
        self.assertEqual(rpc(self.s, "ping")["result"], {})          # segue vivo

    def test_serve_writes_one_json_line_per_response(self):
        inp = io.BytesIO(b"\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-11-25"}}).encode(),
            b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode()]) + b"\n")
        out = io.BytesIO()
        self.s.serve(inp, out)
        lines = out.getvalue().decode("utf-8").splitlines()
        self.assertEqual([json.loads(x)["id"] for x in lines], [1, 2])

    def test_tool_list_is_well_formed(self):
        tools = rpc(self.s, "tools/list")["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), len(set(names)))
        for t in tools:
            with self.subTest(tool=t["name"]):
                self.assertTrue(t["name"].startswith("ptoo_"))
                self.assertGreater(len(t["description"]), 40)
                sch = t["inputSchema"]
                self.assertEqual(sch["type"], "object")
                for req in sch.get("required", []):
                    self.assertIn(req, sch["properties"])
        edit = next(t for t in tools if t["name"] == "ptoo_edit")
        self.assertEqual(edit["inputSchema"]["properties"]["op"]["enum"], list(Session.EDIT_OPS))

    def test_every_tool_answers_without_an_image(self):
        """Sem nada aberto, toda ferramenta responde (resultado ou isError), nunca erro de
        protocolo — o agente sempre recebe uma mensagem que pode ler."""
        for t in M.TOOLS:
            with self.subTest(tool=t["name"]):
                r = rpc(self.s, "tools/call", {"name": t["name"], "arguments": {}})
                self.assertIn("result", r)

    def test_hints_are_for_real_warning_codes(self):
        src = ""
        for d, _dirs, files in os.walk(os.path.join(ROOT, "ptoo")):
            for f in files:
                if f.endswith(".py") and f != "mcp_server.py":
                    with open(os.path.join(d, f), encoding="utf-8") as fh:
                        src += fh.read()
        codes = set(re.findall(r'(?:warn|Notice)\(\s*"([a-z_]+)"', src))
        self.assertIn("ai_fallback", codes)                 # o aviso da reserva (sessão)
        self.assertEqual(set(M.HINTS) - codes, set())


# =============================================================================
# B. FERRAMENTAS
# =============================================================================
class ToolCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.rect = synthetic_rect_scene()            # peça 20×30 mm em x 15..35, y -10..-40
        self.img = os.path.join(self.tmp, "peça.png")
        with open(self.img, "wb") as fh:
            fh.write(encode_png(self.rect))
        self.patch = fake_rectify(self.rect)
        self.patch.start()
        # abrir roda a IA (o default) — com um modelo falso que acha a peça como a
        # segmentação da foto
        from ptoo import segment_ai as A
        from ptoo.pipeline import Pipeline
        from tests.test_segment_ai import FakeModel
        pl = Pipeline(self.rect)
        pl.run(Params(method="photo"))
        self.model = FakeModel(pl._memo["segment"][1]["mask"])
        self.model_patch = mock.patch.object(A, "get_model", return_value=self.model)
        self.model_patch.start()
        self.s = M.McpServer()

    def tearDown(self):
        self.model_patch.stop()
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def open(self, **kw):
        err, (doc,), _ = call(self.s, "ptoo_open", path=self.img, **kw)
        self.assertFalse(err, doc)
        return doc


class TestStaleCode(unittest.TestCase):
    """O servidor MCP roda o código que importou ao subir; editar `ptoo/` depois não muda
    nada até reconectar — e o agente achava que testava o código novo."""

    def test_fingerprint_sees_an_edit_to_a_module(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.makedirs(os.path.join(tmp, "fit"))
        for rel in ("a.py", os.path.join("fit", "b.py"), "notes.txt"):
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")
        before = M.code_fingerprint(tmp)
        self.assertEqual(M.code_fingerprint(tmp), before)
        with open(os.path.join(tmp, "notes.txt"), "w", encoding="utf-8") as fh:
            fh.write("not code\n")                              # só .py conta
        self.assertEqual(M.code_fingerprint(tmp), before)
        with open(os.path.join(tmp, "fit", "b.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 22\n")
        self.assertNotEqual(M.code_fingerprint(tmp), before)

    def test_every_tool_reply_warns_while_the_code_on_disk_is_newer(self):
        s = M.McpServer()
        rpc(s, "initialize", {"protocolVersion": M.PROTOCOL_VERSIONS[0]})
        resp = rpc(s, "tools/call", {"name": "ptoo_status", "arguments": {}})
        self.assertEqual(len(resp["result"]["content"]), 1)
        with mock.patch.object(M, "code_fingerprint", return_value=("changed",)):
            resp = rpc(s, "tools/call", {"name": "ptoo_status", "arguments": {}})
            self.assertTrue(resp["result"]["isError"])        # erro também avisa
            content = resp["result"]["content"]
            self.assertEqual(len(content), 2)
            self.assertTrue(content[0]["text"].startswith("not_run"))   # a resposta intacta
            self.assertTrue(content[1]["text"].startswith("stale_code:"))
            self.assertIn("reconnect", content[1]["text"])
            self.assertTrue(content[1]["text"].isascii())


class TestTools(ToolCase):
    def test_open_falls_back_to_the_photo_when_the_model_is_unavailable(self):
        from ptoo import segment_ai as A
        with mock.patch.object(A, "get_model",
                               side_effect=A.ModelUnavailableError("offline")):
            doc = self.open()
        self.assertEqual(doc["params"], {"method": "photo"})
        (w,) = [w for w in doc["warnings"] if w["code"] == "ai_fallback"]
        self.assertIn("offline", w["message"])
        self.assertTrue(w["hint"])

    def test_open_runs_the_defaults_and_summarizes_briefly(self):
        doc = self.open()
        self.assertEqual(doc["opened"], "image")
        self.assertEqual(doc["image"], self.img)
        self.assertNotIn("params", doc)                     # nada fora dos defaults
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["part_mm"], [20.0, 30.0])
        self.assertLess(doc["max_cut_mm"], 0.3)
        self.assertNotIn("warnings", doc)
        x0, y0, x1, y1 = doc["bbox_mm"]
        self.assertAlmostEqual(x1 - x0, 20.0, delta=0.5)
        self.assertAlmostEqual(y1 - y0, 30.0, delta=0.5)
        for gone in ("silhouette", "metrics", "can_undo", "edited", "rot_deg"):
            self.assertNotIn(gone, doc)                     # resumo, não o estado inteiro

    def test_open_with_params(self):
        doc = self.open(params={"min_dist_mm": 4.0})
        self.assertEqual(doc["params"], {"min_dist_mm": 4.0})

    def test_run_changes_only_what_is_given(self):
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_run", params={"min_dist_mm": 5.0})
        self.assertEqual(doc["params"], {"min_dist_mm": 5.0})
        _, (doc,), _ = call(self.s, "ptoo_run", params={"shadow": "off"})
        self.assertEqual(doc["params"], {"min_dist_mm": 5.0, "shadow": "off"})   # o resto ficou
        _, (same,), _ = call(self.s, "ptoo_run")                     # sem nada: o resumo
        self.assertEqual(same, doc)
        err, (msg,), _ = call(self.s, "ptoo_run", params={"min_dist_mm": -1})
        self.assertTrue(err)
        self.assertTrue(msg.startswith("bad_params"))
        err, (msg,), _ = call(self.s, "ptoo_run", params={"no_such": 1})
        self.assertTrue(err)

    def test_measurements_show_pocket_minus_part(self):
        doc = self.open(params={"part_length_mm": 30.0, "part_width_mm": 20.0})
        self.assertEqual(doc["params"], {"part_length_mm": 30.0, "part_width_mm": 20.0})
        self.assertLess(max(abs(d - 0.4) for d in doc["vs_measured_mm"]), 0.3)   # + folga
        self.assertTrue(doc["ok"])
        # cabe, mas sem a folga (0,2 por lado): não está ok
        long_ = max(doc["pocket_mm"])
        _, (doc,), _ = call(self.s, "ptoo_run", params={"part_length_mm": round(long_ - 0.05, 2)})
        self.assertFalse(doc["ok"])
        (w,) = [w for w in doc["warnings"] if w["code"] == "pocket_smaller_than_measured"]
        self.assertIn("clearance", w["message"])
        self.assertIn("ai_points", w["hint"])
        _, (doc,), _ = call(self.s, "ptoo_run", params={"part_length_mm": 33.0})
        self.assertFalse(doc["ok"])                     # o pocket não cabe a peça medida
        # a curva editada também é julgada contra a medida
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[25.0, -25.0])
        self.assertTrue(any(w["code"] == "pocket_smaller_than_measured"
                            for w in doc["warnings"]))

    def test_run_schema_describes_every_param(self):
        props = next(t for t in M.TOOLS if t["name"] == "ptoo_run")["inputSchema"][
            "properties"]["params"]["properties"]
        self.assertEqual(set(props), set(Params().to_json()) - {"ai_points", "height_points"})
        self.assertEqual(props["method"]["enum"], ["ai", "photo", "trace"])
        self.assertEqual(props["method"]["default"], "ai")
        self.assertIn("tighter", props["min_dist_mm"]["description"])
        for k, d in props.items():
            with self.subTest(param=k):
                self.assertTrue(d["description"])
                self.assertIn("default", d)

    def test_errors_are_readable_results(self):
        err, (msg,), _ = call(self.s, "ptoo_run")
        self.assertTrue(err)
        self.assertTrue(msg.startswith("no_image") or msg.startswith("not_run"), msg)
        err, (msg,), _ = call(self.s, "ptoo_open", path=os.path.join(self.tmp, "no.jpg"))
        self.assertTrue((err, msg.startswith("image_not_found")))

    def test_edit_status_undo(self):
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        self.assertEqual(len(st["node_list"]), st["nodes"])
        self.assertEqual(st["node_list"][0][0], 0)
        self.assertEqual(st["image"], self.img)
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[10.0, -5.0])
        self.assertTrue(doc["edited"])
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        self.assertEqual(st["node_list"][0], [0, 10.0, -5.0, "pin"])
        _, (doc,), _ = call(self.s, "ptoo_edit", op="undo")
        self.assertNotIn("edited", doc)
        err, (msg,), _ = call(self.s, "ptoo_edit", op="move", i=999, xy=[0, 0])
        self.assertTrue(err)
        err, (msg,), _ = call(self.s, "ptoo_edit", op="explode")
        self.assertTrue((err, msg.startswith("bad_request")))

    def test_summary_counts_pins_and_lines_right_after_the_edit(self):
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[14.5, -9.5])
        self.assertEqual((doc["pins"], doc.get("lines")), (1, None))
        _, (doc,), _ = call(self.s, "ptoo_edit", op="straighten", i=1, j=2)
        self.assertEqual(doc["lines"], 1)
        _, (doc,), _ = call(self.s, "ptoo_edit", op="undo")
        self.assertEqual((doc["pins"], doc.get("lines")), (1, None))
        _, (doc,), _ = call(self.s, "ptoo_run", params={"min_dist_mm": 5.0})
        self.assertEqual(doc["pins"], 1)                 # o pin segue valendo no re-run

    def test_edits_that_renumber_the_nodes_say_so(self):
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        a, b = st["node_list"][2][1:3], st["node_list"][3][1:3]
        mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
        _, (doc,), _ = call(self.s, "ptoo_edit", op="insert", segment=2, xy=mid)
        self.assertEqual(doc["new_node"], 3)
        self.assertIn("renumbered", doc["note"])
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[14.5, -9.5])
        self.assertNotIn("note", doc)
        _, (doc,), _ = call(self.s, "ptoo_edit", op="delete", i=3)
        self.assertIn("renumbered", doc["note"])
        self.assertNotIn("new_node", doc)

    def test_numbers_are_rounded_inside_nested_objects(self):
        self.assertEqual(M._r({"shape": "rect", "r": 1.5, "infl": 4.55e-06, "v": [1.23456]}, 2),
                         {"shape": "rect", "r": 1.5, "infl": 0.0, "v": [1.23]})

    def test_texts_say_what_matters(self):
        self.assertIn("method ai", M.HINTS["humble_active"])
        self.assertIn("bigger", M.HINTS["photo_tilted"])            # a paralaxe infla
        text = M.INSTRUCTIONS.lower()
        for word in ("symmetric", "caliper", "max_cut_mm", "parallax", "both sides",
                     "segmentation", "ai_fallback"):
            self.assertIn(word, text)

    def test_a_hint_comes_once_per_connection(self):
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[25.0, -25.0])
        (w,) = [w for w in doc["warnings"] if w["code"] == "pocket_undercontained"]
        self.assertIn("min_dist_mm", w["hint"])
        self.assertFalse(doc["ok"])
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[25.5, -25.0])
        (w,) = [w for w in doc["warnings"] if w["code"] == "pocket_undercontained"]
        self.assertNotIn("hint", w)                       # o agente já leu a dica

    def test_cut_warning_carries_a_hint(self):
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        n = [q[1:3] for q in st["node_list"]]
        cx, cy = sum(q[0] for q in n) / len(n), sum(q[1] for q in n) / len(n)
        x, y = n[0]
        k = 2.0 / ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0,
                            xy=[x - k * (x - cx), y - k * (y - cy)])
        self.assertFalse(doc["ok"])
        self.assertGreater(doc["max_cut_mm"], 0.5)
        (w,) = [w for w in doc["warnings"] if w["code"] == "pocket_cuts_part"]
        self.assertIn("ptoo_view", w["hint"])
        self.assertIn("measurement", w["hint"])

    def test_run_rotates_and_clears_pins(self):
        self.open()
        call(self.s, "ptoo_edit", op="toggle_pin", i=2)
        _, (doc,), _ = call(self.s, "ptoo_run", rot_deg=1.5)
        self.assertEqual((doc["rot_deg"], doc["pins"]), (1.5, 1))
        _, (doc,), _ = call(self.s, "ptoo_run", clear_pins=True)
        self.assertEqual((doc["rot_deg"], doc.get("pins")), (1.5, None))

    def test_run_ai_points(self):
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_run", ai_points=[[25.0, -25.0, 1]])
        self.assertNotIn("params", doc)                  # a IA é o default; cliques no `ai`
        self.assertEqual(doc["ai"]["points"], [[25.0, -25.0, 1]])
        _, (doc,), _ = call(self.s, "ptoo_run", params={"method": "photo"})
        self.assertEqual(doc["params"], {"method": "photo"})
        self.assertNotIn("ai", doc)
        _, (doc,), _ = call(self.s, "ptoo_run", ai_points=[])    # volta à IA, caixa automática
        self.assertNotIn("points", doc["ai"])
        self.assertNotIn("rescued", doc["ai"])           # o modelo falso não para dentro
        # a caixa resgatada pela diferença ao papel e os apêndices aparecem no resumo
        st = self.s.session.state()
        st["ai"] = {**st["ai"], "rescued": ["top", "bottom"], "appendages": 1}
        self.assertEqual(M.summary(st)["ai"]["rescued"], ["top", "bottom"])
        self.assertEqual(M.summary(st)["ai"]["appendages"], 1)
        # F8.3: a pose da câmera, curta (altura, inclinação e de onde veio a focal)
        self.assertNotIn("camera", M.summary(st))
        st["camera"] = {"height_mm": 410.04, "nadir_mm": [116.0, -73.0], "tilt_deg": 1.27,
                        "focal_px": 2658.0, "focal_from": "exif"}
        self.assertEqual(M.summary(st)["camera"],
                         {"height_mm": 410, "tilt_deg": 1.3, "focal": "exif"})
        # e a paralaxe corrigida: a altura usada, quanto encolheu e de onde veio o z
        self.assertNotIn("parallax", M.summary(st))
        st["parallax"] = {"scale": 0.97389, "z_mm": 11.905, "source": "measured",
                          "height_mm": 456.0, "focal": "exif"}
        self.assertEqual(M.summary(st)["parallax"],
                         {"z_mm": 11.9, "shrink_pct": 2.61, "from": "measured"})
        err, (msg,), _ = call(self.s, "ptoo_run", ai_points=[[1, 2, 7]])
        self.assertTrue((err, msg.startswith("bad_params")))

    def test_run_height_points(self):
        # F8.4: na tela (o referencial do ptoo_view), como os cliques da IA
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_run", height_points=[[35.0, -25.0, 7.5]])
        self.assertNotIn("params", doc)                  # fora dos parâmetros mudados
        self.assertEqual(self.s.session.state()["height_points"], [[35.0, -25.0, 7.5]])
        # com a câmera, o resumo da paralaxe traz cada ponto com a face que ele pegou
        st = self.s.session.state()
        st["parallax"] = {"scale": 1.0, "z_mm": 0.0, "source": "points", "height_mm": 410.0,
                          "focal": "exif", "points": [{"at": [35.0, -25.0], "z_mm": 7.5,
                                                       "edge_mm": 28.04}]}
        self.assertEqual(M.summary(st)["parallax"]["points"], [[35.0, -25.0, 7.5, 28.0]])
        err, (msg,), _ = call(self.s, "ptoo_run", height_points=[[1, 2, 0]])
        self.assertTrue(err)
        self.assertTrue(msg.startswith("bad_params"))

    def test_save_is_explicit(self):
        self.open()
        call(self.s, "ptoo_run", params={"min_dist_mm": 5.0})
        self.assertEqual(sorted(os.listdir(self.tmp)), ["peça.png"])   # nada gravado ainda
        err, (doc,), _ = call(self.s, "ptoo_save")
        self.assertFalse(err)
        self.assertEqual(sorted(os.listdir(self.tmp)),
                         ["_overlay_peça.png", "peça.png", "peça.ptoo.json", "peça.svg"])
        self.assertTrue(doc["saved"]["project"].endswith("peça.ptoo.json"))
        self.assertTrue(doc["ok"])
        out = os.path.join(self.tmp, "sub", "x.svg")
        _, (doc,), _ = call(self.s, "ptoo_save", svg_path=out)
        self.assertEqual(doc["saved"]["path"], out)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "sub", "_overlay_x.png")))
        # reabrir a imagem abre o projeto salvo
        _, (doc,), _ = call(self.s, "ptoo_open", path=self.img)
        self.assertEqual((doc["opened"], doc["params"]["min_dist_mm"]), ("project", 5.0))


class TestBatch(ToolCase):
    def setUp(self):
        super().setUp()
        self.dir = os.path.join(self.tmp, "lote")
        os.makedirs(self.dir)
        for name in ("a.png", "b.png", "_overlay_a.png"):
            shutil.copy(self.img, os.path.join(self.dir, name))
        with open(os.path.join(self.dir, "c.jpg"), "wb") as fh:
            fh.write(b"not an image")
        with open(os.path.join(self.dir, "notes.txt"), "w") as fh:
            fh.write("x")

    def test_folder(self):
        self.open(params={"min_dist_mm": 4.0})
        err, (doc,), _ = call(self.s, "ptoo_batch", folder=self.dir)
        self.assertFalse(err)
        # com folder, a pasta vai uma vez e cada linha leva só o nome do arquivo
        self.assertEqual(doc["folder"], os.path.normpath(self.dir))
        self.assertEqual([r["file"] for r in doc["rows"]], ["a.png", "b.png", "c.jpg"])
        a, b, c = doc["rows"]
        self.assertEqual((a["ok"], a["part_mm"]), (True, [20.0, 30.0]))
        self.assertNotIn("project", a)
        self.assertFalse(c["ok"])
        self.assertTrue(c["error"].startswith("image_not_found"))
        self.assertEqual(doc["needs_attention"], ["c.jpg"])
        self.assertNotIn("a.svg", os.listdir(self.dir))
        _, (st,), _ = call(self.s, "ptoo_status")                    # sessão intacta
        self.assertEqual((st["image"], st["params"]["min_dist_mm"]), (self.img, 4.0))

    def test_paths_with_wildcards_save_and_projects(self):
        err, (doc,), _ = call(self.s, "ptoo_batch", paths=[os.path.join(self.dir, "*.png")],
                              params={"min_dist_mm": 5.0}, save=True)
        self.assertFalse(err)
        self.assertEqual(doc["count"], 3)                  # a lista explícita leva o _overlay_
        self.assertNotIn("folder", doc)
        a = doc["rows"][1]
        self.assertEqual(a["file"], os.path.normpath(os.path.join(self.dir, "a.png")))
        self.assertEqual(a["saved"], os.path.normpath(os.path.join(self.dir, "a.svg")))
        self.assertIn("a.ptoo.json", os.listdir(self.dir))
        _, (doc,), _ = call(self.s, "ptoo_batch", paths=[os.path.join(self.dir, "a.png")])
        self.assertTrue(doc["rows"][0]["project"])

    def test_bad_arguments(self):
        for args in ({}, {"folder": self.dir, "paths": ["x"]}, {"folder": "/no/such/dir"},
                     {"paths": "a.png"}, {"paths": [os.path.join(self.dir, "*.gif")]}):
            with self.subTest(args=args):
                err, (msg,), _ = call(self.s, "ptoo_batch", **args)
                self.assertTrue(err)
                self.assertTrue(msg.startswith("bad_request"), msg)


# =============================================================================
# C. A VISTA
# =============================================================================
MAPPING = (r"x_mm = (\S+) \+ \(col \+ 0\.5\) / (\S+); "
           r"y_mm = (\S+) - \(row \+ 0\.5\) / (\S+)")


class TestView(ToolCase):
    def view(self, **kw):
        err, (info,), (img,) = call(self.s, "ptoo_view", **kw)
        self.assertFalse(err, info)
        self.assertEqual(list(img.shape[1::-1]), info["image_px"])
        return info, img

    def test_frames_the_part_by_default_and_gives_the_legend_once(self):
        self.open()
        info, img = self.view()
        x0, y0, x1, y1 = info["region_mm"]                 # a ordem do bbox_mm
        self.assertAlmostEqual(x0, 15.0 - M.VIEW_MARGIN_MM, delta=0.5)
        self.assertAlmostEqual(y0, -40.0 - M.VIEW_MARGIN_MM, delta=0.5)
        self.assertAlmostEqual(y1, -10.0 + M.VIEW_MARGIN_MM, delta=0.5)
        self.assertEqual(info["nodes"]["drawn"], info["nodes"]["labelled"])
        self.assertGreater(info["nodes"]["drawn"], 3)
        self.assertIn("cyan", info["legend"])
        info, img = self.view(whole=True)
        self.assertEqual((info["image_px"], info["px_per_mm"]), ([400, 400], 8.0))
        self.assertNotIn("legend", info)

    def test_region_zoom_and_limits(self):
        self.open()
        info, _ = self.view(region=[35.0, -10.0, 30.0, -15.0], max_px=2000)     # qualquer ordem
        self.assertEqual(info["region_mm"], [30.0, -15.0, 35.0, -10.0])
        self.assertEqual(info["px_per_mm"], 64.0)                   # zoom máximo 8× o pixel
        info, _ = self.view(region=[0, 0, 50, -50], max_px=200)
        self.assertEqual(info["image_px"], [200, 200])
        for bad in ([1, 2, 3], [200, -200, 300, -300], ["a", 1, 2, 3]):
            with self.subTest(region=bad):
                err, (msg,), _ = call(self.s, "ptoo_view", region=bad)
                self.assertTrue((err, msg.startswith("bad_request")))
        err, _, _ = call(self.s, "ptoo_view", what="xray")
        self.assertTrue(err)

    def test_mask_and_photo(self):
        self.open()
        for what in ("mask", "photo"):
            info, _ = self.view(what=what)
            self.assertIsNone(info["nodes"])

    def test_ai_clicks_are_drawn_where_they_were_given(self):
        self.open()
        call(self.s, "ptoo_run", ai_points=[[25.0, -25.0, 1], [5.0, -45.0, 0]])
        img, info = M.render_view(self.s.session, "check", [0.0, -50.0, 40.0, -5.0],
                                  show_nodes=False, grid=False)
        self.assertEqual(info["ai_points"], 2)
        self.assertIn("AI click", info["legend"])
        m = re.match(MAPPING, info["mapping"])
        ax, ppm, ay = float(m[1]), float(m[2]), float(m[3])
        for (x, y), bgr in (((25.0, -25.0), M.AI_POS_BGR), ((5.0, -45.0), M.AI_NEG_BGR)):
            c, r = round((x - ax) * ppm - 0.5), round((ay - y) * ppm - 0.5)
            near = img[r - 4:r + 5, c - 4:c + 5].astype(int)
            self.assertTrue(np.all(np.abs(near - bgr) < 60, axis=2).any(), (x, y))
        info, _ = self.view(what="photo")
        self.assertNotIn("ai_points", info)

    def test_height_points_are_drawn(self):
        self.open()
        call(self.s, "ptoo_run", height_points=[[35.0, -25.0, 7.5]])
        img, info = M.render_view(self.s.session, "check", [0.0, -50.0, 40.0, -5.0],
                                  show_nodes=False, grid=False)
        self.assertEqual(info["height_points"], 1)
        self.assertIn("height point", info["legend"])
        m = re.match(MAPPING, info["mapping"])
        ax, ppm, ay = float(m[1]), float(m[2]), float(m[3])
        c, r = round((35.0 - ax) * ppm - 0.5), round((ay + 25.0) * ppm - 0.5)
        near = img[r - 5:r + 6, c - 5:c + 6].astype(int)
        self.assertTrue(np.all(np.abs(near - M.HEIGHT_BGR) < 60, axis=2).any())

    def test_the_mapping_text_matches_the_drawing(self):
        """O texto diz onde cada mm cai na imagem; o ciano tem de estar lá (zoom 8×)."""
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        img, info = M.render_view(self.s.session, "check", [13.0, -8.0, 22.0, -17.0],
                                  max_px=2048, show_nodes=False, grid=False)
        m = re.match(MAPPING, info["mapping"])
        ax, ppm, ay = float(m[1]), float(m[2]), float(m[3])
        cyan = np.all(np.abs(img.astype(int) - (255, 229, 0)) < 60, axis=2)
        hits = 0
        for _i, x, y, *_ in st["node_list"]:
            col, row = (x - ax) * ppm - 0.5, (ay - y) * ppm - 0.5
            if 3 <= col < img.shape[1] - 3 and 3 <= row < img.shape[0] - 3:
                c, r = round(col), round(row)
                self.assertTrue(cyan[r - 2:r + 3, c - 2:c + 3].any(), (x, y, col, row))
                hits += 1
        self.assertGreater(hits, 0)


# =============================================================================
# D. PONTA A PONTA (stdio de verdade)
# =============================================================================
class TestStdio(unittest.TestCase):
    def test_python_m_ptoo_mcp(self):
        sample = os.path.join(ROOT, "samples", "case_usb.jpg")
        if not os.path.isfile(sample):
            self.skipTest("samples/case_usb.jpg is missing")
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "ptoo_open", "arguments": {"path": sample}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "ptoo_view", "arguments": {}}},
        ]
        env = {**os.environ, "PTOO_MODEL_DIR": tempfile.mkdtemp()}      # nunca baixa nada
        p = subprocess.run([sys.executable, "-m", "ptoo", "mcp"], cwd=ROOT, env=env,
                           input="".join(json.dumps(m) + "\n" for m in msgs).encode("utf-8"),
                           capture_output=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        lines = p.stdout.decode("utf-8").splitlines()
        out = [json.loads(x) for x in lines]                  # o stdout é SÓ protocolo
        self.assertEqual([o["id"] for o in out], [1, 2, 3, 4])
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(out[1]["result"]["tools"]), len(M.TOOLS))
        res = out[2]["result"]
        self.assertFalse(res["isError"], res)
        doc = json.loads(res["content"][0]["text"])
        self.assertEqual(doc["opened"], "project")
        self.assertTrue(doc["ok"])
        self.assertEqual([c["type"] for c in out[3]["result"]["content"]], ["image", "text"])
        self.assertIn(b"MCP server on stdio", p.stderr)


if __name__ == "__main__":
    unittest.main()
