#!/usr/bin/env python3
# =============================================================================
# fit/shapes.py — pocket por FORMA DECLARADA (retângulo arredondado)
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.5): com shape='rect' o pocket é
# CONSTRUÍDO exato (4 retas + 4 arcos tangentes de raio declarado, pose por
# minAreaRect), inflado o mínimo p/ conter a peça; se a silhueta não bate com o
# modelo, avisa e devolve None (o chamador cai no caminho genérico).
# Mudanças da cópia: avisos estruturados (diag) e mensagens em inglês (D3).
# =============================================================================

import math

import cv2
import numpy as np

from ptoo import diag
from ptoo.contour import MIN_RADIUS_MM
from ptoo.geom import _xy, flatten_beziers

SHAPE_INFL_MAX_MM = 2.0     # teto (mm) da INFLAÇÃO por eixo p/ conter a peça no --shape:
                            # modelo que precisa crescer mais que isto não descreve a peça
                            # (descrição suspeita) → aviso e fallback p/ o caminho genérico.
SHAPE_GAP_MM = 5.0          # teto (mm) do VÃO modelo→peça no --shape: ponto do modelo mais
                            # longe que isto de qualquer ponto da silhueta = a peça não é o
                            # shape declarado (ex.: círculo "descrito" como retângulo) →
                            # aviso e fallback. Ver _fit_shape_rect.
_BEZIER_ARC_K = 0.5522847498307936   # kappa: handle da cúbica que aproxima um arco de 90°


def _fit_shape_rect(sil, r_mm, pocket_eps=0.0):
    """Modelo paramétrico do `--shape rect` (v0.13): a peça foi DECLARADA um retângulo
    de cantos arredondados (campo --describe da skill /ptoo) → o pocket é CONSTRUÍDO
    exato em vez de ajustado estatisticamente. Pose (centro, W×H, θ) pelo
    `cv2.minAreaRect` da silhueta; contorno = 4 retas + 4 arcos de 90° de raio `r_mm`
    (piso MIN_RADIUS_MM — canto vivo declarado vira filete imprimível), tangentes em
    todo nó (G1), emitidos como cúbicas (kappa). W/H inflam UNIFORMEMENTE o mínimo p/
    conter a silhueta com penetração ≤ `pocket_eps` (SDF analítico do retângulo
    arredondado). Devolve `(8 cúbicas em CCW, relato)` — ou `(None, None)` (com WARNING →
    o chamador cai no caminho genérico) quando a descrição não bate com a peça: inflação >
    SHAPE_INFL_MAX_MM ou vão modelo→peça > SHAPE_GAP_MM. O `relato` (raio usado, inflação
    aplicada) sobe pelo RETORNO até as métricas do CLI: quem ajusta descreve o próprio
    ajuste, sem estado global de módulo."""
    pts = np.asarray([(float(x), float(y)) for (x, y) in _xy(sil)], np.float64)
    if len(pts) < 8:
        return None, None
    (rcx, rcy), (w, h), ang = cv2.minAreaRect(pts.astype(np.float32).reshape(-1, 1, 2))
    th = math.radians(ang)
    c, s = math.cos(th), math.sin(th)
    X = (pts[:, 0] - rcx) * c + (pts[:, 1] - rcy) * s
    Y = -(pts[:, 0] - rcx) * s + (pts[:, 1] - rcy) * c
    r = min(max(float(r_mm), MIN_RADIUS_MM), w / 2.0, h / 2.0)
    aX, aY = np.abs(X), np.abs(Y)

    def max_sdf(hw, hh):                         # SDF do retângulo arredondado (mm; >0 = fora)
        qx, qy = aX - (hw - r), aY - (hh - r)
        outer = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
        inner = np.minimum(np.maximum(qx, qy), 0.0)
        return float(np.max(outer + inner - r))

    hw, hh = w / 2.0, h / 2.0
    d = max(0.0, max_sdf(hw, hh) - pocket_eps)   # inflar ambos os semieixos por d reduz
    if d > SHAPE_INFL_MAX_MM:                    # TODO sdf positivo em ≥ d → 1 passo basta
        diag.warn("shape_fallback",
                  f"Declared rect shape would need {d:.1f} mm of inflation to contain the "
                  f"part (limit {SHAPE_INFL_MAX_MM}) — it does not match; using the generic fit.",
                  reason="inflation", value_mm=round(d, 2), limit_mm=SHAPE_INFL_MAX_MM)
        return None, None
    hw, hh = hw + d, hh + d

    k = _BEZIER_ARC_K * r
    ex, ey = hw - r, hh - r                      # centros dos cantos: (±ex, ±ey)

    def line(p0, p3):                            # reta = cúbica degenerada (handles a 1/3)
        v = ((p3[0] - p0[0]) / 3.0, (p3[1] - p0[1]) / 3.0)
        return (p0, (p0[0] + v[0], p0[1] + v[1]), (p3[0] - v[0], p3[1] - v[1]), p3)

    def arc(ctr, a0_deg):                        # arco de 90° CCW a partir de a0
        a0, a1 = math.radians(a0_deg), math.radians(a0_deg + 90.0)
        p0 = (ctr[0] + r * math.cos(a0), ctr[1] + r * math.sin(a0))
        p3 = (ctr[0] + r * math.cos(a1), ctr[1] + r * math.sin(a1))
        return (p0, (p0[0] - k * math.sin(a0), p0[1] + k * math.cos(a0)),
                (p3[0] + k * math.sin(a1), p3[1] - k * math.cos(a1)), p3)

    segs = [line((-ex, -hh), (ex, -hh)), arc((ex, -ey), -90.0),   # base → canto BR
            line((hw, -ey), (hw, ey)), arc((ex, ey), 0.0),        # direita → TR
            line((ex, hh), (-ex, hh)), arc((-ex, ey), 90.0),      # topo → TL
            line((-hw, ey), (-hw, -ey)), arc((-ex, -ey), 180.0)]  # esquerda → BL

    def to_world(p):
        return (rcx + p[0] * c - p[1] * s, rcy + p[0] * s + p[1] * c)

    cubs = [tuple(to_world(q) for q in b) for b in segs]
    # Vão modelo→peça: ponto do modelo longe de QUALQUER ponto da silhueta = a peça
    # não é o shape declarado (círculo "descrito" como retângulo sobra nos cantos).
    flat = np.asarray(flatten_beziers(cubs, seg=16), np.float64)
    dif = flat[:, None, :] - pts[None, :, :]
    gap = float(np.max(np.min(np.hypot(dif[..., 0], dif[..., 1]), axis=1)))
    if gap > SHAPE_GAP_MM:
        diag.warn("shape_fallback",
                  f"Declared rect shape leaves a {gap:.1f} mm gap to the part (limit "
                  f"{SHAPE_GAP_MM}) — the part does not look like that rectangle; using "
                  f"the generic fit.",
                  reason="gap", value_mm=round(gap, 2), limit_mm=SHAPE_GAP_MM)
        return None, None
    return cubs, {"shape": "rect", "r": r, "infl": d}
