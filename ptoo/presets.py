#!/usr/bin/env python3
# =============================================================================
# presets.py — o painel de parâmetros do app como DADOS (fonte única do front)
# -----------------------------------------------------------------------------
# Grupos e campos (rótulo, faixa, ajuda — texto que o usuário vê, em inglês: D3)
# e as predefinições. `method` num campo = os métodos em que ele vale (lista).
# `ai_points` (os cliques da IA) é parâmetro mas não é campo: vem da ferramenta de
# cliques sobre a foto. O front monta o painel a partir de `ui_spec()`; nada de
# parâmetro é escrito à mão no JS. Todo campo é um campo de `Params` (teste).
#
# Predefinições = receitas vencedoras da v1 (runs.tsv, as mesmas do golden em
# tests/golden/v1_metrics.json), sem o que era específico de uma peça (eixo de
# simetria, raio de canto, limiar de brilho). Aplicar uma predefinição parte dos
# defaults e aplica os valores dela.
#
# Revisão com o uso real (F5.3): cada predefinição de foto rodou nas 8 amostras
# de samples/ (com o limiar, o eixo e o raio de cada peça). Os defaults puros
# deixam o pocket MENOR que a peça em 5 das 8 (até −1,08 mm na trena); a
# "detailed" é a mais robusta com poucos nós — contém ≥ 0,998 em todas, folga
# ≥ −0,26 mm (−0,33 no OpenCV 5.1, igual à da receita vencedora da v1 nele) — e
# é a vencedora da v1 em 4 delas. Por isso foi a predefinição
# INICIAL do app até a F9.5. `ptoo run` sem flags continua nos defaults puros
# (paridade com a v1); `--preset` escolhe uma destas.
#
# F9.5 — a IA como padrão: a predefinição inicial (START_PRESET, a 1ª da lista) é a
# "detailed" com `method: ai`. No banco de medidas reais (bench/parts.json) a IA sem
# cliques acerta as 9 peças e a foto, 1 (o thermpro); nas 8 amostras a IA contém
# 1,0000 com corte máximo ≤ 0,40 mm (a foto chegava a 1,51). A foto fica como
# comparação e como RESERVA (FALLBACK_PRESET): abrir uma foto sem o modelo disponível
# (sem rede na 1ª vez) roda a foto com um aviso em vez de falhar.
# =============================================================================

from ptoo import pipeline as PL
from ptoo.contour import CONTAIN_COVERAGE, MAX_CUT_WARN_MM

# grupo → campos; cada campo: key (Params), label, kind, e opcionais
GROUPS = [
    {"id": "input", "label": "Input", "fields": [
        {"key": "method", "label": "Image", "kind": "choice",
         "choices": [["photo", "Photo of the part"], ["trace", "Pen trace scan"],
                     ["ai", "Photo · AI (click the part)"]],
         "help": "Photo: the part is segmented from the photo. Pen trace: the outline is the "
                 "inside of a pen line drawn around the part (no shadow, no parallax). AI: a "
                 "model finds the part (light, grey or shiny parts on the white paper); "
                 "click several spots on the part with the AI tool to guide it."},
    ]},
    {"id": "segmentation", "label": "Segmentation", "fields": [
        {"key": "ai_band_mm", "label": "Edge growth", "kind": "number", "method": ["ai"],
         "unit": "mm", "min": 0, "max": 4, "step": 0.25,
         "help": "How far the photo segmentation may push the AI edge outward (it never "
                 "cuts into it). The model edge sits slightly inside rounded edges; "
                 "0 = the model edge only."},
        {"key": "shadow", "label": "Shadow", "kind": "choice", "method": ["photo", "ai"],
         "choices": [["off", "Keep"], ["remove", "Remove"], ["texture", "Remove (texture)"]],
         "help": "How to treat the cast shadow next to the part."},
        {"key": "val_frac", "label": "Brightness threshold", "kind": "number",
         "method": ["photo", "ai"], "min": 0.05, "max": 0.95, "step": 0.01,
         "help": "Fraction of the paper brightness below which a pixel is part. Raise it "
                 "for light parts, lower it for dark shadows."},
        {"key": "humble", "label": "Unsupported edges", "kind": "choice",
         "method": ["photo", "ai"],
         "choices": [["auto", "Auto"], ["on", "Always chord"], ["off", "Never"]],
         "help": "Replace edge stretches without visual support by straight chords. "
                 "With AI, auto = off (the model edge does not need grey contrast)."},
        {"key": "trace_smooth_mm", "label": "Pen line cleanup", "kind": "number",
         "method": ["trace"], "unit": "mm", "min": 0, "max": 3, "step": 0.1,
         "help": "Removes hatching and retrace jitter from the pen line."},
    ]},
    {"id": "shape", "label": "Shape / Symmetry", "fields": [
        {"key": "level", "label": "Auto-level", "kind": "choice",
         "choices": [[None, "Auto (trace only)"], ["auto", "On"], ["off", "Off"]],
         "help": "Straighten a part that was placed slightly rotated."},
        {"key": "symmetry", "label": "Symmetry", "kind": "choice",
         "choices": [["none", "None"], ["vertical", "Vertical axis"],
                     ["horizontal", "Horizontal axis"], ["both", "Both axes"]],
         "help": "Mirror the silhouette across the axis through its center."},
        {"key": "mask_smooth_mm", "label": "Silhouette smoothing", "kind": "number",
         "unit": "mm", "min": 0, "max": 6, "step": 0.5,
         "help": "Smooths the segmented silhouette before fitting (0 = off)."},
        {"key": "mask_smooth_keep_bumps", "label": "Keep convex bumps", "kind": "bool",
         "help": "Smoothing never removes outward bumps (buttons, tabs)."},
        {"key": "shape", "label": "Declared shape", "kind": "choice",
         "choices": [["off", "Free"], ["rect", "Rounded rectangle"]],
         "help": "Build the pocket as an exact rounded rectangle when the part is one."},
        {"key": "corner_radius_mm", "label": "Corner radius", "kind": "number", "unit": "mm",
         "min": 0, "max": 30, "step": 0.5,
         "help": "Measured corner radius of the part (0 = detect)."},
    ]},
    {"id": "pocket", "label": "Pocket", "fields": [
        {"key": "min_dist_mm", "label": "Anchor spacing", "kind": "number", "unit": "mm",
         "min": 0.5, "max": 20, "step": 0.5,
         "help": "Minimum distance between anchors. Smaller = tighter pocket, more nodes."},
        {"key": "smooth_mm", "label": "Outline smoothing", "kind": "number", "unit": "mm",
         "min": 0.5, "max": 12, "step": 0.5,
         "help": "Low-pass window of the outline before anchoring."},
        {"key": "pocket_eps_mm", "label": "Allowed penetration", "kind": "number",
         "unit": "mm", "min": 0, "max": 1, "step": 0.05,
         "help": "How far the pocket may cut into the part (0 = never)."},
    ]},
    {"id": "advanced", "label": "Advanced", "advanced": True, "fields": [
        {"key": "line_tol_mm", "label": "Straight-run tolerance", "kind": "number",
         "unit": "mm", "min": 0, "max": 2, "step": 0.05,
         "help": "Detects straight stretches (0 = off)."},
        {"key": "arc_tol_mm", "label": "Arc tolerance", "kind": "number", "unit": "mm",
         "min": 0, "max": 2, "step": 0.05, "help": "Detects circular arcs (0 = off)."},
        {"key": "faithful", "label": "Faithful outline", "kind": "bool",
         "help": "Follow the part (bounding box = part) instead of building a pocket."},
        {"key": "simplify_mm", "label": "Hull simplification", "kind": "number", "unit": "mm",
         "min": 0.1, "max": 6, "step": 0.1, "help": "Faithful mode only."},
        {"key": "dict_name", "label": "ArUco dictionary", "kind": "text",
         "help": "Must match the dictionary of the printed base."},
    ]},
]

_BASE = {"shadow": "remove", "smooth_mm": 2.5, "pocket_eps_mm": 0.0, "mask_smooth_mm": 2.0}

START_PRESET = "ai"
FALLBACK_PRESET = "photo_detailed"     # sem o modelo da IA

PRESETS = [
    {"id": "ai", "label": "AI · general",
     "params": {**_BASE, "method": "ai", "min_dist_mm": 10.0, "mask_smooth_keep_bumps": True},
     "help": "The starting point: a model finds the whole part, no clicks needed (it found "
             "all 9 test parts against their real measurements). Click on the part with the "
             "AI tool only if a piece is missing."},
    {"id": "photo_detailed", "label": "Photo · general",
     "params": {**_BASE, "min_dist_mm": 10.0, "mask_smooth_keep_bumps": True},
     "help": "The photo segmentation without the AI model (for comparison, or when the model "
             "is not available): the pocket held every sample part with few nodes (v1 "
             "winners: multimeter, Raspberry Pi)."},
    {"id": "photo_tight", "label": "Photo · tight pocket",
     "params": {**_BASE, "min_dist_mm": 4.0, "mask_smooth_keep_bumps": True},
     "help": "Simple rounded parts photographed with a shadow (v1 winner: thermpro)."},
    {"id": "photo_fine", "label": "Photo · fine detail",
     "params": {**_BASE, "min_dist_mm": 2.0, "mask_smooth_keep_bumps": True},
     "help": "Small parts with fine features (v1 winners: zoerax, one blade)."},
    {"id": "photo_rect", "label": "Photo · rounded rectangle",
     "params": {**_BASE, "min_dist_mm": 1.5, "shape": "rect"},
     "help": "Boxy parts: exact rounded rectangle; set the measured corner radius "
             "(v1 winner: USB case)."},
    {"id": "trace", "label": "Pen trace",
     "params": {"method": "trace", "min_dist_mm": 4.0, "smooth_mm": 2.5,
                "pocket_eps_mm": 0.0, "mask_smooth_mm": 2.0},
     "help": "Scan of a pen line traced around the part (v1 winner: thermpro traced)."},
    {"id": "default", "label": "Plain defaults", "params": {},
     "help": "The bare parameter defaults (no shadow removal), the same as `ptoo run` "
             "without options. On most sample photos the pocket came out smaller than "
             "the part."},
]


def preset_params(preset_id):
    """Os valores de uma predefinição (sobre os defaults); KeyError se não existe."""
    for p in PRESETS:
        if p["id"] == preset_id:
            return dict(p["params"])
    raise KeyError(preset_id)


def ui_spec():
    """O que o front precisa para montar o painel: grupos, defaults e predefinições."""
    return {"groups": GROUPS, "defaults": PL.Params().to_json(), "presets": PRESETS,
            "start_preset": START_PRESET, "fallback_preset": FALLBACK_PRESET,
            "contain_limit": CONTAIN_COVERAGE,
            "max_cut_limit": MAX_CUT_WARN_MM}
