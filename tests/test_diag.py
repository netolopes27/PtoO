#!/usr/bin/env python3
# =============================================================================
# test_diag.py — avisos estruturados (ptoo.diag)
# -----------------------------------------------------------------------------
# design.md §Sessão: avisos saem com CÓDIGO (não só texto) para a sessão devolvê-los em
# JSON ao app, à CLI e ao MCP. Sem coletor ativo, o aviso vai para o stderr
# como na v1 (`WARNING: …`).
# =============================================================================

import contextlib
import io
import threading
import unittest

from ptoo import diag


class TestDiag(unittest.TestCase):
    def test_collect_captures_structured_warnings(self):
        with diag.collect() as notes:
            diag.warn("photo_tilted", "Photo is ~7° off nadir.", tilt_deg=7.2)
        self.assertEqual(len(notes), 1)
        n = notes[0]
        self.assertEqual((n.code, n.message, n.data), ("photo_tilted", "Photo is ~7° off nadir.",
                                                       {"tilt_deg": 7.2}))
        self.assertEqual(n.to_json(), {"code": "photo_tilted", "message": "Photo is ~7° off nadir.",
                                       "data": {"tilt_deg": 7.2}})

    def test_without_collector_prints_to_stderr(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            diag.warn("x", "Something odd.")
        self.assertEqual(err.getvalue(), "WARNING: Something odd.\n")

    def test_nested_collectors_are_isolated(self):
        with diag.collect() as outer:
            diag.warn("a", "A")
            with diag.collect() as inner:
                diag.warn("b", "B")
            diag.warn("c", "C")
        self.assertEqual([n.code for n in outer], ["a", "c"])
        self.assertEqual([n.code for n in inner], ["b"])

    def test_collectors_are_per_thread(self):
        # O servidor do app é multithread: um pedido não pode ver avisos de outro.
        seen = {}

        def worker(tag):
            with diag.collect() as notes:
                diag.warn(tag, tag)
            seen[tag] = [n.code for n in notes]

        ts = [threading.Thread(target=worker, args=(t,)) for t in ("t1", "t2")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(seen, {"t1": ["t1"], "t2": ["t2"]})


if __name__ == "__main__":
    unittest.main()
