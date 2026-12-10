#!/usr/bin/env python3
# =============================================================================
# test_js.py — roda os testes do front (`node --test tests/js/`) dentro da suíte
# -----------------------------------------------------------------------------
# A cópia JS da geometria de edição (ptoo/web/curve.js) é conferida contra os
# mesmos vetores que o Python (tests/golden/editcurve_vectors.json — D4). Sem node
# instalado o teste é pulado (o app em si não precisa de node).
# =============================================================================

import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class TestNode(unittest.TestCase):
    def test_node_tests_pass(self):
        proc = subprocess.run([NODE, "--test", os.path.join("tests", "js")], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-2000:])
        self.assertRegex(proc.stdout, r"# pass [1-9]|ℹ pass [1-9]")


if __name__ == "__main__":
    unittest.main()
