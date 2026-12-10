#!/usr/bin/env python3
# =============================================================================
# test_packaging.py — pyproject.toml coerente com o código (F5.2)
# -----------------------------------------------------------------------------
# Sem setuptools no venv (nada é baixado nos testes), o empacotamento é conferido
# lendo o pyproject: dependências iguais às do requirements.txt, versão vinda do
# pacote, todo subpacote listado, o app web incluído e o comando `ptoo` válido.
# =============================================================================

import importlib
import os
import tomllib
import unittest

import ptoo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pyproject():
    with open(os.path.join(ROOT, "pyproject.toml"), "rb") as fh:
        return tomllib.load(fh)


def _requirements():
    with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]


class TestPyproject(unittest.TestCase):
    def setUp(self):
        self.doc = _pyproject()
        self.proj = self.doc["project"]
        self.st = self.doc["tool"]["setuptools"]

    def test_dependencies_match_requirements(self):
        self.assertEqual(sorted(self.proj["dependencies"]), sorted(_requirements()))

    def test_version_comes_from_the_package(self):
        self.assertIn("version", self.proj["dynamic"])
        self.assertEqual(self.st["dynamic"]["version"], {"attr": "ptoo.__version__"})
        self.assertTrue(ptoo.__version__.startswith("2."))

    def test_every_subpackage_is_listed(self):
        found = []
        for base, dirs, files in os.walk(os.path.join(ROOT, "ptoo")):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            if "__init__.py" in files:
                found.append(os.path.relpath(base, ROOT).replace(os.sep, "."))
        self.assertEqual(sorted(self.st["packages"]), sorted(found))

    def test_web_app_is_package_data(self):
        self.assertEqual(self.st["package-data"]["ptoo"], ["web/*"])
        web = os.path.join(ROOT, "ptoo", "web")
        self.assertTrue(all(os.path.isfile(os.path.join(web, f)) for f in os.listdir(web)))

    def test_console_script(self):
        mod, _, fn = self.proj["scripts"]["ptoo"].partition(":")
        self.assertTrue(callable(getattr(importlib.import_module(mod), fn)))


if __name__ == "__main__":
    unittest.main()
