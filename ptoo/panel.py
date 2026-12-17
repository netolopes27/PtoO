#!/usr/bin/env python3
# =============================================================================
# panel.py — os parâmetros como DADOS (fonte única do app, da CLI e do MCP)
# -----------------------------------------------------------------------------
# Grupos e campos (rótulo, faixa, ajuda — texto que o usuário vê, em inglês: D3).
# `method` num campo = os métodos em que ele vale. Todo campo é um campo de
# `Params` (teste); `ai_points` (os cliques da IA) é parâmetro mas não é campo:
# vem da ferramenta de cliques sobre a foto. Os defaults são os de `Params`.
# O app monta o painel de `ui_spec()`, a CLI gera as flags de `FIELDS` e o MCP
# descreve os parâmetros no esquema do `ptoo_run` a partir de `FIELDS`.
# =============================================================================

from ptoo import pipeline as PL
from ptoo.contour import CONTAIN_COVERAGE, MAX_CUT_WARN_MM

# grupo → campos; cada campo: key (Params), label, kind, e opcionais
GROUPS = [
    {"id": "input", "label": "Input", "fields": [
        {"key": "method", "label": "Image", "kind": "choice",
         "choices": [["ai", "Photo · AI"], ["photo", "Photo · no AI"],
                     ["trace", "Pen trace scan"]],
         "help": "ai = a model finds the whole part with no clicks (default); photo = the "
                 "classic segmentation, used automatically when the model is not available; "
                 "trace = the inside of a pen line drawn around the part (no shadow, no "
                 "parallax). With AI, click spots on the part with the AI tool only if a "
                 "piece is missing."},
    ]},
    {"id": "segmentation", "label": "Segmentation", "fields": [
        {"key": "ai_band_mm", "label": "Edge growth", "kind": "number", "method": ["ai"],
         "unit": "mm", "min": 0, "max": 4, "step": 0.25,
         "help": "How far the photo segmentation may push the AI edge outward (it never "
                 "cuts into it). The model edge sits slightly inside rounded edges; "
                 "0 = the model edge only."},
        {"key": "ai_edge_mm", "label": "Edge to contrast", "kind": "number", "method": ["ai"],
         "unit": "mm", "min": 0, "max": 3, "step": 0.25,
         "help": "How far the AI edge may move outward to where the color is halfway between "
                 "the part and the paper (never inward; where they barely differ, the model "
                 "edge stays). 0 = off."},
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
         "choices": [[None, "Auto (AI and trace)"], ["auto", "On"], ["off", "Off"]],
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
         "help": "Measured corner radius of the part (radius gauge); the pocket adds the "
                 "clearance (0 = detect)."},
    ]},
    {"id": "pocket", "label": "Pocket", "fields": [
        {"key": "min_dist_mm", "label": "Anchor spacing", "kind": "number", "unit": "mm",
         "min": 0.5, "max": 20, "step": 0.5,
         "help": "Smaller = tighter pocket with more nodes (minimum distance between "
                 "anchors)."},
        {"key": "smooth_mm", "label": "Outline smoothing", "kind": "number", "unit": "mm",
         "min": 0.5, "max": 12, "step": 0.5,
         "help": "Low-pass window of the outline before anchoring."},
        {"key": "clearance_mm", "label": "Clearance", "kind": "number", "unit": "mm",
         "min": 0, "max": 3, "step": 0.05,
         "help": "Gap between the part and the pocket wall, per side. 0 = from the photo's "
                 "precision (how soft the part's edge is, the guide ring fit, how well the "
                 "sheet gives the scale); a value above 0 is used as it is."},
        {"key": "pocket_eps_mm", "label": "Allowed penetration", "kind": "number",
         "unit": "mm", "min": 0, "max": 1, "step": 0.05,
         "help": "How far the pocket may cut into the part (0 = never)."},
    ]},
    {"id": "measurements", "label": "Measurements", "fields": [
        {"key": "part_length_mm", "label": "Measured length", "kind": "number", "unit": "mm",
         "min": 0, "max": 400, "step": 0.1,
         "help": "Overall longest side of the part, from a caliper or a drawing (0 = not "
                 "measured): the pocket is checked against it, and with a camera the photo "
                 "is corrected for parallax to match it."},
        {"key": "part_width_mm", "label": "Measured width", "kind": "number", "unit": "mm",
         "min": 0, "max": 400, "step": 0.1,
         "help": "Overall shortest side of the part, from a caliper or a drawing (0 = not "
                 "measured): the pocket is checked against it, and with a camera the photo "
                 "is corrected for parallax to match it."},
        {"key": "part_height_mm", "label": "Measured height", "kind": "number", "unit": "mm",
         "min": 0, "max": 200, "step": 0.1,
         "help": "Height of the part above the paper (0 = not measured): a parallax "
                 "correction that needs an edge higher than this is refused."},
        {"key": "widest_z_mm", "label": "Widest section height", "kind": "number",
         "method": ["photo", "ai"], "unit": "mm", "min": 0, "max": 200, "step": 0.5,
         "help": "Without a measured length or width: height above the paper of the part's "
                 "widest section (0 = unknown). The camera sees it magnified; the outline "
                 "shrinks to match."},
        {"key": "parallax", "label": "Parallax", "kind": "choice", "method": ["photo", "ai"],
         "choices": [["auto", "Correct"], ["off", "Off"]],
         "help": "Correct the magnification of raised edges (needs the camera from the "
                 "photo's EXIF and a measurement or the widest section height)."},
        {"key": "base_span_mm", "label": "Printed base check", "kind": "number", "unit": "mm",
         "min": 0, "max": 135, "step": 0.01,
         "help": "Caliper distance over the first 5 markers of the top row of the printed "
                 "base, outer edge to outer edge (nominal 120.4 mm). Corrects a printer that "
                 "shrank or stretched the base (0 = trust the print)."},
        {"key": "base_refs", "label": "Sheet and ring scale", "kind": "choice",
         "choices": [["auto", "Use"], ["off", "Markers only"]],
         "help": "Use the A4 sheet edges (the printer scale, when the base was not measured) "
                 "and the printed guide ring around the part (the scale where the part lies; "
                 "a sheet that lifts at the edges fools the markers)."},
    ]},
    {"id": "advanced", "label": "Advanced", "advanced": True, "fields": [
        {"key": "line_tol_mm", "label": "Straight-run tolerance", "kind": "number",
         "unit": "mm", "min": 0, "max": 2, "step": 0.05,
         "help": "Detects straight stretches (0 = off)."},
        {"key": "arc_tol_mm", "label": "Arc tolerance", "kind": "number", "unit": "mm",
         "min": 0, "max": 2, "step": 0.05, "help": "Detects circular arcs (0 = off)."},
        {"key": "dict_name", "label": "ArUco dictionary", "kind": "text",
         "help": "Must match the dictionary of the printed base."},
    ]},
]

FIELDS = [f for g in GROUPS for f in g["fields"]]


def ui_spec():
    """O que o front precisa para montar o painel: grupos, defaults e limites."""
    return {"groups": GROUPS, "defaults": PL.Params().to_json(),
            "contain_limit": CONTAIN_COVERAGE, "max_cut_limit": MAX_CUT_WARN_MM}
