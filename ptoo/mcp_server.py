#!/usr/bin/env python3
# =============================================================================
# mcp_server.py — servidor MCP: a session.py como ferramentas para agentes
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
# Desenho (quem usa é um agente com contexto caro — cada token conta):
#   - 7 ferramentas, cada uma com um papel: open, run, view, edit, status, save, batch;
#   - os parâmetros vêm descritos NO esquema do ptoo_run (gerado de panel.FIELDS);
#   - rodar e editar devolvem um RESUMO curto: só o que mudou dos defaults, métricas
#     arredondadas e um `ok`; a dica de cada aviso vai só na 1ª vez da conexão;
#   - ver é uma ferramenta à parte (ptoo_view), imagem só quando o agente pede;
#   - salvar é explícito (ptoo_save, ou save=true no lote).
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
from ptoo import panel
from ptoo.contour import CONTAIN_COVERAGE, MAX_CUT_WARN_MM
from ptoo.pipeline import Params
from ptoo.session import Session, SessionError
from ptoo.geom import flatten_beziers
from ptoo.svg import CHECK_FLAG_BGR, CHECK_MASK_BGR, CHECK_OUTLINE_BGR, draw_holes

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # 1º = a nossa
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp")
VIEW_MAX_PX = 1024          # lado maior padrão da imagem devolvida (contexto do agente)
VIEW_LIMIT_PX = 2048
VIEW_MARGIN_MM = 8.0        # folga em volta da peça no enquadramento padrão da vista
GRID_STEPS_MM = (1, 2, 5, 10, 20, 50)
JPEG_QUALITY = 88
AI_POS_BGR = (60, 220, 60)      # clique da IA "é peça" (verde)
AI_NEG_BGR = (230, 60, 230)     # clique "não é peça" (magenta; o vermelho é a segmentação)
HEIGHT_BGR = (0, 150, 255)      # ponto de altura (F8.4; laranja)

# JSON-RPC
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = (
    -32700, -32600, -32601, -32602, -32603)

# o que fazer diante de cada aviso (vai junto do aviso só na 1ª vez da conexão)
HINTS = {
    "pocket_cuts_part": "ptoo_view region around at_mm (what=check and what=photo). Part really "
                        "there: lower min_dist_mm or ptoo_edit move the node out. With symmetry "
                        "the photo may be off (perspective): keep the cut only if a caliper "
                        "measurement agrees",
    "pocket_smaller_than_measured": "the segmentation missed a piece: ptoo_view what=photo on "
                                    "that side, then ptoo_run ai_points on the missing piece or "
                                    "ptoo_edit move the nodes out; or recheck the measurement",
    "parallax_disagrees": "ask whether the measurements are the overall length/width of the "
                          "whole part (connectors, tabs included); check a shadow on "
                          "what=photo; or give widest_z_mm instead",
    "pocket_undercontained": "lower min_dist_mm, then smooth_mm; or ptoo_edit move the node out",
    "outline_at_image_edge": "the part touches the edge of the white center and is cut there: "
                             "ask for a new photo with the part centered",
    "photo_tilted": "parallax makes the outline bigger: ask for a photo from straight above or "
                    "a pen-trace scan",
    "humble_flag": "unsupported stretch (orange in ptoo_view): check it, edit nodes if off",
    "humble_active": "little edge support: ptoo_view whole=true; a missed piece -> method ai",
    "ai_fallback": "photo segmentation, not AI: ptoo_view whole=true for missing pieces; retry "
                   "params={\"method\":\"ai\"} when the model is reachable",
    "ai_low_confidence": "ptoo_run ai_points on several spots of the part (label 0 on what is "
                         "not part)",
    "mask_smooth_removed_bump": "set mask_smooth_keep_bumps=true or lower mask_smooth_mm",
    "shape_fallback": "not the declared rounded rectangle: check corner_radius_mm or shape=off",
    "trace_ambiguous": "the pen trace closes a second region; check the scan",
    "level_out_of_range": "auto-level did not apply; use rot_deg for the fine angle",
    "fixed_segment_ignored": "a fixed segment could not be applied; redo it",
    "fixed_segment_not_spliced": "a fixed segment could not be applied; redo it",
    "fixed_segment_not_emitted": "a fixed segment could not be applied; redo it",
    "bezier_symmetry_skipped": "the outline crosses the axis more than twice; check the axis",
}

INSTRUCTIONS = """\
PtoO: photo (or pen-trace scan) of a part on the printed ArUco base -> SVG pocket outline in mm \
(gridfinity cut-out).

Before the hard work on a new part, ask the user: manufactured? symmetric (which axis)? equal \
corner radii? overall caliper length/width/height (or a drawing)? Put them in params \
part_length_mm, part_width_mm, part_height_mm: vs_measured_mm = pocket - measurement (long, \
short side); the pocket keeps a clearance per side, from the photo's precision by default \
(summary `precision_mm`; clearance_mm > 0 sets it), so expect about 2 x clearance. The \
photo is a clue, not the truth: parallax magnifies raised edges away from the point under the \
camera. With the camera from the EXIF, a measured length/width shrinks the \
outline to match it (summary `parallax`); without one, widest_z_mm (height of the widest \
section) does. Measure the whole part, not a sub-part (a board without its connectors). \
Mixed heights (a board with tall connectors) do not fit one correction: ptoo_run \
height_points [x, y, z] ON the edge of each raised part (its outer face) with its height \
above the paper pull back only that face; the rest keeps the measured correction.

Loop: ptoo_open -> ptoo_view -> ptoo_run (params, rot_deg, ai_points) / ptoo_edit (nodes) -> \
ptoo_view -> ptoo_save. Nothing is written before ptoo_save. A new image runs the AI with no \
clicks (photo segmentation with an ai_fallback warning when the model is unavailable).

Judge by `ok` (contains >= 0.99, max_cut_mm <= 0.3, pocket >= measured part + clearance) \
and look before saving: the numbers are \
measured against the segmentation, blind to what it missed (shiny connector, light side, thin \
tab) or a shadow it took. cyan = outline saved, thin red = segmentation, orange = unsupported \
stretch. min_dist_mm is the main lever: smaller = tighter, more nodes. With symmetry, check \
both sides on what=photo.

Coordinates: mm, Y up (photo at y <= 0), the frame of ptoo_view. Node numbers in ptoo_view are \
the `i` of ptoo_edit; insert/delete/straighten renumber them.

Screw holes: ptoo_edit holes {holes: [[x, y, d]]} (d = cut diameter, e.g. 3.4 for an M3 \
through hole) replaces the list; they go to their own SVG layer (blue circles in ptoo_view). \
snap=true (or a list of hole indexes) centers those on the hole the photo shows within 3 mm. Holes seen on a raised face \
are spread by parallax: prefer positions from a drawing or datasheet, placed on the photo by \
the snapped centers.\
"""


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
    """Só os parâmetros diferentes dos defaults. Os cliques da IA ficam fora: vão no bloco
    `ai`, já no referencial da tela."""
    base = Params().to_json()
    return {k: v for k, v in params_json.items()
            if k not in ("ai_points", "height_points") and base.get(k) != v}


def outline_bbox(state):
    """[x0, y0, x1, y1] (mm, Y para cima) que cobre a silhueta e os nós da curva."""
    pts = list(state["silhouette"]) + list(state["nodes"])
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def metrics_doc(m):
    """As métricas que decidem, curtas: `ok` = contém ≥ 0,99, corte ≤ 0,3 mm e, com a peça
    medida (F8.2), o pocket não menor que medida + 2 × folga (mais de 0,3 mm)."""
    vs = m.get("vs_measured_mm")
    need = m.get("measured_need_mm", 0.0)          # medida + folga dos dois lados
    fits = all(d is None or d >= need - MAX_CUT_WARN_MM for d in (vs or ()))
    doc = {"ok": bool(m["contain"] >= CONTAIN_COVERAGE
                      and m.get("max_cut_mm", 0.0) <= MAX_CUT_WARN_MM and fits),
           "contains": _r(m["contain"], 4), "max_cut_mm": _r(m.get("max_cut_mm"), 2),
           "part_mm": _r(m["obj_mm"]), "pocket_mm": _r(m.get("pocket_mm")),
           "clearance_mm": _r(m.get("clearance_mm")), "vs_measured_mm": _r(vs),
           "beziers": m["beziers"]}
    if "firm_frac" in m:
        doc["firm_edge"] = _r(m["firm_frac"], 2)
    if "shape" in m:
        doc["shape"] = _r(m["shape"], 2) if m["shape"] else "fallback"
    return {k: v for k, v in doc.items() if v is not None}


def summary(state, nodes=False, hinted=None):
    """O resumo que rodar/editar devolvem: o que o agente precisa para julgar e decidir.
    `hinted` = códigos cuja dica já foi dada nesta conexão (o conjunto é atualizado)."""
    doc = {**metrics_doc(state["metrics"]), "nodes": len(state["nodes"]),
           "bbox_mm": _r(outline_bbox(state) or [], 1)}
    params = _changed_params(state["params"])
    if params:
        doc["params"] = params
    rot = state["edits"].get("rot_deg", 0.0)
    if rot:
        doc["rot_deg"] = _r(rot, 3)
    # pins e retas da curva CORRENTE (um `move` já conta); pin fora de nó conta também
    pins = len(state["pinned"]) + len(state.get("extra_pins") or [])
    if pins:
        doc["pins"] = pins
    if state["lines"]:
        doc["lines"] = len(state["lines"])
    if state["edited"]:
        doc["edited"] = True
    if state.get("holes"):
        doc["holes"] = _r(state["holes"], 2)
    ai = state.get("ai")
    if ai and state["params"].get("method") == "ai":
        blk = {"score": _r(ai.get("score"), 3)}
        if state.get("ai_points"):
            blk["points"] = _r(state["ai_points"], 2)
        for k in ("rescued", "appendages"):       # caixa resgatada / saliências finas achadas
            if ai.get(k):
                blk[k] = list(ai[k]) if k == "rescued" else ai[k]
        doc["ai"] = blk
    cam = state.get("camera")
    if cam:                                   # F8.3: de onde veio a foto (a paralaxe)
        doc["camera"] = {"height_mm": round(cam["height_mm"]), "tilt_deg": _r(cam["tilt_deg"], 1),
                         "focal": cam["focal_from"]}
    br = state.get("base_refs")
    if br and (br.get("sheet") or br.get("ring")):   # F8.7: as réguas da folha que valeram
        doc["base_scale"] = {}
        if br.get("sheet"):
            doc["base_scale"]["sheet_pct"] = {k[0]: _r(v, 2) for k, v in br["sheet"].items()}
        if br.get("ring"):
            doc["base_scale"]["ring_pct"] = _r(br["ring"]["scale_pct"], 2)
    pr = state.get("precision")
    if pr:                                    # a precisão da foto, por lado, e a folga que deu
        doc["precision_mm"] = {"clearance": pr["clearance_mm"], "from": pr["source"],
                               "edge": _r(pr["edge_mm"], 2), "ring": _r(pr["frame_mm"], 2),
                               "scale": _r(pr["scale_mm"], 2)}
    px = state.get("parallax")
    if px:                                    # F8.3: a correção aplicada
        doc["parallax"] = {"z_mm": _r(px["z_mm"], 1), "shrink_pct": _r(100 * (1 - px["scale"]), 2),
                           "from": px["source"]}
        if px.get("points"):                  # F8.4: [x, y, z, face em mm] na tela
            doc["parallax"]["points"] = [
                [*_r(q[:2], 2), q[2], _r(r["edge_mm"], 1)]
                for q, r in zip(state.get("height_points") or [], px["points"])]
    warnings = []
    for n in state["notices"]:
        w = {"code": n["code"], "message": n["message"]}
        if n["code"] in HINTS and (hinted is None or n["code"] not in hinted):
            w["hint"] = HINTS[n["code"]]
            if hinted is not None:
                hinted.add(n["code"])
        warnings.append(w)
    if warnings:
        doc["warnings"] = warnings
    if nodes:
        pinned, lines = set(state["pinned"]), set(state["lines"])
        doc["node_list"] = [[i, *_r(p, 2)] + (["pin"] if i in pinned else [])
                            + (["line"] if i in lines else [])
                            for i, p in enumerate(state["nodes"])]
    return doc


def _obj(args, key):
    v = args.get(key)
    if v is not None and not isinstance(v, dict):
        raise ToolError(f"{key} must be an object")
    return v or {}


def params_schema():
    """Esquema JSON dos parâmetros (parciais) a partir de panel.FIELDS: o agente sabe o que
    pode mudar sem uma chamada a mais. Default, faixa e escolhas vêm da mesma fonte do app."""
    defaults = Params().to_json()
    props = {}
    for f in panel.FIELDS:
        d = {"number": {"type": "number"}, "bool": {"type": "boolean"},
             "text": {"type": "string"}}.get(f["kind"], {})
        if f["kind"] == "choice":
            d = {"enum": [c[0] for c in f["choices"]]}
        for k in ("min", "max"):
            if k in f:
                d["minimum" if k == "min" else "maximum"] = f[k]
        d["default"] = defaults[f["key"]]
        text = f["help"].split(". ")[0].rstrip(".")
        if f.get("method"):
            text += f" [{'/'.join(f['method'])}]"
        d["description"] = text
        props[f["key"]] = d
    return {"type": "object", "properties": props, "additionalProperties": False,
            "description": "partial: only the keys given change"}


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


def _draw_height_points(out, pts):
    """Os pontos de altura (F8.4): losango laranja com a altura ao lado."""
    h, w = out.shape[:2]
    n = 0
    for (x, y), z in pts:
        if not (0 <= x < w and 0 <= y < h):
            continue
        n += 1
        c = (round(x), round(y))
        cv2.drawMarker(out, c, (0, 0, 0), cv2.MARKER_DIAMOND, 18, 5, cv2.LINE_AA)
        cv2.drawMarker(out, c, HEIGHT_BGR, cv2.MARKER_DIAMOND, 16, 2, cv2.LINE_AA)
        t = f"z{z:g}"
        cv2.putText(out, t, (c[0] + 10, c[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3,
                    cv2.LINE_AA)
        cv2.putText(out, t, (c[0] + 10, c[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45, HEIGHT_BGR, 1,
                    cv2.LINE_AA)
    return n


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
        draw_holes(out, st["holes"], to_out, s / mmpp)
    step = _draw_grid(out, px0, py0, mmpp, s) if grid else None
    nodes_info = None
    if show_nodes and what == "check":
        drawn, labelled = _draw_nodes(out, [(i, to_out(p)) for i, p in enumerate(st["nodes"])],
                                      set(st["pinned"]))
        nodes_info = {"drawn": drawn, "labelled": labelled}
    ai_drawn = None
    if what == "check" and st.get("ai_points"):
        ai_drawn = _draw_ai_points(out, [(to_out(q[:2]), q[2]) for q in st["ai_points"]])
    hp_drawn = None
    if what == "check" and st.get("height_points"):
        hp_drawn = _draw_height_points(out, [(to_out(q[:2]), q[2]) for q in st["height_points"]])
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
    if hp_drawn is not None:
        info["height_points"] = hp_drawn
    if what == "check":
        info["legend"] = ("cyan = outline to be saved; thin red = segmentation; orange = "
                          "unsupported stretch; blue circle + cross = screw hole; numbered "
                          "dots = nodes (yellow = pinned; a "
                          "dot without a number had no room: zoom in); grey grid with mm "
                          "values on the top and left edges"
                          + ("; green + / magenta x = AI click on part / not part"
                             if ai_drawn is not None else "")
                          + ("; orange diamond zN = height point (N mm above the paper)"
                             if hp_drawn is not None else ""))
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
        return [os.path.join(folder, f) for f in sorted(os.listdir(folder))
                if os.path.isfile(os.path.join(folder, f))
                and os.path.splitext(f)[1].lower() in IMAGE_EXTS
                and not f.startswith("_overlay_")]
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ToolError("paths must be a list of file paths")
    out = []
    for p in paths:                                  # aceita padrões (*.jpg)
        out.extend(sorted(glob.glob(p)) if any(c in p for c in "*?[") else [p])
    return out


def run_batch(args):
    files = _batch_files(args)
    if not files:
        raise ToolError("no images found")
    changes = _obj(args, "params")
    save = bool(args.get("save", False))
    folder = args.get("folder")
    rows = []
    for path in files:
        path = os.path.normpath(path)
        # com folder, a pasta vai uma vez no topo e a linha leva só o nome
        row = {"file": os.path.basename(path) if folder else path}
        ses = Session()
        try:
            kind, st = ses.load(path, changes)
            if kind == "project":
                row["project"] = True
            row.update(metrics_doc(st["metrics"]))
            codes = [n["code"] for n in st["notices"]]
            if codes:
                row["warnings"] = codes
            if save:
                row["saved"] = os.path.normpath(ses.save()["path"])
        except SessionError as e:
            row.update({"ok": False, "error": f"{e.code}: {e.message}"})
        rows.append(row)
    doc = {"count": len(rows), "rows": rows,
           "needs_attention": [r["file"] for r in rows if not r["ok"] or r.get("warnings")]}
    if folder:
        doc = {"folder": os.path.normpath(folder), **doc}
    return doc


# ---------------------------------------------------------------------------- ferramentas
_XY = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
_PARAMS_REF = {"type": "object", "description": "partial parameters, same keys as ptoo_run"}
_RO = {"readOnlyHint": True, "openWorldHint": False}

TOOLS = [
    {"name": "ptoo_open",
     "description": "Open and run an image of a part on the base (photo or pen-trace scan) or a "
                    ".ptoo.json project. An image with a project next to it opens the project; "
                    "params are applied on top. Returns the summary.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "absolute path"},
         "params": _PARAMS_REF},
         "required": ["path"], "additionalProperties": False},
     "annotations": _RO},
    {"name": "ptoo_run",
     "description": "Re-run the open image. All optional: params (partial), rot_deg (absolute "
                    "manual rotation, + = counter-clockwise), ai_points ([x, y, 1 part | 0 not "
                    "part] in the ptoo_view frame; switches to method ai; [] = automatic), "
                    "height_points ([x, y, z] in the ptoo_view frame: a point ON the edge of a "
                    "raised part and its height above the paper; only that face of the edge "
                    "is pulled back by its own parallax; [] = none), "
                    "clear_pins (drop pins and fixed lines). Pins and fixed lines are kept "
                    "otherwise; free node edits are lost. No arguments = the current summary.",
     "inputSchema": {"type": "object", "properties": {
         "params": params_schema(),
         "rot_deg": {"type": "number"},
         "ai_points": {"type": "array", "items": {"type": "array", "items": {"type": "number"},
                                                  "minItems": 2, "maxItems": 3}},
         "height_points": {"type": "array", "items": {"type": "array",
                                                      "items": {"type": "number"},
                                                      "minItems": 3, "maxItems": 3}},
         "clear_pins": {"type": "boolean"}},
         "additionalProperties": False},
     "annotations": {**_RO, "openWorldHint": True}},
    {"name": "ptoo_view",
     "description": "JPEG of the outline over the rectified photo (what=check: numbered nodes, "
                    "mm grid), the raw segmentation (mask) or the photo alone. Framed on the "
                    "part; region=[x0,y0,x1,y1] mm zooms in (up to 8x), whole=true shows the "
                    "whole photo. The text gives the px <-> mm mapping.",
     "inputSchema": {"type": "object", "properties": {
         "what": {"type": "string", "enum": ["check", "mask", "photo"], "default": "check"},
         "region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
         "whole": {"type": "boolean", "default": False},
         "max_px": {"type": "integer", "default": VIEW_MAX_PX, "minimum": 128,
                    "maximum": VIEW_LIMIT_PX}},
         "additionalProperties": False},
     "annotations": {**_RO, "idempotentHint": True}},
    {"name": "ptoo_edit",
     "description": "One node edit, mm, Y up, indexes as in ptoo_view. move {i, xy} (node "
                    "becomes a pin) | insert {segment, xy} (on the segment from node `segment` "
                    "to the next) | delete {i} | straighten {i, j} (fixed straight line) | "
                    "toggle_pin {i} | handle {i, side, xy} | align {sel, axis} | "
                    "move_selection {sel, xy: delta} | mirror {keep: low|high} (needs symmetry) "
                    "| holes {holes: [[x, y, d]], snap} (screw holes, replaces the list) "
                    "| reset | undo | redo. Pins, straight lines and holes survive a re-run.",
     "inputSchema": {"type": "object", "properties": {
         "op": {"type": "string", "enum": list(Session.EDIT_OPS)},
         "i": {"type": "integer"}, "j": {"type": "integer"}, "segment": {"type": "integer"},
         "xy": _XY, "side": {"type": "string", "enum": ["in", "out"]},
         "sel": {"type": "array", "items": {"type": "integer"}},
         "axis": {"type": "string", "enum": ["vertical", "horizontal"]},
         "keep": {"type": "string", "enum": ["low", "high"]},
         "holes": {"type": "array", "items": {"type": "array", "items": {"type": "number"},
                                               "minItems": 3, "maxItems": 3}},
         "snap": {"oneOf": [{"type": "boolean"},
                            {"type": "array", "items": {"type": "integer"}}],
                  "default": False}},
         "required": ["op"], "additionalProperties": False},
     "annotations": _RO},
    {"name": "ptoo_status",
     "description": "The summary of the open outline, plus the paths; nodes=true adds "
                    "node_list rows [i, x, y, \"pin\"?, \"line\"? (straight to the next)].",
     "inputSchema": {"type": "object", "properties": {"nodes": {"type": "boolean"}},
                     "additionalProperties": False},
     "annotations": {**_RO, "idempotentHint": True}},
    {"name": "ptoo_save",
     "description": "Write the current outline: SVG (default: next to the image), check image "
                    "_overlay_<name>.png and the .ptoo.json project. Overwrites them.",
     "inputSchema": {"type": "object", "properties": {"svg_path": {"type": "string"}},
                     "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
                     "openWorldHint": False}},
    {"name": "ptoo_batch",
     "description": "Run every image of a folder (or paths, wildcards allowed), each in its own "
                    "session (the open one is untouched): one row of metrics each, plus the "
                    "files that need attention. save=true writes them like ptoo_save.",
     "inputSchema": {"type": "object", "properties": {
         "folder": {"type": "string"}, "paths": {"type": "array", "items": {"type": "string"}},
         "params": _PARAMS_REF, "save": {"type": "boolean", "default": False}},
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
        self._hinted = set()          # avisos cuja dica já foi dada nesta conexão
        self._legend = False          # a legenda da vista vai só na 1ª vez

    # ------------------------------------------------------------ ferramentas
    def _text(self, obj, is_error=False):
        return {"content": [{"type": "text", "text": obj if isinstance(obj, str)
                             else _dumps(obj)}], "isError": is_error}

    def _summary(self, st, **kw):
        return summary(st, hinted=self._hinted, **kw)

    def _paths(self):
        ses = self.session
        return {"image": ses.image_path, "project": ses.project_path}

    def call_tool(self, name, args):
        ses = self.session
        if name == "ptoo_batch":
            return self._text(run_batch(args))
        if name == "ptoo_open":
            path = args.get("path")
            if not isinstance(path, str) or not path:
                raise ToolError("path is required")
            kind, st = ses.load(path, _obj(args, "params"))
            return self._text({"opened": kind, **self._paths(), **self._summary(st)})
        if name == "ptoo_status":
            return self._text({**self._paths(),
                               **self._summary(ses.state(), nodes=bool(args.get("nodes")))})
        if name == "ptoo_run":
            return self._text(self._summary(self._run(args)))
        if name == "ptoo_view":
            img, info = render_view(ses, args.get("what", "check"), args.get("region"),
                                    args.get("max_px", VIEW_MAX_PX),
                                    whole=bool(args.get("whole", False)))
            if "legend" in info and self._legend:
                del info["legend"]
            self._legend = True
            return {"content": [_image_content(img), {"type": "text", "text": _dumps(info)}],
                    "isError": False}
        if name == "ptoo_edit":
            before = len(ses.state()["nodes"]) if ses.result is not None else None
            st = ses.edit(dict(args))
            doc = self._summary(st)
            if before is not None and len(st["nodes"]) != before:
                if args.get("op") == "insert" and isinstance(args.get("xy"), list):
                    x, y = args["xy"]
                    doc["new_node"] = min(range(len(st["nodes"])), key=lambda k: (
                        st["nodes"][k][0] - x) ** 2 + (st["nodes"][k][1] - y) ** 2)
                doc["note"] = f"nodes renumbered ({before} -> {len(st['nodes'])}): view again"
            return self._text(doc)
        if name == "ptoo_save":
            ses._need_result()
            info = ses.save(args.get("svg_path"))
            return self._text({"saved": info, **metrics_doc(ses.metrics())})
        raise KeyError(name)                                     # pragma: no cover

    def _run(self, args):
        """ptoo_run: parâmetros, cliques da IA, soltar pins e giro, nessa ordem (cada um é
        um run; os estágios que não mudam vêm do cache)."""
        ses = self.session
        ses._need_result()
        changes, pts = _obj(args, "params"), args.get("ai_points")
        hps = args.get("height_points")
        st = None
        if pts is not None:
            if not isinstance(pts, list):
                raise ToolError("ai_points must be a list of [x_mm, y_mm, label]")
            st = ses.set_ai_points(pts, ses.result.params.replace(**changes))
        if hps is not None:
            st = ses.set_height_points(hps, None if pts is not None
                                       else ses.result.params.replace(**changes))
        elif changes and pts is None:
            st = ses.run(ses.result.params.replace(**changes))
        if args.get("clear_pins"):
            st = ses.clear_constraints()
        if args.get("rot_deg") is not None:
            st = ses.rotate(args["rot_deg"])
        return st or ses.state()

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
        if code_fingerprint() != self._code:              # código editado depois de subir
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
