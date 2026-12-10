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

from ptoo import __version__, target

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


def cmd_target(args):
    """`ptoo target`: renderiza a base de calibração (layout de target.py)."""
    from ptoo import target_svg   # importa o OpenCV só quando precisa

    page = target.A4_LANDSCAPE if args.orientation == "landscape" else target.A4_PORTRAIT
    try:
        layout = target.target_layout(page=page, page_margin=args.page_margin,
                                      marker_mm=args.marker_mm, inner_pad=args.inner_pad,
                                      dict_name=args.dict)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_USAGE
    n = len(layout["markers"])
    if n > layout["capacity"]:
        print(f"ERROR: {n} markers exceed the capacity ({layout['capacity']}) of {args.dict}. "
              f"Use a larger --marker-mm or a larger dictionary.", file=sys.stderr)
        return EXIT_USAGE
    try:
        target_svg.write_target(args.out, layout)
    except OSError as e:
        print(f"ERROR: cannot write {args.out}: {e.strerror or e}", file=sys.stderr)
        return EXIT_USAGE
    x0, y0, x1, y1 = layout["inner_rect"]
    fmt = target.fmt_mm
    print(f"OK: {args.out}  ({n} markers, {args.dict})")
    print(f"    white center for the part: {fmt(x1 - x0)} x {fmt(y1 - y0)} mm")
    return 0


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

    sp = sub.add_parser(
        "target", help="write the printable calibration base (base.svg)",
        description="Write the printable calibration base: a frame of ArUco markers around "
                    "a white center. Print it on A4 at 100%% scale (no 'fit to page').")
    sp.add_argument("--out", default="base.svg", help="output SVG path (default: base.svg)")
    sp.add_argument("--orientation", choices=["landscape", "portrait"], default="landscape")
    sp.add_argument("--page-margin", type=float, default=10.0, help="white page margin, mm")
    sp.add_argument("--marker-mm", type=float, default=16.0, help="marker side, mm")
    sp.add_argument("--inner-pad", type=float, default=6.0,
                    help="gap between the marker frame and the white center, mm")
    sp.add_argument("--dict", default="DICT_4X4_50", choices=sorted(target.DICT_CAPACITY),
                    help="ArUco dictionary (must match the one used to detect)")
    sp.set_defaults(func=cmd_target)

    sp = sub.add_parser("mcp", help="serve the session API to AI agents over MCP (stdio)")
    sp.set_defaults(func=_not_implemented("mcp"))
    return p


def main(argv=None):
    _force_utf8()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
