#!/usr/bin/env python3
# =============================================================================
# test_mcp.py — o servidor MCP (F7, mcp_server.py)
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
from ptoo import presets as PS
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
        self.assertTrue(codes)
        # e os avisos do próprio servidor (F9.5: ai_fallback), emitidos por `_warn`
        with open(os.path.join(ROOT, "ptoo", "mcp_server.py"), encoding="utf-8") as fh:
            codes |= set(re.findall(r'\b_warn\(\s*"([a-z_]+)"', fh.read()))
        self.assertEqual(set(M.HINTS) - codes, set())

    def test_describe_params_is_the_panel(self):
        err, (doc,), _ = call(self.s, "ptoo_describe_params")
        self.assertFalse(err)
        keys = [f["key"] for f in doc["fields"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), set(Params().to_json()) - {"ai_points"})
        self.assertEqual([p["id"] for p in doc["presets"]], [p["id"] for p in PS.PRESETS])
        method = next(f for f in doc["fields"] if f["key"] == "method")
        self.assertEqual(method["choices"], ["photo", "trace", "ai"])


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
        # F9.5: abrir roda a IA (a predefinição inicial) — com um modelo falso que acha a
        # peça como a segmentação da foto
        from ptoo import segment_ai as A
        from ptoo.pipeline import Pipeline
        from tests.test_segment_ai import FakeModel
        pl = Pipeline(self.rect)
        pl.run(Params())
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
    """F9.4: o servidor MCP roda o código que importou ao subir; editar `ptoo/` depois não
    muda nada até reconectar — e o agente achava que testava o código novo."""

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
        resp = rpc(s, "tools/call", {"name": "ptoo_describe_params", "arguments": {}})
        self.assertEqual(len(resp["result"]["content"]), 1)
        with mock.patch.object(M, "code_fingerprint", return_value=("changed",)):
            resp = rpc(s, "tools/call", {"name": "ptoo_describe_params", "arguments": {}})
            content = resp["result"]["content"]
            self.assertEqual(len(content), 2)
            json.loads(content[0]["text"])                    # a resposta segue intacta
            self.assertTrue(content[1]["text"].startswith("stale_code:"))
            self.assertIn("reconnect", content[1]["text"])
            self.assertTrue(content[1]["text"].isascii())
            resp = rpc(s, "tools/call", {"name": "ptoo_status", "arguments": {}})
            self.assertTrue(resp["result"]["isError"])        # erro também avisa
            self.assertTrue(resp["result"]["content"][-1]["text"].startswith("stale_code:"))


class TestTools(ToolCase):
    def test_open_falls_back_to_the_photo_when_the_model_is_unavailable(self):
        from ptoo import segment_ai as A
        with mock.patch.object(A, "get_model",
                               side_effect=A.ModelUnavailableError("offline")):
            doc = self.open()
        self.assertNotIn("method", doc["params"])                   # a foto
        self.assertEqual(doc["params"], {k: v for k, v in
                                         PS.preset_params(PS.FALLBACK_PRESET).items()
                                         if Params().to_json()[k] != v})
        codes = [w["code"] for w in doc["warnings"]]
        self.assertIn("ai_fallback", codes)
        w = doc["warnings"][codes.index("ai_fallback")]
        self.assertIn("offline", w["message"])
        self.assertTrue(w["hint"])
        # pedir a IA de propósito (preset) continua sendo erro: nada de trocar calado
        with mock.patch.object(A, "get_model",
                               side_effect=A.ModelUnavailableError("offline")):
            err, (msg,), _ = call(self.s, "ptoo_open", path=self.img, preset=PS.START_PRESET)
        self.assertTrue(err)
        self.assertTrue(msg.startswith("ai_model_unavailable"))

    def test_open_runs_the_start_preset_and_summarizes(self):
        doc = self.open()
        self.assertEqual((doc["opened"], doc["name"]), ("image", "peça"))
        self.assertEqual(doc["params"], {k: v for k, v in
                                         PS.preset_params(PS.START_PRESET).items()
                                         if Params().to_json()[k] != v})
        m = doc["metrics"]
        self.assertEqual((m["mode"], m["part_mm"]), ("pocket", [20.0, 30.0]))
        self.assertTrue(m["contains_ok"])
        self.assertLess(m["max_cut_mm"], 0.3)              # F8.1
        self.assertTrue(m["cut_ok"])
        self.assertEqual(doc["warnings"], [])
        x0, y0, x1, y1 = doc["bbox_mm"]
        self.assertAlmostEqual(x1 - x0, 20.0, delta=0.5)
        self.assertAlmostEqual(y1 - y0, 30.0, delta=0.5)
        self.assertNotIn("silhouette", doc)              # resumo, não o estado inteiro

    def test_open_with_preset_and_params(self):
        doc = self.open(preset="default", params={"min_dist_mm": 4.0})
        self.assertEqual(doc["params"], {"min_dist_mm": 4.0})
        err, (msg,), _ = call(self.s, "ptoo_open", path=self.img, preset="nope")
        self.assertTrue(err)
        self.assertIn("photo_detailed", msg)

    def test_run_changes_only_what_is_given(self):
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_run", params={"min_dist_mm": 5.0})
        self.assertEqual(doc["params"]["min_dist_mm"], 5.0)
        self.assertEqual(doc["params"]["shadow"], "remove")          # o resto ficou
        _, (doc,), _ = call(self.s, "ptoo_run", preset="default")
        self.assertEqual(doc["params"], {})
        err, (msg,), _ = call(self.s, "ptoo_run", params={"min_dist_mm": -1})
        self.assertTrue(err)
        self.assertTrue(msg.startswith("bad_params"))
        err, (msg,), _ = call(self.s, "ptoo_run", params={"no_such": 1})
        self.assertTrue(err)

    def test_errors_are_readable_results(self):
        err, (msg,), _ = call(self.s, "ptoo_run")
        self.assertTrue(err)
        self.assertTrue(msg.startswith("not_run"))
        err, (msg,), _ = call(self.s, "ptoo_open", path=os.path.join(self.tmp, "no.jpg"))
        self.assertTrue((err, msg.startswith("image_not_found")))

    def test_edit_status_undo(self):
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        self.assertEqual(len(st["node_list"]), st["nodes"])
        self.assertEqual(st["node_list"][0]["i"], 0)
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[10.0, -5.0])
        self.assertTrue(doc["edited"])
        self.assertFalse(doc["metrics"]["contains_ok"] and doc["warnings"])
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        self.assertEqual(st["node_list"][0], {"i": 0, "xy": [10.0, -5.0], "pinned": True})
        _, (doc,), _ = call(self.s, "ptoo_edit", op="undo")
        self.assertFalse(doc["edited"])
        err, (msg,), _ = call(self.s, "ptoo_edit", op="move", i=999, xy=[0, 0])
        self.assertTrue(err)
        err, (msg,), _ = call(self.s, "ptoo_edit", op="explode")
        self.assertTrue((err, msg.startswith("bad_request")))

    def test_summary_counts_pins_lines_and_redo_right_after_the_edit(self):
        # F7.3: o pin de um `move` só aparecia no resumo depois de um re-run
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[14.5, -9.5])
        self.assertEqual((doc["pins"], doc.get("lines")), (1, None))
        _, (doc,), _ = call(self.s, "ptoo_edit", op="straighten", i=1, j=2)
        self.assertEqual(doc["lines"], 1)
        _, (doc,), _ = call(self.s, "ptoo_edit", op="undo")
        self.assertTrue(doc["can_redo"])
        self.assertEqual((doc["pins"], doc.get("lines")), (1, None))
        _, (doc,), _ = call(self.s, "ptoo_run", params={"min_dist_mm": 5.0})
        self.assertEqual(doc["pins"], 1)                 # o pin segue valendo no re-run
        self.assertNotIn("can_redo", doc)

    def test_edits_that_renumber_the_nodes_say_so(self):
        # F7.3: depois de insert/delete/straighten os números da vista mudam
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        a, b = st["node_list"][2]["xy"], st["node_list"][3]["xy"]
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

    def test_humble_hint_points_to_the_ai(self):
        # F7.3: no multímetro claro o humble_active era o único sinal de que a clássica
        # perdeu um pedaço da peça; a saída foi a IA
        self.assertIn("ptoo_ai_points", M.HINTS["humble_active"])
        self.assertIn("segmented", M.INSTRUCTIONS)

    def test_instructions_ask_before_the_hard_work(self):
        # F8.1: peça fabricada é simétrica e a foto engana (perspectiva): o agente pergunta
        # antes (simetria, medidas de paquímetro) e julga também pelo corte máximo.
        text = M.INSTRUCTIONS.lower()
        for word in ("symmetric", "caliper", "max_cut_mm", "perspective", "both sides"):
            self.assertIn(word, text)

    def test_parallax_makes_the_outline_bigger(self):
        # A paralaxe infla o contorno (o topo da peça projeta para fora); o texto dizia o oposto.
        self.assertNotIn("small", M.HINTS["photo_tilted"])
        self.assertIn("bigger", M.HINTS["photo_tilted"])

    def test_undercontained_warning_carries_a_hint(self):
        self.open()
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0, xy=[25.0, -25.0])
        w = [w for w in doc["warnings"] if w["code"] == "pocket_undercontained"]
        self.assertEqual(len(w), 1)
        self.assertIn("min_dist_mm", w[0]["hint"])

    def test_cut_warning_carries_a_hint(self):
        # F8.1: um nó puxado 2 mm para dentro corta a peça; o resumo diz quanto e onde.
        doc = self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        n = st["node_list"]
        cx = sum(q["xy"][0] for q in n) / len(n)
        cy = sum(q["xy"][1] for q in n) / len(n)
        x, y = n[0]["xy"]
        k = 2.0 / ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
        _, (doc,), _ = call(self.s, "ptoo_edit", op="move", i=0,
                            xy=[x - k * (x - cx), y - k * (y - cy)])
        self.assertFalse(doc["metrics"]["cut_ok"])
        self.assertGreater(doc["metrics"]["max_cut_mm"], 0.5)
        (w,) = [w for w in doc["warnings"] if w["code"] == "pocket_cuts_part"]
        self.assertIn("ptoo_view", w["hint"])
        self.assertIn("measure", w["hint"])

    def test_rotate_and_clear_constraints(self):
        self.open()
        call(self.s, "ptoo_edit", op="toggle_pin", i=2)
        _, (doc,), _ = call(self.s, "ptoo_rotate", deg=1.5)
        self.assertEqual((doc["rot_deg"], doc["pins"]), (1.5, 1))
        _, (doc,), _ = call(self.s, "ptoo_clear_constraints")
        self.assertEqual((doc["rot_deg"], doc.get("pins")), (1.5, None))

    def test_ai_points(self):
        from ptoo import segment_ai as A
        from ptoo.pipeline import Pipeline
        from tests.test_segment_ai import FakeModel
        pl = Pipeline(self.rect)
        pl.run(Params())
        truth = pl._memo["segment"][1]["mask"]
        self.open()
        with mock.patch.object(A, "get_model", return_value=FakeModel(truth)):
            _, (doc,), _ = call(self.s, "ptoo_ai_points", points=[[25.0, -25.0, 1]])
            self.assertEqual((doc["params"]["method"], doc["ai"]["prompt"]), ("ai", "clicks"))
            self.assertEqual(doc["ai"]["points"], [[25.0, -25.0, 1]])
            # F7.3: os cliques só no bloco `ai` (no referencial da tela); em params eles
            # vinham repetidos, sem o giro e ainda presentes depois de voltar à foto
            self.assertNotIn("ai_points", doc["params"])
            _, (doc,), _ = call(self.s, "ptoo_run", params={"method": "photo"})
            self.assertNotIn("ai_points", doc["params"])
            self.assertNotIn("ai", doc)
            _, (doc,), _ = call(self.s, "ptoo_ai_points", points=[])
            self.assertEqual(doc["ai"]["prompt"], "box")
            self.assertNotIn("rescued", doc["ai"])           # o modelo falso não para dentro
            # F9.2: a caixa resgatada pela diferença ao papel aparece no resumo
            st = self.s.session.state()
            st["ai"] = {**st["ai"], "rescued": ["top", "bottom"]}
            self.assertEqual(M.summary(st)["ai"]["rescued"], ["top", "bottom"])
            self.assertNotIn("appendages", M.summary(st)["ai"])
            # F9.3: apêndices que o modelo confirmou também aparecem
            st["ai"] = {**st["ai"], "appendages": 1}
            self.assertEqual(M.summary(st)["ai"]["appendages"], 1)
            err, (msg,), _ = call(self.s, "ptoo_ai_points", points=[[1, 2, 7]])
            self.assertTrue((err, msg.startswith("bad_params")))

    def test_save_is_explicit(self):
        self.open()
        call(self.s, "ptoo_run", params={"min_dist_mm": 5.0})
        self.assertEqual(sorted(os.listdir(self.tmp)), ["peça.png"])   # nada gravado ainda
        err, (doc,), _ = call(self.s, "ptoo_save")
        self.assertFalse(err)
        self.assertEqual(sorted(os.listdir(self.tmp)),
                         ["_overlay_peça.png", "peça.png", "peça.ptoo.json", "peça.svg"])
        self.assertTrue(doc["saved"]["project"].endswith("peça.ptoo.json"))
        out = os.path.join(self.tmp, "sub", "x.svg")
        _, (doc,), _ = call(self.s, "ptoo_save", svg_path=out, project=False, overlay=False)
        self.assertEqual((doc["saved"]["path"], doc["saved"]["project"]), (out, None))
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
        # F7.3: com folder, a pasta vai uma vez e cada linha leva só o nome do arquivo
        self.assertEqual(doc["folder"], os.path.normpath(self.dir))
        self.assertEqual([r["file"] for r in doc["rows"]], ["a.png", "b.png", "c.jpg"])
        a, b, c = doc["rows"]
        self.assertEqual((a["ok"], a["opened"], a["part_mm"]), (True, "image", [20.0, 30.0]))
        self.assertEqual((c["ok"], c["error"]), (False, "image_not_found"))
        self.assertEqual(doc["needs_attention"], ["c.jpg"])
        self.assertFalse(doc["saved"])
        self.assertNotIn("a.svg", os.listdir(self.dir))
        _, (st,), _ = call(self.s, "ptoo_status")                    # sessão intacta
        self.assertEqual((st["name"], st["params"]["min_dist_mm"]), ("peça", 4.0))

    def test_paths_with_wildcards_save_and_projects(self):
        err, (doc,), _ = call(self.s, "ptoo_batch",
                              paths=[os.path.join(self.dir, "*.png")], preset="default",
                              params={"min_dist_mm": 5.0}, save=True)
        self.assertFalse(err)
        self.assertEqual(doc["count"], 3)                  # a lista explícita leva o _overlay_
        self.assertNotIn("folder", doc)
        a = doc["rows"][1]
        self.assertEqual(a["file"], os.path.normpath(os.path.join(self.dir, "a.png")))
        self.assertEqual(a["saved"], os.path.normpath(os.path.join(self.dir, "a.svg")))
        self.assertIn("a.svg", os.listdir(self.dir))
        self.assertIn("a.ptoo.json", os.listdir(self.dir))
        _, (doc,), _ = call(self.s, "ptoo_batch", paths=[os.path.join(self.dir, "a.png")])
        self.assertEqual(doc["rows"][0]["opened"], "project")

    def test_bad_arguments(self):
        for args in ({}, {"folder": self.dir, "paths": ["x"]}, {"folder": "/no/such/dir"},
                     {"paths": "a.png"}, {"folder": self.dir, "preset": "nope"},
                     {"paths": [os.path.join(self.dir, "*.gif")]}):
            with self.subTest(args=args):
                err, (msg,), _ = call(self.s, "ptoo_batch", **args)
                self.assertTrue(err)
                self.assertTrue(msg.startswith("bad_request"), msg)


# =============================================================================
# C. A VISTA
# =============================================================================
class TestView(ToolCase):
    def view(self, **kw):
        err, (info,), (img,) = call(self.s, "ptoo_view", **kw)
        self.assertFalse(err, info)
        self.assertEqual(list(img.shape[1::-1]), info["image_px"])
        return info, img

    def test_frames_the_part_by_default(self):
        self.open()
        info, img = self.view()
        x0, y0, x1, y1 = info["region_mm"]                 # a ordem do bbox_mm (F7.3)
        self.assertAlmostEqual(x0, 15.0 - M.VIEW_MARGIN_MM, delta=0.5)
        self.assertAlmostEqual(y0, -40.0 - M.VIEW_MARGIN_MM, delta=0.5)
        self.assertAlmostEqual(y1, -10.0 + M.VIEW_MARGIN_MM, delta=0.5)
        self.assertEqual(info["nodes"]["drawn"], info["nodes"]["labelled"])
        self.assertGreater(info["nodes"]["drawn"], 3)
        self.assertIn("cyan", info["legend"])
        info, img = self.view(whole=True)
        self.assertEqual((info["image_px"], info["px_per_mm"]), ([400, 400], 8.0))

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
        # F7.3: o agente não via onde os seus cliques tinham caído
        from ptoo import segment_ai as A
        from ptoo.pipeline import Pipeline
        from tests.test_segment_ai import FakeModel
        pl = Pipeline(self.rect)
        pl.run(Params())
        self.open()
        with mock.patch.object(A, "get_model",
                               return_value=FakeModel(pl._memo["segment"][1]["mask"])):
            call(self.s, "ptoo_ai_points", points=[[25.0, -25.0, 1], [5.0, -45.0, 0]])
        info, img = self.view(region=[0.0, -50.0, 40.0, -5.0], nodes=False, grid=False)
        self.assertEqual(info["ai_points"], 2)
        self.assertIn("AI click", info["legend"])
        m = re.match(r"x_mm = (\S+) \+ \(col \+ 0\.5\) / (\S+); "
                     r"y_mm = (\S+) - \(row \+ 0\.5\) / (\S+)", info["mapping"])
        ax, ppm, ay = float(m[1]), float(m[2]), float(m[3])
        for (x, y), bgr in (((25.0, -25.0), M.AI_POS_BGR), ((5.0, -45.0), M.AI_NEG_BGR)):
            c, r = round((x - ax) * ppm - 0.5), round((ay - y) * ppm - 0.5)
            near = img[r - 4:r + 5, c - 4:c + 5].astype(int)
            self.assertTrue(np.all(np.abs(near - bgr) < 60, axis=2).any(), (x, y))
        info, _ = self.view(what="photo")
        self.assertNotIn("ai_points", info)

    def test_the_mapping_text_matches_the_drawing(self):
        """O texto diz onde cada mm cai na imagem; o ciano tem de estar lá (zoom 8×)."""
        self.open()
        _, (st,), _ = call(self.s, "ptoo_status", nodes=True)
        info, img = self.view(region=[13.0, -8.0, 22.0, -17.0], nodes=False, grid=False,
                              max_px=2048)
        m = re.match(r"x_mm = (\S+) \+ \(col \+ 0\.5\) / (\S+); "
                     r"y_mm = (\S+) - \(row \+ 0\.5\) / (\S+)", info["mapping"])
        ax, ppm, ay = float(m[1]), float(m[2]), float(m[3])
        cyan = np.all(np.abs(img.astype(int) - (255, 229, 0)) < 60, axis=2)
        hits = 0
        for p in st["node_list"]:
            x, y = p["xy"]
            col, row = (x - ax) * ppm - 0.5, (ay - y) * ppm - 0.5
            if 3 <= col < img.shape[1] - 3 and 3 <= row < img.shape[0] - 3:
                c, r = round(col), round(row)
                self.assertTrue(cyan[r - 2:r + 3, c - 2:c + 3].any(), (p, col, row))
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
        self.assertTrue(doc["metrics"]["contains_ok"])
        self.assertEqual([c["type"] for c in out[3]["result"]["content"]], ["image", "text"])
        self.assertIn(b"MCP server on stdio", p.stderr)


if __name__ == "__main__":
    unittest.main()
