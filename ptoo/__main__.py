#!/usr/bin/env python3
# =============================================================================
# __main__.py — porta de entrada `python -m ptoo`
# -----------------------------------------------------------------------------
# Subcomandos (plano §4.1/§4.5), todos adaptadores finos sobre a session.py:
#   gui     app web local (F2)
#   run     CLI de lote (F1)
#   target  gera a base de calibração base.svg (F0.5)
#   mcp     servidor MCP para agentes (F7)
# Enquanto a fase de um subcomando não fecha, ele sai com exit 2 e uma mensagem
# em inglês (D3), sem traceback.
# =============================================================================

import argparse
import sys

from ptoo import __version__

EXIT_USAGE = 2


def _force_utf8():
    """Console do Windows costuma ser cp1252 — força UTF-8 (setas, acentos em caminhos)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):   # stream redirecionado (ex.: StringIO nos testes)
            pass


def _not_implemented(name):
    def handler(_args):
        print(f"ptoo {name}: not implemented yet.", file=sys.stderr)
        return EXIT_USAGE
    return handler


def build_parser():
    p = argparse.ArgumentParser(
        prog="ptoo",
        description="Photo to Outline: turn a photo of a part on the printed ArUco base "
                    "into an SVG pocket outline in millimeters.")
    p.add_argument("--version", action="version", version=f"ptoo {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command")
    sub.required = True

    sp = sub.add_parser("gui", help="open the local web app")
    sp.set_defaults(func=_not_implemented("gui"))

    sp = sub.add_parser("run", help="batch-process an image or project without the app")
    sp.set_defaults(func=_not_implemented("run"))

    sp = sub.add_parser("target", help="write the printable calibration base (base.svg)")
    sp.set_defaults(func=_not_implemented("target"))

    sp = sub.add_parser("mcp", help="serve the session API to AI agents over MCP (stdio)")
    sp.set_defaults(func=_not_implemented("mcp"))
    return p


def main(argv=None):
    _force_utf8()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
