#!/usr/bin/env python3
# =============================================================================
# test_no_v1.py — a v2 roda sem `v1/` (design.md §Regras, checagem de fim de fase)
# -----------------------------------------------------------------------------
# Duas camadas:
#   1. Estática: nenhum arquivo da v2 (código, testes, front, dados de teste)
#      cita um caminho dentro de `v1/` nem importa um módulo da v1.
#   2. Real: a árvore da v2 é replicada (hardlinks) numa pasta temporária SEM
#      `v1/` e a suíte roda lá dentro num subprocesso — tem de ficar verde.
# Apagar `v1/` não pode quebrar nada; este teste prova isso a cada rodada.
# =============================================================================

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THIS = os.path.abspath(__file__)
# Pastas da v2 cujo conteúdo é varrido (o que existir).
V2_DIRS = ("ptoo", "tests")
SCANNED_EXT = (".py", ".js", ".mjs", ".html", ".css", ".json")
# Fora da cópia: a própria v1, o git, o venv e os rascunhos.
SKIP_TOP = {"v1", ".git", ".venv", "scratch", ".claude"}
NESTED_ENV = "PTOO_NO_V1_NESTED"     # evita recursão: a rodada na cópia pula a camada 2

V1_PATH = re.compile(r"(?<![\w.])v1[/\\]")   # v1/ ou v1\ (separador do Windows)
V1_MODULES = re.compile(
    r"^\s*(?:import|from)\s+(photo_to_outline|calibration_target|make_calibration_target"
    r"|outline_editor|geom)\b", re.M)


def _v2_files():
    for d in V2_DIRS:
        for base, dirs, files in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for f in files:
                path = os.path.join(base, f)
                if f.endswith(SCANNED_EXT) and os.path.abspath(path) != THIS:
                    yield path


class TestNoV1References(unittest.TestCase):
    def test_no_path_into_v1(self):
        offenders = []
        for path in _v2_files():
            with open(path, encoding="utf-8-sig") as fh:
                for n, line in enumerate(fh, 1):
                    if V1_PATH.search(line):
                        offenders.append(f"{os.path.relpath(path, ROOT)}:{n}: {line.strip()}")
        self.assertEqual(offenders, [], "v2 cita caminhos dentro de v1/")

    def test_no_import_of_v1_modules(self):
        offenders = []
        for path in _v2_files():
            if not path.endswith(".py"):
                continue
            with open(path, encoding="utf-8-sig") as fh:
                for m in V1_MODULES.finditer(fh.read()):
                    offenders.append(f"{os.path.relpath(path, ROOT)}: {m.group(0).strip()}")
        self.assertEqual(offenders, [], "v2 importa módulos da v1 (use ptoo.*)")


def _link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


@unittest.skipIf(os.environ.get(NESTED_ENV), "rodada aninhada (já dentro da cópia sem v1/)")
class TestSuiteRunsWithoutV1(unittest.TestCase):
    def test_suite_green_in_a_tree_without_v1(self):
        with tempfile.TemporaryDirectory(prefix="ptoo_no_v1_") as tmp:
            for name in os.listdir(ROOT):
                if name in SKIP_TOP:
                    continue
                src, dst = os.path.join(ROOT, name), os.path.join(tmp, name)
                if os.path.isdir(src):
                    shutil.copytree(src, dst, copy_function=_link_or_copy,
                                    ignore=shutil.ignore_patterns("__pycache__"))
                else:
                    _link_or_copy(src, dst)
            self.assertFalse(os.path.exists(os.path.join(tmp, "v1")))
            env = dict(os.environ, **{NESTED_ENV: "1", "PYTHONIOENCODING": "utf-8"})
            p = subprocess.run([sys.executable, os.path.join(tmp, "tests", "run_tests.py"), "-q"],
                               cwd=tmp, env=env, capture_output=True, text=True,
                               encoding="utf-8")
            self.assertEqual(p.returncode, 0, f"suíte vermelha sem v1/:\n{p.stderr[-3000:]}")


if __name__ == "__main__":
    unittest.main()
