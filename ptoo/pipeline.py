#!/usr/bin/env python3
# =============================================================================
# pipeline.py — o pipeline da v2: Params / Edits / Result + estágios com cache
# -----------------------------------------------------------------------------
# Substitui o generate_outline da v1 (~30 kwargs, 4 flags return_* que mudavam a
# tupla, cache global _ANCHORED_CACHE). design.md §Pipeline:
#
#   rectify(img, dict)            ← caro, 1× por imagem
#     → embed                     ← só no método ai: o codificador do modelo, 1× por foto
#     → segment(params.seg)       ← método: photo | trace | ai
#     → mask_ops(params.mask)     ← level, symmetry, regularize, humble
#     → orient(edits.rot)         ← giro manual: gira foto + máscara juntas
#     → outline(edits.pins/segs)  ← pins e segmentos fixos deformam/costuram a silhueta
#     → fit(params.fit)           ← min-dist, line/arc tol, shape…
#     → metrics                   ← contém, folga, nós, corte máximo
#
# Cada estágio é memoizado no objeto Pipeline (uma entrada por estágio, sem estado
# global) pela fatia de parâmetros que ele usa + a chave do estágio anterior: mudar
# `min_dist_mm` refaz só fit + metrics — é o que viabiliza a prévia ao vivo. Os
# avisos (diag) de cada estágio são guardados junto com o resultado e REEMITIDOS
# quando o estágio vem do cache, para o Result sempre trazer todos.
# =============================================================================

import dataclasses
import json
from dataclasses import dataclass, field

import cv2
import numpy as np

from ptoo import diag
from ptoo.constraints import (adjust_rot_affine, apply_pins, apply_segments, emit_lone_pins,
                              splice_fixed_cubics)
from ptoo.contour import (CONTAIN_COVERAGE, CONTAIN_TOL_MM, MAX_CUT_WARN_MM, coverage,
                          extent, extract_outline, max_cut, offset_outline)
from ptoo.fit.anchored import fit_closed_beziers_anchored
from ptoo.fit.anchors import ANCHOR_MIN_DIST_MM
from ptoo.fit.primitives import ARC_TOL_MM, CORNER_RADIUS_MM, LINE_TOL_MM
from ptoo.geom import flatten_beziers, size
from ptoo.maskops import (humble_rewrite, level_rect_and_mask,
                          regularize_silhouette, symmetrize_mask)
from ptoo import parallax as PX
from ptoo import precision as PREC
from ptoo import segment_ai as AI
from ptoo import target as CT
from ptoo.rectify import BASE_REFS, DICT_NAME, GridDetectionError, base_scale, rectify_photo
from ptoo.segment_photo import SEG_VAL_FRAC, normalize_illumination, segment_tool
from ptoo.segment_trace import TRACE_SMOOTH_MM, segment_trace
from ptoo.svg import _svg_from_cubics, render_overlay

CLEARANCE_MM = 0.0          # 0 = a folga sai da precisão da foto (precision.py)
CLEARANCE_MAX_MM = 3.0
PARALLAXES = ("auto", "off")
PARALLAX_MIN_SCALE = 0.90    # encolher mais que 10 % = a medida não é a da peça (ou sombra)
PARALLAX_Z_TOL_MM = 1.5      # z da medida acima da altura da peça + isto = discordam
METHODS = ("ai", "photo", "trace")
SHADOWS = ("off", "remove", "texture")
LEVELS = ("off", "auto")
SYMMETRIES = ("none", "vertical", "horizontal", "both")
HUMBLES = ("auto", "on", "off")
SHAPES = ("off", "rect")


@dataclass(frozen=True)
class Params:
    """Parâmetros do pipeline. Serializável em JSON. Os defaults são a receita geral (a IA
    sem cliques; medida no banco, bench/parts.json): `method="photo"` é a reserva sem o
    modelo e `"trace"` o scan do traço a caneta.

    `level=None` = automático por método: 'auto' no traço e na IA, 'off' na foto (a
    reserva segue a v1 e o golden).
    `shadow`, `val_frac` e `humble` valem nos métodos 'photo' e 'ai' (na IA, a
    segmentação clássica cresce a borda do modelo); `trace_smooth_mm` só no 'trace'.
    `ai_points` = cliques da IA [(x_mm, y_mm, rótulo 1 = peça / 0 = não é peça)] no
    referencial da SEGMENTAÇÃO (canvas retificado, antes de nível e giro; Y p/ cima);
    vazio = caixa automática. `ai_band_mm` = até onde a clássica cresce a borda;
    `ai_edge_mm` = até onde ela avança ao meio-contraste peça × papel (F9.4).

    `part_*_mm` = medidas TOTAIS da peça (paquímetro ou desenho; 0 = não medida, F8.2): as
    métricas (pocket − medida) e o aviso de pocket menor que a peça; com câmera, comprimento e
    largura dão também a paralaxe (F8.3), e a altura limita o z que elas podem pedir.

    `parallax` / `widest_z_mm` (F8.3): `auto` corrige a borda levantada quando há câmera e
    medida (ou a altura da seção mais larga, `widest_z_mm`); `off` deixa a foto como está.
    `height_points` (F8.4) = [(x_mm, y_mm, z_mm)] no referencial da SEGMENTAÇÃO: a altura
    acima do papel da face da borda clicada; só essa face recua por essa altura (alturas
    misturadas: os conectores do Pi), o resto pela altura base.

    `base_span_mm` = o vão da base impressa medido no paquímetro (F8.3; 0 = confiar na
    impressão): corrige a escala da folha que a impressora encolheu ou esticou.
    `base_refs` (F8.7) = 'auto': sem o vão medido, as bordas da folha A4 dão essa escala; o
    anel-guia dá a escala local do miolo (a periferia da folha levanta). 'off' = os marcadores.

    `clearance_mm` = a folga do pocket, por lado: 0 (padrão) = a precisão que a foto dá
    (`precision.estimate`: rampa da borda, anel, escala, pixel); > 0 = esse valor. A silhueta
    cresce a folga antes do fit, e as medidas da peça são conferidas contra medida + 2 × folga."""
    method: str = "ai"
    dict_name: str = DICT_NAME
    base_span_mm: float = 0.0
    base_refs: str = "auto"
    # segmentação — foto (e a borda da IA)
    shadow: str = "remove"
    val_frac: float = SEG_VAL_FRAC
    humble: str = "auto"
    # segmentação — traço
    trace_smooth_mm: float = TRACE_SMOOTH_MM
    # segmentação — IA
    ai_points: tuple = ()
    ai_band_mm: float = AI.AI_BAND_MM
    ai_edge_mm: float = AI.AI_EDGE_MM
    # máscara
    level: str | None = None
    symmetry: str = "none"
    mask_smooth_mm: float = 2.0
    mask_smooth_keep_bumps: bool = True
    # fit
    smooth_mm: float = 2.5
    min_dist_mm: float = ANCHOR_MIN_DIST_MM
    pocket_eps_mm: float = 0.0
    clearance_mm: float = CLEARANCE_MM
    line_tol_mm: float = LINE_TOL_MM
    arc_tol_mm: float = ARC_TOL_MM
    shape: str = "off"
    corner_radius_mm: float = CORNER_RADIUS_MM
    # medidas da peça (F8.2)
    part_length_mm: float = 0.0
    part_width_mm: float = 0.0
    part_height_mm: float = 0.0
    # paralaxe (F8.3): `auto` = corrige quando há câmera e (medida ou altura da seção larga)
    parallax: str = "auto"
    widest_z_mm: float = 0.0
    height_points: tuple = ()

    def __post_init__(self):
        for name, allowed in (("method", METHODS), ("shadow", SHADOWS),
                              ("symmetry", SYMMETRIES), ("humble", HUMBLES),
                              ("shape", SHAPES), ("parallax", PARALLAXES),
                              ("base_refs", BASE_REFS)):
            if getattr(self, name) not in allowed:
                raise ValueError(f"{name} must be one of {', '.join(allowed)} "
                                 f"(got {getattr(self, name)!r})")
        if self.level is not None and self.level not in LEVELS:
            raise ValueError(f"level must be one of {', '.join(LEVELS)} or null "
                             f"(got {self.level!r})")
        try:
            pts = tuple((float(x), float(y), int(lab)) for x, y, lab in self.ai_points)
        except (TypeError, ValueError):
            raise ValueError("ai_points must be a list of [x_mm, y_mm, label]") from None
        if any(lab not in (0, 1) for _x, _y, lab in pts):
            raise ValueError("ai_points labels must be 1 (part) or 0 (not part)")
        object.__setattr__(self, "ai_points", pts)
        try:
            hp = tuple((float(x), float(y), float(z)) for x, y, z in self.height_points)
        except (TypeError, ValueError):
            raise ValueError("height_points must be a list of [x_mm, y_mm, z_mm]") from None
        if any(not z > 0 for _x, _y, z in hp):
            raise ValueError("height_points heights (z_mm) must be > 0: the height of the "
                             "clicked part above the paper")
        object.__setattr__(self, "height_points", hp)
        for name in ("val_frac", "trace_smooth_mm", "ai_band_mm", "ai_edge_mm", "mask_smooth_mm",
                     "smooth_mm",
                     "min_dist_mm", "pocket_eps_mm", "line_tol_mm", "arc_tol_mm",
                     "corner_radius_mm", "part_length_mm", "part_width_mm", "part_height_mm",
                     "widest_z_mm"):
            v = getattr(self, name)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
                raise ValueError(f"{name} must be a number >= 0 (got {v!r})")
        if not (isinstance(self.clearance_mm, (int, float)) and not isinstance(
                self.clearance_mm, bool) and 0 <= self.clearance_mm <= CLEARANCE_MAX_MM):
            raise ValueError(f"clearance_mm must be between 0 (from the photo's precision) and "
                             f"{CLEARANCE_MAX_MM:g} mm (got {self.clearance_mm!r})")
        v = self.base_span_mm
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
            raise ValueError(f"base_span_mm must be a number >= 0 (got {v!r})")
        base_scale(CT.target_layout(dict_name=self.dict_name), v)   # ValueError se absurdo

    @property
    def effective_level(self):
        if self.level is not None:
            return self.level
        return "off" if self.method == "photo" else "auto"

    def to_json(self):
        d = dataclasses.asdict(self)
        d["ai_points"] = [list(p) for p in self.ai_points]
        d["height_points"] = [list(p) for p in self.height_points]
        return d

    @classmethod
    def from_json(cls, data):
        """Aceita um dict parcial (o resto fica no default); rejeita chave desconhecida."""
        data = dict(data or {})
        known = {f.name for f in dataclasses.fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(unknown)}")
        return cls(**data)

    def replace(self, **changes):
        return dataclasses.replace(self, **changes)


def _segment_json(seg):
    return {"a": [float(seg["a"][0]), float(seg["a"][1])],
            "b": [float(seg["b"][0]), float(seg["b"][1])],
            "line": bool(seg.get("line", False)),
            "cubic": [[float(p[0]), float(p[1])] for p in seg["cubic"]]}


@dataclass(frozen=True)
class Edits:
    """Restrições do editor (design.md §Edições e reajuste), no referencial final em mm:
    giro manual (`rot_deg` em torno de `center`), pins (pontos por onde a silhueta
    passa) e segmentos fixos ({a, b, line, cubic}: trecho literal entre dois pins)."""
    rot_deg: float = 0.0
    center: tuple | None = None
    pins: tuple = ()
    segments: tuple = ()

    def __post_init__(self):
        if self.rot_deg and self.center is None:
            raise ValueError("rot_deg needs a rotation center")
        object.__setattr__(self, "pins", tuple((float(x), float(y)) for x, y in self.pins))
        object.__setattr__(self, "segments", tuple(_segment_json(s) for s in self.segments))
        if self.center is not None:
            object.__setattr__(self, "center", (float(self.center[0]), float(self.center[1])))

    @property
    def is_empty(self):
        return not (self.rot_deg or self.pins or self.segments)

    def key(self, part):
        if part == "rot":
            return (round(self.rot_deg, 9), self.center if self.rot_deg else None)
        return json.dumps({"pins": self.pins, "segments": self.segments}, sort_keys=True)

    def to_json(self):
        return {"rot_deg": self.rot_deg,
                "center": list(self.center) if self.center is not None else None,
                "pins": [list(p) for p in self.pins],
                "segments": [dict(s) for s in self.segments]}

    @classmethod
    def from_json(cls, data):
        data = dict(data or {})
        return cls(rot_deg=float(data.get("rot_deg", 0.0)), center=data.get("center"),
                   pins=data.get("pins", ()), segments=data.get("segments", ()))

    def segments_for_constraints(self):
        """Segmentos no formato que constraints.py consome (tuplas)."""
        return [{"a": tuple(s["a"]), "b": tuple(s["b"]), "line": s["line"],
                 "cubic": tuple(tuple(p) for p in s["cubic"])} for s in self.segments]


@dataclass
class Result:
    """Saída de uma execução. `cubics` é EXATAMENTE a curva do SVG (WYSIWYG); as
    métricas são medidas nela contra a silhueta de referência (`sil_ref`)."""
    params: Params
    edits: Edits
    rectified: object            # imagem BGR do miolo (após nível e giro)
    mm_per_px: float
    mask: object                 # máscara final (0/255) no canvas retificado
    silhouette: list             # polígono em mm (Y p/ cima) que alimenta o fit
    silhouette_ref: list         # referência do `contém` (pré mask-smooth)
    silhouette_seen: list        # referência do corte máximo (F8.1): a peça como a foto a
                                 # mostra, antes da simetria (= silhouette_ref sem simetria)
    cubics: list                 # [(p0, c1, c2, p3)] em mm
    fit_report: dict
    humble_report: dict | None
    level_deg: float | None
    metrics: dict
    notices: list = field(default_factory=list)
    display_affine: object = None   # 2×3 px→px: canvas da segmentação → o exibido (nível+giro)
    ai_report: dict | None = None   # método ai: {score, prompt, steps}
    camera: dict | None = None      # F8.3: pose da câmera (rectify.camera_pose), nadir no
                                    # referencial da segmentação
    parallax: dict | None = None    # F8.3: {scale, z_mm, source, height_mm, focal} aplicada
    base_refs: dict | None = None   # F8.7: {sheet, ring} da retificação (None = 'off')
    precision: dict | None = None   # precision.estimate + {source: photo|set}; a folga usada

    def segment_to_display_mm(self, pt):
        """Ponto em mm do referencial da segmentação → o que se vê (após nível e giro)."""
        return _affine_mm(self.display_affine, pt, self.mm_per_px)

    def display_to_segment_mm(self, pt):
        """O inverso: um clique na tela (mm) → o referencial da segmentação (ai_points)."""
        A = self.display_affine
        inv = None if A is None else cv2.invertAffineTransform(np.asarray(A, np.float64))
        return _affine_mm(inv, pt, self.mm_per_px)

    def svg(self, name="outline"):
        return _svg_from_cubics(self.cubics, name)

    def overlay(self):
        """Imagem BGR do overlay de conferência (contorno da máscara sobre a entrada)."""
        flags = (self.humble_report or {}).get("flag_runs_px")
        return render_overlay(self.rectified, self.mask, flag_runs=flags)

    def to_json(self):
        return {"params": self.params.to_json(), "edits": self.edits.to_json(),
                "metrics": dict(self.metrics),
                "cubics": [[[float(x), float(y)] for (x, y) in b] for b in self.cubics],
                "level_deg": self.level_deg,
                "notices": [n.to_json() for n in self.notices]}


def _affine_mm(A, pt, mmpp):
    if A is None:
        return (float(pt[0]), float(pt[1]))
    x, y = pt[0] / mmpp, -pt[1] / mmpp
    A = np.asarray(A, np.float64)
    u = A[0, 0] * x + A[0, 1] * y + A[0, 2]
    v = A[1, 0] * x + A[1, 1] * y + A[1, 2]
    return (float(u * mmpp), float(-v * mmpp))


def _compose(B, A):
    """B∘A para matrizes 2×3 (None = identidade)."""
    if A is None:
        return B
    if B is None:
        return A
    b = np.vstack([np.asarray(B, np.float64), [0, 0, 1]])
    a = np.vstack([np.asarray(A, np.float64), [0, 0, 1]])
    return (b @ a)[:2]


# -----------------------------------------------------------------------------
# Estágios — funções puras de (entradas, fatia de parâmetros) → saída
# -----------------------------------------------------------------------------
def _stage_rectify(image, dict_name, camera, base_span_mm, base_refs):
    return rectify_photo(image, dict_name=dict_name, camera=camera, base_span_mm=base_span_mm,
                         base_refs=base_refs)


def _stage_embed(rect):
    return AI.get_model().embed(rect)


def _stage_segment(rect, mmpp, p, embed=None):
    ppmm = 1.0 / mmpp
    if p.method == "trace":
        return {"mask": segment_trace(rect, ppmm=ppmm, smooth_mm=p.trace_smooth_mm),
                "flat": None}
    flat = normalize_illumination(rect)
    deshadow = p.shadow if p.shadow != "off" else False
    if p.method != "ai":
        return {"mask": segment_tool(flat, deshadow=deshadow, val_frac=p.val_frac),
                "flat": flat}
    try:                               # a clássica cresce a borda do modelo (e dá a caixa)
        classic = segment_tool(flat, deshadow=deshadow, val_frac=p.val_frac)
    except GridDetectionError:
        classic = None
    paper = strong = None
    dist = AI.paper_distance(flat)              # F9.4 (borda) e, sem cliques, F9.2/F9.3
    if not p.ai_points:                         # F9.2 (resgate) e F9.3 (apêndices)
        paper = AI.paper_difference(flat, ppmm, dist=dist)
        strong = AI.strong_difference(flat, ppmm, dist=dist)
    mask, report = AI.segment_ai(embed(), AI.get_model(), mmpp, points=p.ai_points,
                                 classic_mask=classic, band_mm=p.ai_band_mm,
                                 paper_mask=paper, strong_mask=strong,
                                 paper_dist=dist, edge_mm=p.ai_edge_mm)
    return {"mask": mask, "flat": flat, "ai": report}


def parallax_key(p, camera):
    """O que decide o estágio `parallax`; None = não se aplica (sem câmera, desligado, traço a
    caneta — o traço está no papel — ou nada que dê o z)."""
    if camera is None or p.parallax == "off" or p.method == "trace":
        return None
    measured = (round(p.part_length_mm, 9), round(p.part_width_mm, 9))
    if not any(measured) and not p.widest_z_mm and not p.height_points:
        return None
    return (measured, round(p.part_height_mm, 9), round(p.widest_z_mm, 9), p.height_points)


def _measured_z_disagrees(z, s, p):
    """A altura que a medida pede passa da altura da peça (+ tolerância) ou encolhe mais que
    o limite: avisa `parallax_disagrees` e devolve True."""
    too_tall = p.part_height_mm and z > p.part_height_mm + PARALLAX_Z_TOL_MM
    if not (too_tall or s < PARALLAX_MIN_SCALE):
        return False
    why = (f"the part is only {p.part_height_mm:g} mm tall" if too_tall
           else f"that is more than {1 - PARALLAX_MIN_SCALE:.0%}")
    diag.warn("parallax_disagrees",
              f"Parallax not applied: matching the measured part would shrink the "
              f"photo {1 - s:.1%} (an edge {z:.1f} mm above the paper), but {why}. "
              f"Check the measurements (overall length and width of the part) or "
              f"the segmentation.",
              scale=round(s, 4), z_mm=round(z, 1), height_mm=p.part_height_mm)
    return True


def parallax_scale(seen_extent, camera, p):
    """F8.3: o encolhimento s = (H − z)/H da silhueta para o nadir. Com a peça medida, s leva a
    silhueta à medida — o lado que encolhe MENOS, para o pocket nunca cortar a peça — e o z
    sai dele; sem medida, o z é `widest_z_mm` (altura da seção mais larga). Devolve o relatório
    ou None (nada a corrigir, ou a medida discorda — avisado)."""
    H = camera["height_mm"]
    long_, short = seen_extent
    ratios = [m / v for m, v in ((p.part_length_mm, long_), (p.part_width_mm, short))
              if m and v > 0]
    if ratios:
        s = max(ratios)
        if s >= 1.0:
            return None                 # a foto não é maior que a peça: nada a encolher
        z = H * (1.0 - s)
        if _measured_z_disagrees(z, s, p):
            return None
        source = "measured"
    else:
        z = p.widest_z_mm
        if z >= H:
            raise ValueError(f"widest_z_mm ({z:g} mm) must be below the camera "
                             f"({H:.0f} mm above the paper)")
        s = (H - z) / H
        source = "height"
    return {"scale": s, "z_mm": z, "source": source, "height_mm": H,
            "focal": camera.get("focal_from")}


def _stage_heights(flat, mask, mmpp, camera, p, embed=None):
    """F8.4: com pontos de altura, cada face clicada da borda recua pela altura dela
    (`parallax.shrink_edges`); o resto pela altura base — a que leva a silhueta já corrigida à
    medida, `widest_z_mm` ou 0. No método 'ai', a região que o modelo recorta do clique limita
    a face."""
    H = camera["height_mm"]
    nx, ny = camera["nadir_mm"]
    ppmm = 1.0 / mmpp
    nadir = (nx * ppmm, -ny * ppmm)
    points_px = [(x * ppmm, -y * ppmm, z) for x, y, z in p.height_points]
    predict = None
    if p.method == "ai" and embed is not None:
        try:
            emb, model = embed(), AI.get_model()
        except AI.ModelUnavailableError:
            pass
        else:
            def predict(pt):
                logits, score = model.predict(emb, [pt], [1])
                return AI.clean_mask(logits > 0), score
    regions = PX.height_regions(mask, [q[:2] for q in points_px], ppmm, predict)
    factor = 1.0
    if p.part_length_mm or p.part_width_mm:
        factor = PX.fit_heights_to_measure(mask, points_px, nadir, H, ppmm,
                                           (p.part_length_mm, p.part_width_mm), regions)
        if factor < 1.0:
            points_px = [(x, y, z * factor) for x, y, z in points_px]
            diag.warn("height_points_reduced",
                      f"Height points cut to {factor:.0%} of the heights given: with them the "
                      f"part would come out smaller than the measured length/width, and the "
                      f"measurement wins (the photo scale can be ~1% off, about as much as the "
                      f"parallax). Check the heights or the measurement.",
                      factor=round(factor, 3))
        z_max = H * (1.0 - PARALLAX_MIN_SCALE)
        z0 = PX.solve_base_z(mask, points_px, nadir, H, ppmm,
                             (p.part_length_mm, p.part_width_mm), z_max + 0.1, regions)
        source = "measured"
        if z0 > 0 and _measured_z_disagrees(z0, (H - z0) / H, p):
            z0 = 0.0
    elif p.widest_z_mm:
        z0, source = p.widest_z_mm, "height"
        if z0 >= H:
            raise ValueError(f"widest_z_mm ({z0:g} mm) must be below the camera "
                             f"({H:.0f} mm above the paper)")
    else:
        z0, source = 0.0, "points"
    out, lens = PX.shrink_edges(mask, points_px, nadir, H, z0, ppmm, regions)
    s0 = (H - z0) / H
    if z0 > 0:
        M = np.float32([[s0, 0, (1 - s0) * nadir[0]], [0, s0, (1 - s0) * nadir[1]]])
        h, w = mask.shape[:2]
        flat = cv2.warpAffine(flat, M, (w, h), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_REPLICATE)
    pts = [{"at": [round(x, 2), round(y, 2)], "z_mm": z, "z_applied_mm": round(z * factor, 2),
            "edge_mm": round(L, 2)} for (x, y, z), L in zip(p.height_points, lens)]
    for q in pts:
        if q["edge_mm"] == 0:
            diag.warn("height_point_off_edge",
                      f"The height point at ({q['at'][0]:.1f}, {q['at'][1]:.1f}) is more than "
                      f"{PX.HEIGHT_PICK_MM:g} mm from the edge (or off the part the AI cuts "
                      f"from the click): click on the edge of the raised part.",
                      at=q["at"], z_mm=q["z_mm"])
    rep = {"scale": s0, "z_mm": z0, "source": source, "height_mm": H,
           "focal": camera.get("focal_from"), "points": pts}
    focal = " (camera focal length guessed: no EXIF)" if rep["focal"] == "guess" else ""
    used = sum(1 for q in pts if q["edge_mm"] > 0)
    diag.warn("parallax_applied",
              f"Parallax: {used} height point(s) pulled their face of the edge toward the "
              f"point under the camera; the rest of the edge {z0:.1f} mm above the paper, "
              f"camera {H:.0f} mm{focal}.",
              scale=round(s0, 5), z_mm=round(z0, 2), source=source, points=pts)
    return {"mask": out, "flat": flat, "report": rep}


def _stage_parallax(flat, mask, mmpp, camera, p, embed=None):
    """F8.3: a borda da peça a z mm do papel aparece H/(H − z) maior, empurrada para fora do
    nadir; a máscara (e a foto que o humilde consulta) encolhem para o nadir por s = (H − z)/H.
    A foto exibida (`rect`) não muda: o pocket aparece dentro da borda fotografada. Com pontos
    de altura, `_stage_heights` (F8.4)."""
    if p.height_points:
        return _stage_heights(flat, mask, mmpp, camera, p, embed)
    sil = extract_outline(mask, mmpp, mmpp)
    rep = parallax_scale(extent(sil), camera, p) if sil else None
    if rep is None:
        return {"mask": mask, "flat": flat, "report": None}
    s = rep["scale"]
    nx, ny = camera["nadir_mm"]
    cx, cy = nx / mmpp, -ny / mmpp                  # mm (Y p/ cima) → px do canvas
    M = np.float32([[s, 0, (1 - s) * cx], [0, s, (1 - s) * cy]])
    h, w = mask.shape[:2]
    shrunk = cv2.warpAffine(mask, M, (w, h), flags=cv2.INTER_LINEAR)
    mask = np.where(shrunk >= 128, 255, 0).astype(np.uint8)
    flat = cv2.warpAffine(flat, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    focal = " (camera focal length guessed: no EXIF)" if rep["focal"] == "guess" else ""
    diag.warn("parallax_applied",
              f"Parallax: outline shrunk {1 - s:.2%} toward the point under the camera — "
              f"widest section {rep['z_mm']:.1f} mm above the paper, camera "
              f"{rep['height_mm']:.0f} mm{focal}.",
              **{k: (round(v, 5) if isinstance(v, float) else v) for k, v in rep.items()})
    return {"mask": mask, "flat": flat, "report": rep}


def _stage_mask(rect, flat, mask, mmpp, p):
    """level → symmetry → regularize → humble (mesma ordem da v1)."""
    ppmm = 1.0 / mmpp
    level_deg = level_M = None
    if p.effective_level != "off":
        rect, mask, level_deg, level_M = level_rect_and_mask(rect, mask, ppmm=ppmm,
                                                             return_matrix=True)
        if level_deg is not None:
            diag.warn("level_applied", f"Auto-level: part rotated {level_deg:+.2f}°.",
                      angle_deg=round(level_deg, 2))
    seen_mask = mask                   # referência do corte máximo: a foto antes da simetria
    if p.symmetry != "none":
        mask = symmetrize_mask(mask, p.symmetry, ppmm=ppmm)
    raw_mask = mask                    # referência do `contém`: o que a segmentação viu
    if p.mask_smooth_mm > 0:
        mask = regularize_silhouette(mask, p.mask_smooth_mm, ppmm=ppmm,
                                     preserve_convex=p.mask_smooth_keep_bumps)
    humble_report = None
    # F9.3: na IA, `auto` = desligado — as cordas trocavam a borda do modelo onde o cinza
    # não tem contraste (bege no branco) e cortavam a peça; `on` explícito ainda vale
    if p.humble != "off" and not (p.method == "ai" and p.humble == "auto"):
        if p.method == "trace":
            if p.humble == "on":
                diag.warn("humble_ignored",
                          "Humble outline ignored for a pen trace (the pen line is the edge "
                          "evidence; there is no unsupported gap).")
        else:
            # O cinza vem da foto normalizada no referencial ORIGINAL, mesmo quando o
            # auto-nível girou a máscara.
            mask_h, humble_report = humble_rewrite(
                mask, cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY), ppmm=ppmm, mode=p.humble)
            if humble_report["active"]:
                if humble_report["note"]:
                    diag.warn("humble_note", f"Humble outline: {humble_report['note']}.")
                else:
                    diag.warn("humble_active",
                              f"Only {humble_report['firm_frac']:.0%} of the edge has visual "
                              f"support — humble outline on (chords between firm stretches).",
                              firm_frac=round(humble_report["firm_frac"], 4))
                if mask_h is not mask:
                    # A referência passa a ser a silhueta PÓS-humilde: a pré é sabidamente
                    # errada nos vãos incertos — medir contra ela puniria o conserto.
                    mask = mask_h
                    raw_mask = seen_mask = mask
    if p.symmetry == "none":
        seen_mask = raw_mask
    return {"rect": rect, "mask": mask, "raw_mask": raw_mask, "seen_mask": seen_mask,
            "humble_report": humble_report, "level_deg": level_deg, "level_M": level_M}


def _stage_orient(st, mmpp, edits):
    """Giro manual: foto e máscaras giram JUNTAS (a relação foto↔contorno não muda)."""
    if not edits.rot_deg:
        return {**st, "rot_M": None}
    M = adjust_rot_affine(edits.rot_deg, edits.center, mmpp, mmpp)
    rect, mask, raw, seen = st["rect"], st["mask"], st["raw_mask"], st["seen_mask"]
    ah, aw = rect.shape[:2]
    same_ref, same_seen = raw is mask, seen is raw
    rect = cv2.warpAffine(rect, M, (aw, ah), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)
    mask = cv2.warpAffine(mask, M, (aw, ah), flags=cv2.INTER_NEAREST,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    turn = lambda m: cv2.warpAffine(m, M, (aw, ah), flags=cv2.INTER_NEAREST,
                                    borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    raw_r = mask if same_ref else turn(raw)
    seen = raw_r if same_seen else turn(seen)
    return {**st, "rect": rect, "mask": mask, "raw_mask": raw_r, "seen_mask": seen, "rot_M": M}


EDGE_CONTACT_MIN_MM = 0.5    # contato com a borda da área branca abaixo disto é ruído (F5.4)


def edge_contact_mm(mask, mmpp):
    """Comprimento (mm) da máscara na 1ª/última linha e coluna do canvas retificado, por lado
    ({"top"|"bottom"|"left"|"right": mm}; só os lados com contato). Peça encostada na borda
    da área branca = contorno CORTADO ali (o pocket sai menor que a peça)."""
    bands = {"top": mask[0], "bottom": mask[-1], "left": mask[:, 0], "right": mask[:, -1]}
    out = {}
    for side, band in bands.items():
        n = int(np.count_nonzero(band))
        if n:
            out[side] = round(n * mmpp, 3)
    return out


def _warn_edge_contact(mask, mmpp):
    sides = {k: v for k, v in edge_contact_mm(mask, mmpp).items() if v >= EDGE_CONTACT_MIN_MM}
    if sides:
        where = ", ".join(f"{k} (~{v:.0f} mm)" for k, v in sides.items())
        diag.warn("outline_at_image_edge",
                  f"The part touches the edge of the white area of the base: {where}. The "
                  f"outline is cut there, so the pocket may be smaller than the part; center "
                  f"the part on the base and take the photo again.", sides=sides)


def _stage_precision(r, s, p):
    """A precisão da foto (precision.py) na segmentação ANTES da paralaxe — a borda que a foto
    mostra — contra a distância ao papel da foto achatada (no traço, da retificada)."""
    dist = AI.paper_distance(s["flat"] if s.get("flat") is not None else r["rect"])
    out = PREC.estimate(s["mask"], dist, r["mmpp"], r.get("base_refs"), p.base_span_mm)
    out["source"] = "photo"
    return out


def _stage_outline(st, mmpp, edits, clearance_mm=0.0):
    """Máscara → silhueta em mm; a que alimenta o fit cresce a folga (`clearance_mm`); pins e
    segmentos fixos valem para a silhueta E para a referência do `contém` (o usuário DECLAROU
    a borda do pocket ali)."""
    segs = edits.segments_for_constraints()

    def constrained(m, grow=0.0):
        sil = offset_outline(extract_outline(m, mmpp, mmpp), grow)
        if edits.pins:
            sil = apply_pins(sil, edits.pins)
        if segs:
            sil = apply_segments(sil, segs)
        return sil
    _warn_edge_contact(st["mask"], mmpp)
    part = constrained(st["mask"])
    sil = constrained(st["mask"], clearance_mm) if clearance_mm > 0 else part
    sil_ref = part if st["raw_mask"] is st["mask"] else constrained(st["raw_mask"])
    sil_seen = sil_ref if st["seen_mask"] is st["raw_mask"] else constrained(st["seen_mask"])
    return {"sil": sil, "sil_part": part, "sil_ref": sil_ref, "sil_seen": sil_seen}


def _stage_fit(sil, p, edits, clearance_mm=0.0):
    """Cúbicas PRONTAS p/ emissão: ajuste ancorado; segmentos fixos costurados e, POR
    ÚLTIMO, os pins soltos encaixados como nós exatos. A silhueta já cresceu a folga, então o
    raio medido da peça (`corner_radius_mm`) vira o do pocket somando a folga: o canto fica
    concêntrico ao da peça e a folga não encolhe nele."""
    r_pocket = p.corner_radius_mm + clearance_mm if p.corner_radius_mm > 0 else 0.0
    cub, report = fit_closed_beziers_anchored(
        sil, smooth_mm=p.smooth_mm, min_dist_mm=p.min_dist_mm, pocket_eps=p.pocket_eps_mm,
        symmetry=p.symmetry,
        symmetry_turn_deg=edits.rot_deg,     # a máscara foi espelhada ANTES do giro manual
        line_tol_mm=p.line_tol_mm, arc_tol_mm=p.arc_tol_mm, shape=p.shape,
        corner_radius_mm=r_pocket, return_report=True)
    if cub and edits.segments:
        cub = splice_fixed_cubics(cub, edits.segments_for_constraints())
    if cub and edits.pins:                       # pin solto = nó exato (F7.3)
        cub = emit_lone_pins(cub, edits.pins, edits.segments_for_constraints())
    return {"cubics": cub, "report": report}


def compute_metrics(cubics, sil, sil_ref, p, fit_report, humble_report, sil_seen=None,
                    clearance_mm=None):
    """Métricas medidas NA curva emitida: contém (contra `sil_ref`), tamanhos, folga e o
    corte máximo contra `sil_seen` (a peça antes da simetria)."""
    ow, oh = size(sil)
    m = {"beziers": len(cubics), "obj_mm": [ow, oh]}
    if cubics:
        flat = flatten_beziers(cubics)
        m["contain"] = coverage(flat, sil_ref, tol_mm=CONTAIN_TOL_MM)
        pw, ph = size(flat)
        m["pocket_mm"] = [pw, ph]
        m["clearance_mm"] = [pw - ow, ph - oh]
        depth, at = max_cut(flat, sil_seen if sil_seen is not None else sil_ref)
        m["max_cut_mm"] = depth
        m["max_cut_at_mm"] = list(at) if at else None
        if p.part_length_mm or p.part_width_mm:
            long_, short = extent(flat)
            m["vs_measured_mm"] = [long_ - p.part_length_mm if p.part_length_mm else None,
                                   short - p.part_width_mm if p.part_width_mm else None]
            c = p.clearance_mm if clearance_mm is None else clearance_mm
            m["measured_need_mm"] = round(2 * c, 6)   # medida + folga dos 2 lados
    else:
        m["contain"] = 0.0
    if p.shape != "off":
        shp = (fit_report or {}).get("shape")
        m["shape"] = ({"shape": shp["shape"], "r": shp["r"], "infl": shp["infl"]}
                      if shp else None)          # None = o modelo caiu no fallback
    if humble_report:
        m["firm_frac"] = humble_report["firm_frac"]
        m["flags"] = [{"at_mm": [float(fx), float(fy)], "length_mm": float(ext)}
                      for (fx, fy), ext in humble_report["flags"]]
    return m


def cut_warning(metrics, symmetry):
    """F8.1: o aviso `pocket_cuts_part` de umas métricas — (mensagem, dados) — ou None quando
    o pocket não corta a peça mais fundo que MAX_CUT_WARN_MM. A sessão o usa na curva
    editada; com simetria, o corte pode ser a foto que engana (perspectiva), e a mensagem diz."""
    depth = metrics.get("max_cut_mm")
    if depth is None or depth <= MAX_CUT_WARN_MM:
        return None
    x, y = metrics["max_cut_at_mm"]
    msg = (f"The pocket cuts {depth:.2f} mm into the part near ({x:.0f}, {y:.0f}) mm "
           f"(limit {MAX_CUT_WARN_MM} mm). ")
    if symmetry != "none":
        msg += ("Symmetry is on: this is how far the mirrored outline departs from the photo "
                "there. Keep it if the photo is off (perspective) and a measurement agrees; "
                "otherwise move the outline out there.")
    else:
        msg += ("Use Keep convex bumps, a smaller anchor spacing (min-dist), or move the "
                "outline out there.")
    return msg, {"depth_mm": round(depth, 2), "at_mm": [round(x, 1), round(y, 1)],
                 "limit_mm": MAX_CUT_WARN_MM, "symmetry": symmetry}


def measure_warnings(metrics, p):
    """F8.2: avisos `pocket_smaller_than_measured` — [(mensagem, dados)] — por lado em que o
    pocket não deixa a folga: mais de MAX_CUT_WARN_MM abaixo de medida + 2 × folga. É o que as
    outras métricas não veem: elas medem contra a segmentação, e a peça que ela perdeu some
    delas."""
    out = []
    vs = metrics.get("vs_measured_mm") or [None, None]
    need = metrics.get("measured_need_mm", 0.0)
    for axis, d, meas in (("length", vs[0], p.part_length_mm),
                          ("width", vs[1], p.part_width_mm)):
        if d is None or d >= need - MAX_CUT_WARN_MM:
            continue
        side = "longer" if axis == "length" else "wider"
        if d < 0:
            msg = (f"The pocket is {-d:.1f} mm {'shorter' if axis == 'length' else 'narrower'}"
                   f" than the measured part ({meas:g} mm): the part will not fit. The "
                   f"segmentation probably missed a piece of it; check the photo there.")
        else:
            msg = (f"The pocket is only {d:.2f} mm {side} than the measured part ({meas:g} mm):"
                   f" no room for the clearance ({need / 2:g} mm per side). Check the photo "
                   f"there, or the measurement.")
        out.append((msg, {"axis": axis, "measured_mm": meas, "pocket_mm": round(meas + d, 2),
                          "diff_mm": round(d, 2), "need_mm": need}))
    return out


# -----------------------------------------------------------------------------
# Pipeline com cache por estágio
# -----------------------------------------------------------------------------
class Pipeline:
    """Uma imagem de entrada + memo de uma entrada por estágio. Não é thread-safe: a
    sessão serializa as chamadas a um mesmo Pipeline."""

    STAGES = ("rectify", "embed", "segment", "precision", "parallax", "mask", "orient",
              "outline", "fit")

    def __init__(self, image, camera=None):
        self.image = image
        self.camera = camera            # EXIF (imageio.read_camera) para a pose; None = sem
        self._memo = {}
        self.runs = {s: 0 for s in self.STAGES}     # quantas vezes cada estágio rodou

    def _stage(self, name, key, fn):
        ent = self._memo.get(name)
        if ent is not None and ent[0] == key:
            value, notes = ent[1], ent[2]
            for n in notes:                          # reemite os avisos guardados
                diag.warn(n.code, n.message, **n.data)
            return value
        with diag.collect() as notes:
            value = fn()
        self.runs[name] += 1
        self._memo[name] = (key, value, list(notes))
        for n in notes:
            diag.warn(n.code, n.message, **n.data)
        return value

    def run(self, params=None, edits=None):
        p = params or Params()
        e = edits or Edits()
        with diag.collect() as notes:
            k_rect = (p.dict_name, round(p.base_span_mm, 9), p.base_refs)
            r = self._stage("rectify", k_rect, lambda: _stage_rectify(
                self.image, p.dict_name, self.camera, p.base_span_mm, p.base_refs))
            mmpp = r["mmpp"]
            seg_slice = ((p.method, p.trace_smooth_mm) if p.method == "trace"
                         else (p.method, p.shadow, round(p.val_frac, 9)))
            if p.method == "ai":
                seg_slice += (p.ai_points, round(p.ai_band_mm, 9), round(p.ai_edge_mm, 9))
            k_seg = (k_rect, seg_slice)
            embed = lambda: self._stage("embed", k_rect, lambda: _stage_embed(r["rect"]))
            s = self._stage("segment", k_seg,
                            lambda: _stage_segment(r["rect"], mmpp, p, embed))
            k_prec = (k_seg, round(p.base_span_mm, 9))
            prec = dict(self._stage("precision", k_prec, lambda: _stage_precision(r, s, p)))
            if p.clearance_mm > 0:
                prec.update(clearance_mm=p.clearance_mm, source="set")
            clear = prec["clearance_mm"]
            cam = r.get("camera")
            k_par = (k_seg, parallax_key(p, cam))
            if k_par[1] is None:
                px = {"mask": s["mask"], "flat": s["flat"], "report": None}
            else:
                px = self._stage("parallax", k_par,
                                 lambda: _stage_parallax(s["flat"], s["mask"], mmpp, cam, p,
                                                         embed))
            k_mask = (k_par, p.effective_level, p.symmetry, round(p.mask_smooth_mm, 9),
                      p.mask_smooth_keep_bumps, p.humble)
            ms = self._stage("mask", k_mask,
                             lambda: _stage_mask(r["rect"], px["flat"], px["mask"], mmpp, p))
            k_orient = (k_mask, e.key("rot"))
            st = self._stage("orient", k_orient, lambda: _stage_orient(ms, mmpp, e))
            k_outline = (k_orient, e.key("shape"), round(clear, 9))
            ol = self._stage("outline", k_outline,
                             lambda: _stage_outline(st, mmpp, e, clear))
            fit_slice = (round(p.smooth_mm, 9), round(p.min_dist_mm, 9),
                         round(p.pocket_eps_mm, 9), round(p.line_tol_mm, 9),
                         round(p.arc_tol_mm, 9), p.shape, round(p.corner_radius_mm, 9),
                         p.symmetry)
            k_fit = (k_outline, fit_slice)
            ft = self._stage("fit", k_fit, lambda: _stage_fit(ol["sil"], p, e, clear))
            metrics = compute_metrics(ft["cubics"], ol["sil_part"], ol["sil_ref"], p,
                                      ft["report"], st["humble_report"], ol["sil_seen"],
                                      clear)
            if metrics["contain"] < CONTAIN_COVERAGE:
                diag.warn("pocket_undercontained",
                          f"The pocket does not fully contain the part (contains "
                          f"{metrics['contain']:.4f} < {CONTAIN_COVERAGE:.2f}); use a smaller "
                          f"anchor spacing (min-dist).",
                          contain=round(metrics["contain"], 4), limit=CONTAIN_COVERAGE)
            cut = cut_warning(metrics, p.symmetry)
            if cut:
                diag.warn("pocket_cuts_part", cut[0], **cut[1])
            for msg, data in measure_warnings(metrics, p):
                diag.warn("pocket_smaller_than_measured", msg, **data)
            for f in metrics.get("flags", []):
                diag.warn("humble_flag",
                          f"Uncertain stretch of ~{f['length_mm']:.0f} mm near "
                          f"({f['at_mm'][0]:.0f}, {f['at_mm'][1]:.0f}) mm — review it.",
                          **f)
        return Result(params=p, edits=e, rectified=st["rect"], mm_per_px=mmpp,
                      mask=st["mask"], silhouette=ol["sil_part"], silhouette_ref=ol["sil_ref"],
                      silhouette_seen=ol["sil_seen"],
                      cubics=ft["cubics"], fit_report=ft["report"],
                      humble_report=st["humble_report"], level_deg=st["level_deg"],
                      metrics=metrics, notices=list(notes),
                      display_affine=_compose(st["rot_M"], st["level_M"]),
                      ai_report=s.get("ai"), camera=cam, parallax=px["report"],
                      base_refs=r.get("base_refs"), precision=prec)
