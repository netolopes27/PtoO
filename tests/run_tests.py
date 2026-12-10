#!/usr/bin/env python3
# =============================================================================
# run_tests.py — runner da suíte da v2
# -----------------------------------------------------------------------------
# Uso (sempre com o Python do venv, a partir da raiz do repo):
#   .venv/Scripts/python tests/run_tests.py            # suíte inteira
#   .venv/Scripts/python tests/run_tests.py -q         # só o resumo
#
# Verde = exit 0. Vermelho = falha/erro de teste (exit 1). Dependência
# ausente (venv errado) = exit 2.
# =============================================================================

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError as e:
        print(f"ERROR: missing dependencies ({e}). Run with the venv Python:", file=sys.stderr)
        print("  .venv/Scripts/python tests/run_tests.py", file=sys.stderr)
        return 2
    # A raiz no sys.path: os testes importam `ptoo` como pacote, sem instalar.
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    verbosity = 1 if "-q" in argv else 2
    suite = unittest.TestLoader().discover(start_dir=HERE, pattern="test_*.py",
                                           top_level_dir=ROOT)
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
