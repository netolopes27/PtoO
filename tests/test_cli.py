#!/usr/bin/env python3
# =============================================================================
# test_cli.py — contrato da porta de entrada `python -m ptoo`
# -----------------------------------------------------------------------------
# Subcomandos previstos no plano (§4.1): gui | run | target | mcp. Enquanto uma
# fase não implementa o seu, ele existe, aparece no help e sai com exit 2 e uma
# mensagem em inglês (D3) — nunca com traceback.
# =============================================================================

import contextlib
import io
import unittest

from ptoo import __main__ as cli

SUBCOMMANDS = ("gui", "run", "target", "mcp")


def run_cli(argv):
    """Roda a CLI em processo; devolve (exit_code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as e:          # argparse sai por SystemExit em --help/erro
            code = e.code
    return code, out.getvalue(), err.getvalue()


class TestCliSkeleton(unittest.TestCase):
    def test_help_lists_all_subcommands(self):
        code, out, _ = run_cli(["--help"])
        self.assertEqual(code, 0)
        for name in SUBCOMMANDS:
            self.assertIn(name, out)

    def test_no_subcommand_is_usage_error(self):
        code, _, err = run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("usage", err.lower())

    def test_unimplemented_subcommands_exit_2_in_english(self):
        for name in ("gui", "run", "mcp"):
            with self.subTest(name=name):
                code, _, err = run_cli([name])
                self.assertEqual(code, 2)
                self.assertIn("not implemented yet", err)

    def test_version_flag(self):
        import ptoo
        code, out, _ = run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertIn(ptoo.__version__, out)


if __name__ == "__main__":
    unittest.main()
