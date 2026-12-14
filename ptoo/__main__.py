#!/usr/bin/env python3
# =============================================================================
# __main__.py — porta de entrada `python -m ptoo`
# -----------------------------------------------------------------------------
# Subcomandos (design.md §Pacote e §Sessão), todos adaptadores finos sobre a session.py:
#   gui     app web local (F2)
#   run     CLI de lote (F1)
#   target  gera a base de calibração base.svg (F0.5)
#   mcp     servidor MCP para agentes (F7)
# =============================================================================

import argparse
import json
import os
import sys

from ptoo import __version__, target

EXIT_USAGE = 2
EXIT_GRID = 3          # base de calibração não encontrada na imagem
EXIT_EMPTY = 4         # detecção degenerada: nenhuma curva para gravar

# flag da CLI → campo de Params (só os que o usuário passou entram; o resto é default)
RUN_PARAMS = (
    ("method", "method"), ("dict", "dict_name"), ("shadow", "shadow"),
    ("val_frac", "val_frac"), ("humble", "humble"), ("trace_smooth_mm", "trace_smooth_mm"),
    ("level", "level"), ("symmetry", "symmetry"), ("mask_smooth_mm", "mask_smooth_mm"),
    ("mask_smooth_keep_bumps", "mask_smooth_keep_bumps"), ("smooth_mm", "smooth_mm"),
    ("min_dist", "min_dist_mm"), ("pocket_eps", "pocket_eps_mm"), ("line_tol", "line_tol_mm"),
    ("arc_tol", "arc_tol_mm"), ("shape", "shape"), ("corner_radius", "corner_radius_mm"),
    ("faithful", "faithful"), ("simplify", "simplify_mm"), ("ai_band", "ai_band_mm"),
)


def _force_utf8():
    """Console do Windows costuma ser cp1252 — força UTF-8 (setas, acentos em caminhos)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):   # stream redirecionado (ex.: StringIO nos testes)
            pass


def cmd_mcp(_args):
    """`ptoo mcp`: servidor MCP em stdio (F7; mcp_server.py)."""
    from ptoo import mcp_server     # OpenCV só quando precisa
    return mcp_server.main()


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


def format_metrics(m):
    """Linha de métricas compacta e estável (a mesma informação da linha POCKET da v1)."""
    ow, oh = m["obj_mm"]
    obj = f"obj {ow:.2f}x{oh:.2f}"
    if m["mode"] == "pocket":
        line = f"POCKET {m['beziers']} beziers | {obj}"
        if "pocket_mm" in m:
            (pw, ph), (cw, ch) = m["pocket_mm"], m["clearance_mm"]
            line += f" | pocket {pw:.2f}x{ph:.2f} (clearance {cw:+.2f}/{ch:+.2f})"
        line += f" | contains {m['contain']:.4f}"
        if "max_cut_mm" in m:
            line += f" | max cut {m['max_cut_mm']:.2f} mm"
        if "shape" in m:
            shp = m["shape"]
            line += (f" | shape {shp['shape']} r={shp['r']:.2f} infl +{shp['infl']:.2f}"
                     if shp else " | shape FALLBACK")
    else:
        line = f"FAITHFUL {m['beziers']} beziers | {obj} | fit {m['contain']:.4f}"
    if "firm_frac" in m:
        line += f" | firm {m['firm_frac']:.0%}"
        if m.get("flags"):
            line += f" | flags {len(m['flags'])}"
    return line


def cmd_run(args):
    """`ptoo run`: abre a imagem (ou um projeto), roda o pipeline e grava o SVG, o
    overlay PNG e o projeto `.ptoo.json` ao lado da imagem.

    Com um projeto, as flags passadas mudam só aqueles parâmetros e as restrições do
    projeto são reaplicadas; sem flags, a curva salva no projeto é usada como está. O
    projeto de entrada só é regravado com `--save-project` (F9.4: rodar um projeto para
    olhar não pode mexer nele). Com uma imagem que já tem projeto, o projeto NÃO é
    sobrescrito (avisa)."""
    from ptoo import project as PR
    from ptoo.session import Session, SessionError   # OpenCV só quando precisa

    from ptoo.presets import preset_params
    changes = {field: getattr(args, flag) for flag, field in RUN_PARAMS
               if getattr(args, flag) is not None}
    if args.preset:                          # a predefinição é a base; as flags vencem
        changes = {**preset_params(args.preset), **changes}
    is_project = PR.is_project_path(args.image)
    if args.save_project and not is_project:
        print("ERROR: --save-project needs a .ptoo.json project as input (a new project is "
              "written next to the image unless --no-project).", file=sys.stderr)
        return EXIT_USAGE
    ses = Session()
    project = None
    try:
        if is_project:
            state = ses.open_project(args.image)
            if args.name:
                ses.name = args.name
            if changes:
                state = ses.run(ses.result.params.replace(**changes))
            if args.save_project:
                project = os.path.abspath(args.image)
            elif changes or args.name:
                print(f"NOTE: {args.image} was not changed; pass --save-project to keep the "
                      "new parameters in it.", file=sys.stderr)
            image = ses.image_path
        else:
            image = args.image
            ses.open(image, name=args.name)
            state = ses.run(changes)
            existing = PR.project_path(image)
            if os.path.exists(existing):
                print(f"NOTE: {existing} exists and was not changed; run the project to "
                      "use its parameters and edits.", file=sys.stderr)
            elif not args.no_project:
                project = os.path.abspath(existing)
        out = args.out or os.path.splitext(image)[0] + ".svg"
        overlay = None if args.no_overlay else os.path.join(
            os.path.dirname(out) or ".",
            f"_overlay_{os.path.splitext(os.path.basename(out))[0]}.png")
        for n in state["notices"]:
            print(f"WARNING: {n['message']}", file=sys.stderr)
        if not state["cubics"]:
            print("ERROR: degenerate detection (no outline) — nothing written. Check the "
                  "overlay and the segmentation parameters.", file=sys.stderr)
            if overlay:
                ses.save_overlay(overlay)
            return EXIT_EMPTY
        if overlay:
            ses.save_overlay(overlay)
        ses.save_svg(out)
        if project:
            ses.save_project(project, svg_path=out)
    except SessionError as e:
        print(f"ERROR: {e.message}", file=sys.stderr)
        return EXIT_GRID if e.code == "grid_not_found" else EXIT_USAGE
    state = ses.state()
    if args.json:
        print(json.dumps({"image": image, "svg": out, "overlay": overlay,
                          **state, "project": project}))
        return 0
    print(f"OK  {args.image}  ->  {out}")
    if overlay:
        print(f"    overlay {overlay}")
    if project:
        print(f"    project {project}")
    print(f"    {format_metrics(state['metrics'])}")
    return 0


def cmd_gui(args):
    """`ptoo gui`: sobe o app web local e abre o navegador."""
    from ptoo import server
    from ptoo.session import SessionError
    try:
        return server.serve(image=args.image, port=args.port,
                            open_browser=not args.no_browser, verbose=args.verbose)
    except SessionError as e:
        print(f"ERROR: {e.message}", file=sys.stderr)
        return EXIT_USAGE
    except OSError as e:
        print(f"ERROR: cannot start the app server: {e.strerror or e}", file=sys.stderr)
        return EXIT_USAGE


def _add_run_args(sp):
    from ptoo import pipeline as PL   # escolhas e defaults vêm da fonte única (Params)
    d = PL.Params()
    sp.add_argument("image", help="photo (or pen-trace scan) of the part on the calibration "
                                  "base, or a .ptoo.json project")
    sp.add_argument("--out", help="output SVG (default: next to the image, same name)")
    sp.add_argument("--name", help="name written in the SVG (default: image file name)")
    sp.add_argument("--no-overlay", action="store_true",
                    help="do not write the _overlay_<name>.png check image")
    sp.add_argument("--no-project", action="store_true",
                    help="do not write the .ptoo.json project next to the image")
    sp.add_argument("--save-project", action="store_true",
                    help="with a .ptoo.json project as input: write the new parameters back "
                         "into it (by default it is left unchanged)")
    sp.add_argument("--json", action="store_true", help="print the result as JSON")
    from ptoo.presets import PRESETS
    sp.add_argument("--preset", choices=[p["id"] for p in PRESETS], metavar="NAME",
                    help="start from one of the app presets; the options below override it "
                         f"({', '.join(p['id'] for p in PRESETS)}). Without it: the plain "
                         "defaults. photo_detailed is where the app starts")
    g = sp.add_argument_group("input")
    g.add_argument("--method", choices=PL.METHODS,
                   help="photo = segment the part in a photo; trace = the inside of a pen "
                        "line traced around the part; ai = a model finds the part in the "
                        "photo (downloads the ~45 MB model on first use; click the part in "
                        "the app, or a project keeps the clicks) (default: photo)")
    g.add_argument("--dict", help=f"ArUco dictionary of the base (default: {d.dict_name})")
    g = sp.add_argument_group("segmentation")
    g.add_argument("--shadow", choices=PL.SHADOWS,
                   help="photo/ai: shadow handling (default: off)")
    g.add_argument("--val-frac", type=float,
                   help=f"photo/ai: brightness threshold fraction (default: {d.val_frac})")
    g.add_argument("--humble", choices=PL.HUMBLES,
                   help="photo/ai: chords across edge stretches without visual support "
                        "(default: auto)")
    g.add_argument("--trace-smooth-mm", type=float,
                   help=f"trace: pen-line cleanup, mm (default: {d.trace_smooth_mm})")
    g.add_argument("--ai-band", type=float,
                   help=f"ai: how far the photo segmentation may push the model edge "
                        f"outward, mm (default: {d.ai_band_mm})")
    g = sp.add_argument_group("shape")
    g.add_argument("--level", choices=PL.LEVELS,
                   help="auto-level the part (default: auto for trace, off for photo)")
    g.add_argument("--symmetry", choices=PL.SYMMETRIES, help="mirror symmetry (default: none)")
    g.add_argument("--mask-smooth-mm", type=float,
                   help=f"silhouette smoothing, mm (default: {d.mask_smooth_mm})")
    g.add_argument("--mask-smooth-keep-bumps", action="store_true", default=None,
                   help="keep convex bumps when smoothing the silhouette")
    g = sp.add_argument_group("pocket")
    g.add_argument("--min-dist", type=float,
                   help=f"minimum anchor spacing, mm — smaller = tighter (default: "
                        f"{d.min_dist_mm})")
    g.add_argument("--smooth-mm", type=float, help=f"outline low-pass, mm (default: {d.smooth_mm})")
    g.add_argument("--pocket-eps", type=float,
                   help=f"allowed penetration into the part, mm (default: {d.pocket_eps_mm})")
    g.add_argument("--line-tol", type=float,
                   help=f"straight-run detection tolerance, mm (default: {d.line_tol_mm})")
    g.add_argument("--arc-tol", type=float,
                   help=f"arc detection tolerance, mm (default: {d.arc_tol_mm})")
    g.add_argument("--shape", choices=PL.SHAPES, help="declared shape model (default: off)")
    g.add_argument("--corner-radius", type=float, help="measured corner radius, mm")
    g.add_argument("--faithful", action="store_true", default=None,
                   help="faithful outline (bbox = part) instead of a pocket")
    g.add_argument("--simplify", type=float,
                   help=f"faithful: hull simplification, mm (default: {d.simplify_mm})")


def build_parser():
    p = argparse.ArgumentParser(
        prog="ptoo",
        description="Photo to Outline: turn a photo of a part on the printed ArUco base "
                    "into an SVG pocket outline in millimeters.")
    p.add_argument("--version", action="version", version=f"ptoo {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command")
    sub.required = True

    sp = sub.add_parser(
        "gui", help="open the local web app",
        description="Start the PtoO app on this computer (http://127.0.0.1, a free port) and "
                    "open it in the browser.")
    sp.add_argument("image", nargs="?", help="image or .ptoo.json project to open right away")
    sp.add_argument("--port", type=int, default=0, help="port (default: any free port)")
    sp.add_argument("--no-browser", action="store_true", help="do not open the browser")
    sp.add_argument("--verbose", action="store_true", help="log every HTTP request")
    sp.set_defaults(func=cmd_gui)

    sp = sub.add_parser(
        "run", help="batch-process an image without the app",
        description="Detect the part on the calibration base and write the pocket outline "
                    "as an SVG in millimeters, plus an overlay PNG to check the detection. "
                    "Exit codes: 0 ok, 2 usage/input error, 3 calibration base not found, "
                    "4 no outline detected.")
    _add_run_args(sp)
    sp.set_defaults(func=cmd_run)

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

    sp = sub.add_parser(
        "mcp", help="serve the session API to AI agents over MCP (stdio)",
        description="Serve PtoO to an AI agent (Claude Code, Gemini CLI, ...) as MCP tools "
                    "over stdio: open, run, look at the outline, edit, save, batch. Register "
                    "it in the agent as a stdio server running `python -m ptoo mcp`.")
    sp.set_defaults(func=cmd_mcp)
    return p


def main(argv=None):
    _force_utf8()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
