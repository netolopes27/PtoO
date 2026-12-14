#!/usr/bin/env python3
# =============================================================================
# mcp_server.py — servidor MCP (F7): a session.py como ferramentas para agentes
# -----------------------------------------------------------------------------
# `python -m ptoo mcp` fala MCP em stdio: JSON-RPC 2.0, uma mensagem JSON por linha
# no stdin/stdout (D8: à mão sobre a stdlib, sem o SDK `mcp`). O stdout é SÓ do
# protocolo — durante o serviço `sys.stdout` aponta para o stderr, onde vão também
# os logs e qualquer print perdido do pipeline.
#
# Métodos: initialize (negocia a versão), ping, tools/list, tools/call; notificações
# (sem id) são aceitas e ignoradas. Erro de protocolo = erro JSON-RPC; erro de uma
# ferramenta (SessionError, argumento ruim) = resultado com isError, para o agente ler.
#
# Desenho das ferramentas (pensado para quem usa: um agente com contexto caro):
#   - rodar e editar devolvem um RESUMO em texto (métricas arredondadas, avisos com o
#     que fazer); ver é uma ferramenta à parte (ptoo_view), com zoom por região em mm
#     e nós numerados — imagem só quando o agente pede;
#   - os parâmetros vêm descritos pela mesma especificação do painel (presets.ui_spec);
#   - salvar é explícito (ptoo_save, ou save=true no lote);
#   - o lote usa uma sessão própria por arquivo e não mexe na sessão aberta.
# Coordenadas = as do contorno e do app: mm, X para a direita, Y PARA CIMA (y ≤ 0 na
# foto), referencial da tela (depois de nível e giro).
# =============================================================================

import base64
import glob
import json
import os
import sys
import traceback

import cv2
import numpy as np

from ptoo import __version__
from ptoo import presets as PS
from ptoo.pipeline import Params
from ptoo.session import Session, SessionError
from ptoo.geom import flatten_beziers
from ptoo.svg import CHECK_FLAG_BGR, CHECK_MASK_BGR, CHECK_OUTLINE_BGR

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # 1º = a nossa
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp")
VIEW_MAX_PX = 1024          # lado maior padrão da imagem devolvida (contexto do agente)
VIEW_LIMIT_PX = 2048
VIEW_MARGIN_MM = 8.0        # folga em volta da peça no enquadramento padrão da vista
GRID_STEPS_MM = (1, 2, 5, 10, 20, 50)
JPEG_QUALITY = 88
AI_POS_BGR = (60, 220, 60)      # clique da IA "é peça" (verde)
AI_NEG_BGR = (230, 60, 230)     # clique "não é peça" (magenta; o vermelho é a segmentação)

# JSON-RPC
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = (
    -32700, -32600, -32601, -32602, -32603)

# o que fazer diante de cada aviso (o mesmo do docs/manual.md §Avisos, curto)
HINTS = {
    "pocket_cuts_part": "look there (ptoo_view region around the warning's at_mm, what=check "
                        "and what=photo): if the part really is there, set "
                        "mask_smooth_keep_bumps=true, lower min_dist_mm or move the node out; "
                        "with symmetry on the photo may be off (perspective): ask the user to "
                        "measure the part and keep the cut only if the measurement agrees",
    "pocket_undercontained": "lower min_dist_mm first, then smooth_mm, then pocket_eps_mm; "
                             "or move the offending node out to the part edge (ptoo_edit move)",
    "outline_at_image_edge": "the part touches the edge of the white center: the outline is "
                             "cut there; ask for a new photo with the part centered",
    "photo_tilted": "the photo was taken at an angle (parallax: the top of a tall part "
                    "projects outward, so the outline comes out bigger); ask for a photo from "
                    "straight above, or a pen trace scan",
    "humble_flag": "an unsupported stretch (orange in ptoo_view): check it and edit nodes "
                   "there if the outline is off",
    "ai_fallback": "the AI model could not be loaded, so this is the photo segmentation: look "
                   "(ptoo_view whole=true) for missing pieces; when the model is reachable "
                   "again, ptoo_run with params={\"method\": \"ai\"}",
    "humble_active": "little of the edge has visual support: look (ptoo_view whole=true); if "
                     "a piece of the part is outside the outline (light, grey or shiny part), "
                     "use ptoo_ai_points",
    "mask_smooth_removed_bump": "set mask_smooth_keep_bumps=true or lower mask_smooth_mm",
    "shape_fallback": "the silhouette is not the declared rounded rectangle; check "
                      "corner_radius_mm or set shape=off",
    "trace_ambiguous": "the pen trace closes a second region; check the scan",
    "ai_low_confidence": "the model is unsure what the part is: view it, then give "
                         "ptoo_ai_points on several spots of the part (and 0-labelled "
                         "points on what is not part)",
    "ai_model_downloaded": "the AI model was downloaded now (first use)",
    "level_out_of_range": "auto-level did not apply; use ptoo_rotate for the fine angle",
    "fixed_segment_ignored": "a fixed segment could not be applied; redo it with edits",
    "fixed_segment_not_spliced": "a fixed segment could not be applied; redo it with edits",
    "fixed_segment_not_emitted": "a fixed segment could not be applied; redo it with edits",
    "bezier_symmetry_skipped": "the outline crosses the axis more than twice; check the axis",
}

INSTRUCTIONS = """\
PtoO turns a photo (or a pen-trace scan) of a part lying on the printed ArUco calibration \
base into an SVG pocket outline in mm (a gridfinity bin cut-out).

Before the hard work on a new part, ask the user: is it a manufactured part, symmetric \
(about which axis), with equal corner radii? And ask for caliper measurements (width, \
length, height, and how high the widest section is). The photo is a clue, not the truth: \
perspective pushes edges that stand above the paper outward (more on the side away from the \
camera), so a symmetric part can look asymmetric. For a symmetric part, set symmetry.

Loop: ptoo_open (an image, or a .ptoo.json project; an image with a project next to it opens \
the project; a new image runs the AI, method "ai" with no clicks, or the photo segmentation \
with an ai_fallback warning when the model is not available) -> read the summary -> ptoo_view to look at the outline over the photo (cyan = \
the outline that will be saved, thin red = the segmentation, orange = unsupported stretches) \
-> adjust with ptoo_run (parameters; ptoo_describe_params lists them), ptoo_edit (nodes), \
ptoo_rotate, ptoo_ai_points -> ptoo_save. Nothing is written to disk until ptoo_save (or \
ptoo_batch with save=true).

Judge a result by the summary: contains must stay >= 0.99 (fraction of the segmented part \
inside the pocket), max_cut_mm (how deep the pocket cuts into the part as the photo shows it, \
before symmetry; cut_ok = <= 0.3 mm) is the number that says whether the part fits, clearance \
(pocket - part) should be small and positive, fewer beziers is better. min_dist_mm is the main lever: SMALLER = tighter pocket that contains more. Always \
look (ptoo_view, region to zoom in) before saving: the numbers are measured against the \
segmented part, so they stay good when the segmentation itself missed a piece of the part \
(a shiny connector, a light side, a thin tab) or followed a shadow. With symmetry on, look \
at both sides on the raw photo (what=photo): the mirrored outline can cut one side; keep \
that cut only if a measurement agrees.

Coordinates are mm with Y UP (the photo is at y <= 0), in the frame the outline is drawn in \
(after level and rotation); ptoo_view prints the mapping. Node numbers in ptoo_view are the \
`i` of ptoo_edit; insert, delete and straighten renumber them (the reply says so). If the \
segmentation misses the part (light, grey or shiny part on the white paper, only a piece of \
it detected), use method "ai" (ptoo_ai_points; [] first, then clicks spread over the part, \
also on thin tabs the model left out); ptoo_view draws the clicks.\
"""


def _warn(code, message):
    """Um aviso do próprio servidor, no formato dos avisos do resumo."""
    return {"code": code, "message": message, "hint": HINTS[code]}


def run_start(ses, changes=None):
    """Roda uma imagem nova na predefinição inicial (a IA). Sem o modelo (sem rede na 1ª
    vez), roda a reserva (a foto) e devolve o aviso. Devolve (estado, aviso ou None)."""
    changes = changes or {}
    try:
        return ses.run({**PS.preset_params(PS.START_PRESET), **changes}), None
    except SessionError as e:
        if e.code != "ai_model_unavailable":
            raise
        st = ses.run({**PS.preset_params(PS.FALLBACK_PRESET), **changes})
        return st, _warn("ai_fallback", f"AI model unavailable ({e.message}); ran the photo "
                                        "segmentation instead.")


class ToolError(Exception):
    """Argumento ruim numa ferramenta: vira resultado com isError (o agente lê e corrige)."""


# ---------------------------------------------------------------------------- utilidades
def _r(v, nd=2):
    """Arredonda números (e listas e dicts deles) para o resumo; numpy vira Python."""
    if isinstance(v, (list, tuple)):
        return [_r(x, nd) for x in v]
    if isinstance(v, dict):
        return {k: _r(x, nd) for k, x in v.items()}
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return round(float(v), nd)
    return v


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"),
                      default=lambda o: o.item() if hasattr(o, "item") else str(o))


def _changed_params(params_json):
    """Só os parâmetros diferentes dos defaults (o resumo não repete os 20 campos). Os
    cliques da IA ficam fora: vão no bloco `ai`, já no referencial da tela (aqui viriam
    no da segmentação, sem o giro, e sobrariam depois de voltar ao método foto)."""
    base = Params().to_json()
    return {k: v for k, v in params_json.items() if k != "ai_points" and base.get(k) != v}


def outline_bbox(state):
    """[x0, y0, x1, y1] (mm, Y para cima) que cobre a silhueta e os nós da curva."""
    pts = list(state["silhouette"]) + list(state["nodes"])
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def summary(state, nodes=False):
    """O resumo que rodar/editar devolvem: o que o agente precisa para julgar e decidir."""
    m = state["metrics"]
    met = {"mode": m["mode"], "beziers": m["beziers"], "part_mm": _r(m["obj_mm"]),
           "contains": _r(m["contain"], 4)}
    if "pocket_mm" in m:
        met["pocket_mm"] = _r(m["pocket_mm"])
        met["clearance_mm"] = _r(m["clearance_mm"])
    if "firm_frac" in m:
        met["firm_edge"] = _r(m["firm_frac"], 2)
    if "shape" in m:
        met["shape"] = _r(m["shape"], 2) if m["shape"] else "fallback"
    if m["mode"] == "pocket":
        met["contains_ok"] = bool(m["contain"] >= PS.CONTAIN_COVERAGE)
    if "max_cut_mm" in m:
        met["max_cut_mm"] = _r(m["max_cut_mm"], 2)
        met["cut_ok"] = bool(m["max_cut_mm"] <= PS.MAX_CUT_WARN_MM)
    warnings = []
    for n in state["notices"]:
        w = {"code": n["code"], "message": n["message"]}
        if n["code"] in HINTS:
            w["hint"] = HINTS[n["code"]]
        warnings.append(w)
    doc = {"name": state["name"], "image": state["image"], "project": state["project"],
           "params": _changed_params(state["params"]), "metrics": met,
           "warnings": warnings, "bbox_mm": _r(outline_bbox(state) or [], 1),
           "nodes": len(state["nodes"]),
           "edited": state["edited"], "can_undo": state["can_undo"],
           "rot_deg": _r(state["edits"].get("rot_deg", 0.0), 3)}
    if state.get("can_redo"):
        doc["can_redo"] = True
    # pins e retas da curva CORRENTE (um `move` já conta; os `edits` do run só mudam no
    # próximo run); pin que não caiu num nó (extra_pins) segue valendo e conta também
    pins = len(state["pinned"]) + len(state.get("extra_pins") or [])
    if pins:
        doc["pins"] = pins
    if state["lines"]:
        doc["lines"] = len(state["lines"])
    if state.get("ai") and state["params"].get("method") == "ai":
        doc["ai"] = {"prompt": state["ai"].get("prompt"), "score": _r(state["ai"].get("score"), 3),
                     "points": _r(state.get("ai_points") or [], 2)}
        if state["ai"].get("rescued"):      # F9.2: lados da caixa crescidos pela diferença ao papel
            doc["ai"]["rescued"] = list(state["ai"]["rescued"])
        if state["ai"].get("appendages"):   # F9.3: saliências finas confirmadas pelo modelo
            doc["ai"]["appendages"] = state["ai"]["appendages"]
    if nodes:
        pinned, lines = set(state["pinned"]), set(state["lines"])
        doc["node_list"] = [{"i": i, "xy": _r(p, 2), **({"pinned": True} if i in pinned else {}),
                             **({"line_to_next": True} if i in lines else {})}
                            for i, p in enumerate(state["nodes"])]
    return doc


def _params_spec():
    """A especificação do painel, enxuta para o agente: campo, rótulo, tipo, faixa, ajuda."""
    spec = PS.ui_spec()
    fields = []
    for g in spec["groups"]:
        for f in g["fields"]:
            d = {"key": f["key"], "label": f["label"], "group": g["label"], "kind": f["kind"],
                 "default": spec["defaults"].get(f["key"])}
            for k in ("choices", "min", "max", "step", "method", "help"):
                if k in f:
                    d[k] = ([c[0] for c in f[k]] if k == "choices" else f[k])
            fields.append(d)
    presets = [{"id": p["id"], "label": p["label"], "params": p["params"], "help": p.get("help")}
               for p in spec["presets"]]
    return {"fields": fields, "presets": presets, "start_preset": spec["start_preset"],
            "contain_limit": spec["contain_limit"],
            "note": "`method` on a field = the image methods it applies to. ptoo_run params "
                    "are partial: only the keys given change."}


def _preset(pid):
    try:
        return PS.preset_params(pid)
    except (KeyError, ValueError):
        ids = ", ".join(p["id"] for p in PS.PRESETS)
        raise ToolError(f"unknown preset {pid!r}; one of: {ids}") from None


def _obj(args, key):
    v = args.get(key)
    if v is not None and not isinstance(v, dict):
        raise ToolError(f"{key} must be an object")
    return v or {}


# ---------------------------------------------------------------------------- imagem
def _grid_step(span_mm):
    for step in GRID_STEPS_MM:
        if span_mm / step <= 12:
            return step
    return GRID_STEPS_MM[-1]


def _draw_grid(out, px0, py0, mmpp, s):
    """Grade em mm (linhas finas a cada passo redondo) com os valores nas bordas."""
    h, w = out.shape[:2]
    ppm = s / mmpp
    x_lo, y_hi = px0 * mmpp, -py0 * mmpp
    step = _grid_step(max(w, h) / ppm)
    layer = out.copy()
    labels = []
    x = np.ceil(x_lo / step) * step
    while (x / mmpp - px0 + 0.5) * s - 0.5 < w:
        c = round((x / mmpp - px0 + 0.5) * s - 0.5)
        cv2.line(layer, (c, 0), (c, h - 1), (60, 60, 60), 1)
        labels.append(((c + 3, 14), f"{x:g}"))
        x += step
    y = np.floor(y_hi / step) * step
    while (-y / mmpp - py0 + 0.5) * s - 0.5 < h:
        r = round((-y / mmpp - py0 + 0.5) * s - 0.5)
        cv2.line(layer, (0, r), (w - 1, r), (60, 60, 60), 1)
        labels.append(((3, r - 3), f"{y:g}"))
        y -= step
    cv2.addWeighted(layer, 0.35, out, 0.65, 0, dst=out)
    for org, t in labels:
        if 0 <= org[1] - 10 and org[1] < h:
            cv2.putText(out, t, org, cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 3, cv2.LINE_AA)
            cv2.putText(out, t, org, cv2.FONT_HERSHEY_SIMPLEX, 0.4, (40, 40, 40), 1, cv2.LINE_AA)
    return step


def _draw_check(out, r, cubics, px0, py0, s):
    """O overlay de conferência (svg.render_check_overlay) desenhado JÁ no zoom, com
    espessura fixa: segmentação (vermelho fino), trechos incertos (laranja) e a curva
    (ciano sobre halo escuro). px da foto → px da vista como o cv2.resize amostra:
    (p − origem + 0,5) · s − 0,5 (centro de pixel; sem isso o zoom 8× desloca 3,5 px)."""
    def poly(pts):
        a = (np.asarray(pts, np.float64).reshape(-1, 2) - (px0, py0) + 0.5) * s - 0.5
        return np.round(a * 16).astype(np.int32).reshape(-1, 1, 2)          # shift 4
    if r.mask is not None:
        cnts, _ = cv2.findContours(r.mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.polylines(out, [poly(c) for c in cnts], True, CHECK_MASK_BGR, 1, cv2.LINE_AA,
                      shift=4)
    for run in ((r.humble_report or {}).get("flag_runs_px") or []):
        cv2.polylines(out, [poly(run)], False, CHECK_FLAG_BGR, 3, cv2.LINE_AA, shift=4)
    if cubics:
        mmpp = r.mm_per_px
        pts = [(x / mmpp, -y / mmpp) for (x, y) in flatten_beziers(cubics, seg=48)]
        cv2.polylines(out, [poly(pts)], True, (0, 0, 0), 4, cv2.LINE_AA, shift=4)
        cv2.polylines(out, [poly(pts)], True, CHECK_OUTLINE_BGR, 2, cv2.LINE_AA, shift=4)


def _draw_nodes(out, pts, pinned):
    """Nós numerados; um rótulo que cairia sobre outro tenta 4 posições e, sem lugar,
    fica só o ponto. Devolve (desenhados, rotulados)."""
    h, w = out.shape[:2]
    fs = 0.45 if w < 900 else 0.55
    boxes, drawn, labelled = [], 0, 0
    for i, (x, y) in pts:
        if not (0 <= x < w and 0 <= y < h):
            continue
        drawn += 1
        c = (0, 215, 255) if i in pinned else (255, 255, 255)        # pin = amarelo
        cv2.circle(out, (round(x), round(y)), 4, (0, 0, 0), -1, cv2.LINE_AA)
        cv2.circle(out, (round(x), round(y)), 3, c, -1, cv2.LINE_AA)
        (tw, th), _ = cv2.getTextSize(str(i), cv2.FONT_HERSHEY_SIMPLEX, fs, 1)
        for dx, dy in ((5, -5), (5, th + 5), (-tw - 5, -5), (-tw - 5, th + 5)):
            ox, oy = round(x) + dx, round(y) + dy
            box = (ox - 1, oy - th - 1, ox + tw + 1, oy + 2)
            if any(not (box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3])
                   for b in boxes):
                continue
            boxes.append(box)
            labelled += 1
            cv2.putText(out, str(i), (ox, oy), cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 0), 3,
                        cv2.LINE_AA)
            cv2.putText(out, str(i), (ox, oy), cv2.FONT_HERSHEY_SIMPLEX, fs, c, 1, cv2.LINE_AA)
            break
    return drawn, labelled


def _draw_ai_points(out, pts):
    """Os cliques da IA: + verde (peça) e × magenta (não é peça), sobre halo escuro."""
    h, w = out.shape[:2]
    n = 0
    for (x, y), lab in pts:
        if not (0 <= x < w and 0 <= y < h):
            continue
        n += 1
        c, k = (round(x), round(y)), 7
        marker = cv2.MARKER_CROSS if lab else cv2.MARKER_TILTED_CROSS
        cv2.drawMarker(out, c, (0, 0, 0), marker, 2 * k + 2, 5, cv2.LINE_AA)
        cv2.drawMarker(out, c, AI_POS_BGR if lab else AI_NEG_BGR, marker, 2 * k, 2,
                       cv2.LINE_AA)
    return n


def render_view(ses, what="check", region=None, max_px=VIEW_MAX_PX, show_nodes=True,
                whole=False, grid=True):
    """A imagem de `ptoo_view` (BGR) + o texto com o mapeamento px ↔ mm.

    what: check (a curva corrente sobre a foto, como o overlay salvo), mask (a
    segmentação crua) ou photo (a foto retificada pura). region = [x0, y0, x1, y1] em
    mm do contorno (Y para cima), em qualquer ordem; sem region, a peça com uma folga
    (whole=True: a foto inteira)."""
    r = ses.result
    if r is None:
        raise SessionError("not_run", "run the pipeline first")
    mmpp = r.mm_per_px
    if what == "check":                  # o desenho vai depois do zoom (traço fino)
        img = r.rectified
    elif what == "mask":
        img = r.overlay()
    elif what == "photo":
        img = r.rectified.copy()
    else:
        raise ToolError("what must be check, mask or photo")
    h, w = img.shape[:2]
    st = ses.state()
    if region is None and not whole:
        bb = outline_bbox(st)
        if bb is not None:
            m = VIEW_MARGIN_MM
            region = [bb[0] - m, bb[1] - m, bb[2] + m, bb[3] + m]
    if region is None:
        px0, py0, px1, py1 = 0, 0, w, h
        zoom_max = 1.0
    else:
        zoom_max = 8.0
        if not (isinstance(region, (list, tuple)) and len(region) == 4):
            raise ToolError("region must be [x0, y0, x1, y1] in mm")
        try:
            x0, y0, x1, y1 = (float(v) for v in region)
        except (TypeError, ValueError):
            raise ToolError("region must be four numbers (mm)") from None
        px0 = int(np.floor(min(x0, x1) / mmpp))
        px1 = int(np.ceil(max(x0, x1) / mmpp))
        py0 = int(np.floor(-max(y0, y1) / mmpp))
        py1 = int(np.ceil(-min(y0, y1) / mmpp))
        px0, py0 = max(px0, 0), max(py0, 0)
        px1, py1 = min(px1, w), min(py1, h)
        if px1 - px0 < 4 or py1 - py0 < 4:
            raise ToolError("region is outside the photo or too small "
                            f"(the photo spans x 0..{w * mmpp:.1f}, y {-h * mmpp:.1f}..0 mm)")
    crop = img[py0:py1, px0:px1]
    try:
        max_px = int(max_px)
    except (TypeError, ValueError):
        raise ToolError("max_px must be an integer") from None
    max_px = min(max(max_px, 128), VIEW_LIMIT_PX)
    ch, cw = crop.shape[:2]
    s = min(zoom_max, max_px / max(cw, ch))           # zoom até 8× o pixel da foto
    out = cv2.resize(crop, (max(1, round(cw * s)), max(1, round(ch * s))),
                     interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    s = out.shape[1] / cw                 # a escala real (o tamanho foi arredondado)

    def to_out(xy):                       # mm do contorno → px da imagem devolvida
        return ((xy[0] / mmpp - px0 + 0.5) * s - 0.5, (-xy[1] / mmpp - py0 + 0.5) * s - 0.5)

    if what == "check":
        _draw_check(out, r, ses.cubics, px0, py0, s)
    step = _draw_grid(out, px0, py0, mmpp, s) if grid else None
    nodes_info = None
    if show_nodes and what == "check":
        drawn, labelled = _draw_nodes(out, [(i, to_out(p)) for i, p in enumerate(st["nodes"])],
                                      set(st["pinned"]))
        nodes_info = {"drawn": drawn, "labelled": labelled}
    ai_drawn = None
    if what == "check" and st.get("ai_points"):
        ai_drawn = _draw_ai_points(out, [(to_out(q[:2]), q[2]) for q in st["ai_points"]])
    ppm = s / mmpp
    info = {"what": what,         # [x0, y0, x1, y1] com y0 < y1, a ordem do bbox_mm
            "region_mm": _r([px0 * mmpp, -py1 * mmpp, px1 * mmpp, -py0 * mmpp], 2),
            "image_px": [int(out.shape[1]), int(out.shape[0])],
            "px_per_mm": _r(ppm, 3),
            "mapping": f"x_mm = {(px0 - 0.5) * mmpp:.3f} + (col + 0.5) / {ppm:.4f}; "
                       f"y_mm = {-(py0 - 0.5) * mmpp:.3f} - (row + 0.5) / {ppm:.4f}",
            "grid_mm": step, "nodes": nodes_info}
    if ai_drawn is not None:
        info["ai_points"] = ai_drawn
    if what == "check":
        info["legend"] = ("cyan = outline to be saved; thin red = segmentation; orange = "
                          "unsupported stretch; numbered dots = nodes (yellow = pinned; a "
                          "dot without a number had no room: zoom in); grey grid with mm "
                          "values on the top and left edges"
                          + ("; green + / magenta x = AI click on part / not part"
                             if ai_drawn is not None else ""))
    return out, info


def _image_content(img):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:                                   # pragma: no cover
        raise RuntimeError("cannot encode the view")
    return {"type": "image", "data": base64.b64encode(buf.tobytes()).decode("ascii"),
            "mimeType": "image/jpeg"}


# ---------------------------------------------------------------------------- lote
def _batch_files(args):
    paths = args.get("paths")
    folder = args.get("folder")
    if bool(paths) == bool(folder):
        raise ToolError("give either folder or paths")
    if folder:
        if not os.path.isdir(folder):
            raise ToolError(f"not a folder: {folder}")
        out = []
        for f in sorted(os.listdir(folder)):
            full = os.path.join(folder, f)
            if (os.path.isfile(full) and os.path.splitext(f)[1].lower() in IMAGE_EXTS
                    and not f.startswith("_overlay_")):
                out.append(full)
        return out
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ToolError("paths must be a list of file paths")
    out = []
    for p in paths:                                  # aceita padrões (*.jpg)
        hits = sorted(glob.glob(p)) if any(c in p for c in "*?[") else [p]
        out.extend(hits)
    return out


def run_batch(args):
    files = _batch_files(args)
    if not files:
        raise ToolError("no images found")
    preset = args.get("preset")
    changes = _obj(args, "params")
    base = {**(_preset(preset) if preset else {}), **changes}
    save = bool(args.get("save", False))
    folder = args.get("folder")
    rows = []
    for path in files:
        path = os.path.normpath(path)
        # com folder, a pasta vai uma vez no topo e a linha leva só o nome (F7.3)
        row = {"file": os.path.basename(path) if folder else path}
        ses = Session()
        try:
            got = ses.open_path(path)
            fallback = None
            if got["kind"] == "project":
                row["opened"] = "project"
                st = ses.run(ses.result.params.replace(**base)) if base else got["state"]
            else:
                row["opened"] = "image"
                if preset or changes:
                    st = ses.run(base)
                else:
                    st, fallback = run_start(ses)
            sm = summary(st)
            row.update({"ok": True, **sm["metrics"],
                        "warnings": [w["code"] for w in sm["warnings"]] +
                                    (["ai_fallback"] if fallback else [])})
            if save:                     # o SVG; check image e projeto têm nomes fixos
                row["saved"] = os.path.normpath(ses.save()["path"])
        except SessionError as e:
            row.update({"ok": False, "error": e.code, "message": e.message})
        except (TypeError, ValueError) as e:
            row.update({"ok": False, "error": "bad_params", "message": str(e)})
        rows.append(row)
    bad = [r["file"] for r in rows
           if not r["ok"] or not r.get("contains_ok", True) or r.get("warnings")]
    doc = {"count": len(rows), "saved": save, "rows": rows, "needs_attention": bad}
    if folder:
        doc = {"folder": os.path.normpath(folder), **doc}
    return doc


# ---------------------------------------------------------------------------- ferramentas
_XY = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
       "description": "[x_mm, y_mm] (Y up)"}
_PARAMS = {"type": "object", "description": "partial parameters (ptoo_describe_params); "
                                             "only the keys given change"}

TOOLS = [
    {"name": "ptoo_open",
     "title": "Open a photo, scan or project",
     "description": "Open an image of a part on the calibration base (photo or pen-trace scan) "
                    "or a .ptoo.json project, and run it. An image with a project next to it "
                    "opens the project (its parameters and edits). A new image runs on the "
                    "app's start preset unless preset/params are given. Returns the summary.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "absolute path of the image or project"},
         "preset": {"type": "string", "description": "preset id (new image only)"},
         "params": _PARAMS},
         "required": ["path"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "ptoo_describe_params",
     "title": "Describe parameters and presets",
     "description": "Every parameter (key, label, kind, range or choices, default, which image "
                    "methods it applies to, what it does) and the presets.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "ptoo_status",
     "title": "Current summary (and nodes)",
     "description": "The summary of the open outline; nodes=true adds the node list (index, "
                    "position in mm, pinned, straight line to the next node).",
     "inputSchema": {"type": "object", "properties": {
         "nodes": {"type": "boolean", "default": False}}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "ptoo_run",
     "title": "Re-run with new parameters",
     "description": "Re-run the detection with changed parameters (partial: only the keys "
                    "given change; preset = start from that preset instead of the current "
                    "parameters). Pins and fixed segments are re-applied; free node edits are "
                    "lost. Returns the summary.",
     "inputSchema": {"type": "object", "properties": {
         "params": _PARAMS,
         "preset": {"type": "string", "description": "preset id to start from"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "ptoo_view",
     "title": "Look at the outline over the photo",
     "description": "An image of the outline over the rectified photo (what=check, the same "
                    "as the saved check image, with numbered nodes and a mm grid), the raw "
                    "segmentation (mask) or the photo alone. Framed on the part by default "
                    "(whole=true: the whole photo); region=[x0,y0,x1,y1] in mm zooms in (up "
                    "to 8x the photo's pixels; the summary's bbox_mm says where the part is). "
                    "The text gives the px <-> mm mapping.",
     "inputSchema": {"type": "object", "properties": {
         "what": {"type": "string", "enum": ["check", "mask", "photo"], "default": "check"},
         "region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                    "description": "[x0, y0, x1, y1] mm, Y up; omit for the whole photo"},
         "max_px": {"type": "integer", "default": VIEW_MAX_PX, "minimum": 128,
                    "maximum": VIEW_LIMIT_PX, "description": "longest side of the image"},
         "nodes": {"type": "boolean", "default": True, "description": "draw node numbers"},
         "whole": {"type": "boolean", "default": False, "description": "the whole photo"},
         "grid": {"type": "boolean", "default": True, "description": "draw the mm grid"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "ptoo_edit",
     "title": "Edit the outline nodes",
     "description": "One edit of the outline, in mm (Y up); node indexes as in ptoo_view / "
                    "ptoo_status nodes=true. ops: move {i, xy} (the node becomes a pin), "
                    "insert {segment, xy} (new node on the segment from node `segment` to the "
                    "next), delete {i}, straighten {i, j} (straight fixed line between two "
                    "nodes), toggle_pin {i}, handle {i, side: in|out, xy}, align {sel, axis: "
                    "vertical|horizontal}, move_selection {sel, xy: delta}, mirror {keep: "
                    "low|high} (needs symmetry), reset, undo, redo. Pins and straight lines "
                    "survive a re-run; other free edits do not.",
     "inputSchema": {"type": "object", "properties": {
         "op": {"type": "string", "enum": list(Session.EDIT_OPS)},
         "i": {"type": "integer"}, "j": {"type": "integer"}, "segment": {"type": "integer"},
         "xy": _XY, "side": {"type": "string", "enum": ["in", "out"]},
         "sel": {"type": "array", "items": {"type": "integer"}},
         "axis": {"type": "string", "enum": ["vertical", "horizontal"]},
         "keep": {"type": "string", "enum": ["low", "high"]}},
         "required": ["op"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "ptoo_rotate",
     "title": "Rotate the photo with the part",
     "description": "Absolute manual rotation in degrees (+ = counter-clockwise) of the photo "
                    "with the part, for a part lying slightly crooked; pins and fixed segments "
                    "turn with it. Returns the summary.",
     "inputSchema": {"type": "object", "properties": {"deg": {"type": "number"}},
                     "required": ["deg"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "ptoo_ai_points",
     "title": "Guide the AI segmentation",
     "description": "Switch to the AI method and guide it with points [x_mm, y_mm, label] "
                    "(label 1 = part, 0 = not part, e.g. a shadow) in the frame of ptoo_view. "
                    "Several spots spread over the part work better than one in the middle. "
                    "[] = automatic box. The model (~45 MB) is downloaded on first use.",
     "inputSchema": {"type": "object", "properties": {
         "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"},
                                                "minItems": 2, "maxItems": 3}},
         "params": _PARAMS},
         "required": ["points"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": True}},
    {"name": "ptoo_clear_constraints",
     "title": "Drop pins and fixed segments",
     "description": "Drop every pin and fixed segment (the rotation stays) and re-fit.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "ptoo_save",
     "title": "Save the SVG, check image and project",
     "description": "Write the current outline: the SVG (default: next to the image), the check "
                    "image _overlay_<name>.png next to it and the .ptoo.json project (next to "
                    "the image). Overwrites those files.",
     "inputSchema": {"type": "object", "properties": {
         "svg_path": {"type": "string", "description": "where the SVG goes (default: next "
                                                       "to the image)"},
         "project": {"type": "boolean", "default": True},
         "overlay": {"type": "boolean", "default": True}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
                     "openWorldHint": False}},
    {"name": "ptoo_batch",
     "title": "Process many images",
     "description": "Run every image of a folder (or a list of paths, wildcards allowed) in its "
                    "own session (the open one is untouched) and return one row each: part, "
                    "pocket, clearance, contains, beziers, warnings, plus the files that need "
                    "attention. Images with a project open the project. save=true writes SVG, "
                    "check image and project for each, like ptoo_save.",
     "inputSchema": {"type": "object", "properties": {
         "folder": {"type": "string"},
         "paths": {"type": "array", "items": {"type": "string"}},
         "preset": {"type": "string"}, "params": _PARAMS,
         "save": {"type": "boolean", "default": False}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}},
]
TOOL_NAMES = {t["name"] for t in TOOLS}


PKG_DIR = os.path.dirname(os.path.abspath(__file__))
STALE_CODE = ("stale_code: the ptoo code on disk changed after this MCP server started; these "
              "tools still run the old code. Ask the user to reconnect the ptoo MCP server "
              "(/mcp, Reconnect) before trusting results of the change.")


def code_fingerprint(root=PKG_DIR):
    """(caminho, mtime, tamanho) de cada `.py` do pacote — muda quando alguém edita o código
    depois que o servidor subiu (F9.4: o agente testava código velho sem saber)."""
    out = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for f in sorted(files):
            if f.endswith(".py"):
                st = os.stat(os.path.join(dirpath, f))
                out.append((os.path.relpath(os.path.join(dirpath, f), root),
                            st.st_mtime_ns, st.st_size))
    return tuple(out)


class McpServer:
    """O estado de uma conexão: a sessão aberta + o despacho do protocolo."""

    def __init__(self):
        self.session = Session()
        self.initialized = False
        self._code = code_fingerprint()

    # ------------------------------------------------------------ ferramentas
    def _text(self, obj, is_error=False):
        return {"content": [{"type": "text", "text": obj if isinstance(obj, str)
                             else _dumps(obj)}], "isError": is_error}

    def call_tool(self, name, args):
        ses = self.session
        if name == "ptoo_describe_params":
            return self._text(_params_spec())
        if name == "ptoo_batch":
            return self._text(run_batch(args))
        if name == "ptoo_open":
            path = args.get("path")
            if not isinstance(path, str) or not path:
                raise ToolError("path is required")
            preset, changes = args.get("preset"), _obj(args, "params")
            got = ses.open_path(path)
            if got["kind"] == "project":
                st = got["state"]
                if preset or changes:
                    base = _preset(preset) if preset else {}
                    st = ses.run(ses.result.params.replace(**base, **changes))
            elif preset:
                st = ses.run({**_preset(preset), **changes})
            else:
                st, fallback = run_start(ses, changes)
                doc = {"opened": got["kind"], **summary(st)}
                if fallback:
                    doc["warnings"].append(fallback)
                return self._text(doc)
            return self._text({"opened": got["kind"], **summary(st)})
        if name == "ptoo_status":
            return self._text(summary(ses.state(), nodes=bool(args.get("nodes"))))
        if name == "ptoo_run":
            ses._need_result()
            preset, changes = args.get("preset"), _obj(args, "params")
            base = (Params.from_json(_preset(preset)) if preset else ses.result.params)
            return self._text(summary(ses.run(base.replace(**changes))))
        if name == "ptoo_view":
            img, info = render_view(ses, args.get("what", "check"), args.get("region"),
                                    args.get("max_px", VIEW_MAX_PX), args.get("nodes", True),
                                    bool(args.get("whole", False)), bool(args.get("grid", True)))
            return {"content": [_image_content(img), {"type": "text", "text": _dumps(info)}],
                    "isError": False}
        if name == "ptoo_edit":
            before = len(ses.state()["nodes"]) if ses.result is not None else None
            st = ses.edit(dict(args))
            doc = summary(st)
            if before is not None and len(st["nodes"]) != before:
                if args.get("op") == "insert" and isinstance(args.get("xy"), list):
                    x, y = args["xy"]
                    doc["new_node"] = min(range(len(st["nodes"])), key=lambda k: (
                        st["nodes"][k][0] - x) ** 2 + (st["nodes"][k][1] - y) ** 2)
                doc["note"] = (f"nodes renumbered ({before} -> {len(st['nodes'])}): look again "
                               "(ptoo_view or ptoo_status nodes=true) before the next edit by "
                               "index")
            return self._text(doc)
        if name == "ptoo_rotate":
            return self._text(summary(ses.rotate(args.get("deg"))))
        if name == "ptoo_ai_points":
            pts = args.get("points")
            if not isinstance(pts, list):
                raise ToolError("points must be a list of [x_mm, y_mm, label]")
            params = args.get("params")
            if params is not None:
                ses._need_result()
                params = ses.result.params.replace(**_obj(args, "params"))
            return self._text(summary(ses.set_ai_points(pts, params)))
        if name == "ptoo_clear_constraints":
            return self._text(summary(ses.clear_constraints()))
        if name == "ptoo_save":
            ses._need_result()
            svg_path = args.get("svg_path")
            info = ses.save(svg_path, project=args.get("project", True),
                            overlay=args.get("overlay", True))
            return self._text({"saved": info, "metrics": summary(ses.state())["metrics"]})
        raise KeyError(name)                                     # pragma: no cover

    def _tools_call(self, params):
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in TOOL_NAMES:
            raise _RpcError(INVALID_PARAMS, f"unknown tool: {name}")
        if not isinstance(args, dict):
            raise _RpcError(INVALID_PARAMS, "arguments must be an object")
        try:
            result = self.call_tool(name, args)
        except SessionError as e:
            result = self._text(f"{e.code}: {e.message}", is_error=True)
        except ToolError as e:
            result = self._text(f"bad_request: {e}", is_error=True)
        except (TypeError, ValueError) as e:
            result = self._text(f"bad_params: {e}", is_error=True)
        if code_fingerprint() != self._code:              # F9.4: código editado depois de subir
            result["content"].append({"type": "text", "text": STALE_CODE})
        return result

    # ------------------------------------------------------------ protocolo
    def handle(self, msg):
        """Uma mensagem JSON-RPC (já decodificada) → a resposta (dict) ou None
        (notificação, ou resposta de um pedido nosso — não fazemos pedidos)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(msg.get("id") if isinstance(msg, dict) else None,
                          INVALID_REQUEST, "not a JSON-RPC 2.0 message")
        method = msg.get("method")
        if "id" not in msg or msg["id"] is None:
            return None                                       # notificação
        mid = msg["id"]
        if not isinstance(method, str):
            return None if ("result" in msg or "error" in msg) else _error(
                mid, INVALID_REQUEST, "missing method")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _error(mid, INVALID_PARAMS, "params must be an object")
        try:
            if method == "initialize":
                result = self._initialize(params)
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = self._tools_call(params)
            else:
                return _error(mid, METHOD_NOT_FOUND, f"method not found: {method}")
        except _RpcError as e:
            return _error(mid, e.code, e.message)
        except Exception as e:                                 # bug nosso: não derruba
            traceback.print_exc(file=sys.stderr)
            return _error(mid, INTERNAL_ERROR, f"internal error: {type(e).__name__}: {e}")
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _initialize(self, params):
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        self.initialized = True
        return {"protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "ptoo", "title": "PtoO (Photo to Outline)",
                               "version": __version__},
                "instructions": INSTRUCTIONS}

    def handle_line(self, line):
        """Uma linha do stdin → a linha de resposta (str, sem \\n) ou None."""
        line = line.strip()
        if not line:
            return None
        try:
            msg = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            return _dumps(_error(None, PARSE_ERROR, f"parse error: {e}"))
        if isinstance(msg, list):                  # lote (2025-03-26); as versões novas não têm
            out = [r for r in (self.handle(m) for m in msg) if r is not None]
            return _dumps(out) if out else None
        resp = self.handle(msg)
        return None if resp is None else _dumps(resp)

    def serve(self, stdin, stdout):
        """Laço de stdio: lê linhas (bytes) de `stdin`, escreve respostas em `stdout`."""
        for raw in stdin:
            out = self.handle_line(raw.decode("utf-8", errors="replace")
                                   if isinstance(raw, bytes) else raw)
            if out is not None:
                data = out + "\n"
                stdout.write(data.encode("utf-8") if _is_binary(stdout) else data)
                stdout.flush()


class _RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _is_binary(stream):
    return not hasattr(stream, "encoding") or "b" in getattr(stream, "mode", "")


def main():
    """`python -m ptoo mcp`: serve no stdio até o cliente fechar o stdin."""
    proto_out = sys.stdout.buffer
    sys.stdout = sys.stderr                  # nenhum print pode sujar o protocolo
    print(f"ptoo {__version__} MCP server on stdio", file=sys.stderr)
    try:
        McpServer().serve(sys.stdin.buffer, proto_out)
    except KeyboardInterrupt:
        pass
    return 0
