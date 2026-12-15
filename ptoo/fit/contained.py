#!/usr/bin/env python3
# =============================================================================
# fit/contained.py — campo de piso e ajuste CONTIDO por trecho
# -----------------------------------------------------------------------------
# O campo de distância da silhueta (piso) e a medida de PENETRAÇÃO de uma cúbica
# nele — a base do pocket que contém a peça — e o ajuste de UMA cúbica por trecho
# entre âncoras.
# =============================================================================

import math

import cv2

from ptoo.contour import _polys_to_mask
from ptoo.geom import _cap_handles, _chord_params, _cubic_is_simple, _fit_one_cubic, bbox, bezier_point

PEN_SAMPLE_MM = 0.25        # passo (mm) ao amostrar a cúbica p/ medir penetração no piso


def _floor_field(silhouette, c_fit, ppm):
    """Mapa de profundidade-para-dentro do piso (silhueta dilatada por `c_fit`):
    para um ponto, quão FUNDO ele está dentro da peça+folga, em mm. Devolve
    (dt, ppm, ox, oy)."""
    min_x, min_y, max_x, max_y = bbox(silhouette)
    pad = c_fit + 3.0
    ox, oy = min_x - pad, min_y - pad
    w = int(math.ceil((max_x - min_x + 2 * pad) * ppm))
    h = int(math.ceil((max_y - min_y + 2 * pad) * ppm))
    poly = [((x - ox) * ppm, (y - oy) * ppm) for (x, y) in silhouette]
    mask = _polys_to_mask([poly], w, h)
    if c_fit > 0:
        cr = max(1, int(round(c_fit * ppm)))
        mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * cr + 1, 2 * cr + 1)))
    dt = cv2.distanceTransform(mask, cv2.DIST_L2, 3)   # profundidade p/ dentro (px)
    return dt, ppm, ox, oy


def _max_penetration(bez, field, nsamp):
    """Maior penetração (mm) da cúbica no piso + parâmetro t do pior ponto."""
    dt, ppm, ox, oy = field
    H, W = dt.shape
    worst, ti = 0.0, 0.5
    for i in range(nsamp + 1):
        t = i / nsamp
        x, y = bezier_point(bez, t)
        px = int(round((x - ox) * ppm))
        py = int(round((y - oy) * ppm))
        if 0 <= px < W and 0 <= py < H:
            d = float(dt[py, px]) / ppm
            if d > worst:
                worst, ti = d, t
    return worst, ti


def _beziers_max_penetration(cubics, field):
    """Maior penetração (mm) de QUALQUER cúbica no piso de contenção."""
    worst = 0.0
    for bez in cubics:
        rough = (math.hypot(bez[1][0] - bez[0][0], bez[1][1] - bez[0][1]) +
                 math.hypot(bez[2][0] - bez[1][0], bez[2][1] - bez[1][1]) +
                 math.hypot(bez[3][0] - bez[2][0], bez[3][1] - bez[2][1]))
        pen, _ = _max_penetration(bez, field, max(12, int(rough / PEN_SAMPLE_MM)))
        if pen > worst:
            worst = pen
    return worst


def _one_cubic_contained(seg, field, eps):
    """UMA cúbica suave para o trecho que NÃO corta a peça. Parte do ajuste por mínimos
    quadrados (honra as tangentes das pontas → nó G1) e, se penetrar o piso além de
    `eps`, ESTUFA p/ fora alongando os handles em torno das âncoras — mantém a DIREÇÃO
    das tangentes (segue G1) e empurra a curva p/ fora até conter a peça. Garante o
    requisito do pocket: a peça cabe (a forma só fica do tamanho real ou maior, nunca
    cortando p/ dentro). Devolve a de menor penetração se nem a estufada máxima contiver.

    GUARDA DE SIMPLICIDADE (v0.4): o ajuste base tem o handle LIMITADO a `ANCHOR_HANDLE_CAP`·
    corda (handle longo demais já nasce laçado) e, no estufamento, candidatos que se
    AUTO-CRUZAM (`_cubic_is_simple` falso) são rejeitados — prefere-se o simples que contém;
    se nenhum simples contém, o simples de menor penetração (um laço nunca é resposta: a curva
    só pode estar do tamanho real ou maior, então o trecho simples ainda contém ~a peça)."""
    pts, t1, t2 = seg
    p0, c1, c2, p3 = _cap_handles(_fit_one_cubic(pts, _chord_params(pts), t1, t2))
    best_bez, best_pen = None, float("inf")            # melhor SIMPLES (não-laçado)
    fallback_bez, fallback_pen = None, float("inf")    # melhor de todos (se nenhum simples)
    for scale in (1.0, 1.25, 1.6, 2.0, 2.6, 3.4, 4.5, 6.0):
        bez = (p0,
               (p0[0] + (c1[0] - p0[0]) * scale, p0[1] + (c1[1] - p0[1]) * scale),
               (p3[0] + (c2[0] - p3[0]) * scale, p3[1] + (c2[1] - p3[1]) * scale),
               p3)
        pen = _beziers_max_penetration([bez], field)
        if pen < fallback_pen:
            fallback_pen, fallback_bez = pen, bez
        if not _cubic_is_simple(bez):                  # rejeita laço/cusp
            continue
        if pen <= eps:
            return bez
        if pen < best_pen:
            best_pen, best_bez = pen, bez
    return best_bez if best_bez is not None else fallback_bez
