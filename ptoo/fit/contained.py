#!/usr/bin/env python3
# =============================================================================
# fit/contained.py — campos de piso/teto e ajuste CONTIDO por trecho
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.5): o campo de distância da silhueta
# (piso/teto) e a medida de PENETRAÇÃO de uma cúbica nele — a base do pocket
# que contém a peça. Também o ajuste de Schneider contido (modo fiel) e o
# ajuste de UMA cúbica por trecho entre âncoras.
# =============================================================================

import math

import cv2

from ptoo.contour import _polys_to_mask
from ptoo.geom import (_cap_handles, _chord_params, _cubic_is_simple, _fit_cubic_recursive,
                       _fit_one_cubic, bbox, bezier_point, dedup_closing_point,
                       fit_closed_beziers)

ANCHOR_OUT_CAP_MM = 0.25   # estufamento máx. (mm) PARA FORA tolerado por trecho no modo fiel: sem
                            # ele, um arco longo pode passar no piso com tolerância enorme balonando
                            # >1 mm p/ fora — o snap de bbox converte o balão em DESLOCAMENTO do
                            # contorno sobre a peça (3 px do campo a 12 px/mm, acima do quantum do dt)
PEN_SAMPLE_MM = 0.25        # passo (mm) ao amostrar a cúbica p/ medir penetração no piso
_FIT_TOL_GRID = (3.0, 2.4, 2.0, 1.6, 1.3, 1.0, 0.8, 0.6, 0.45, 0.3, 0.2)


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


def _ceil_field(silhouette, ppm):
    """Complemento do `_floor_field`: quão LONGE do lado de FORA da silhueta um ponto
    está, em mm (0 dentro). Teto do modo fiel — limita o estufamento p/ fora. O pad de
    6 mm cobre o maior desvio possível do ajuste (tolerância máx. 3 mm): amostras fora
    do canvas leriam 0 (sem estufamento) em `_max_penetration`, mascarando o balão."""
    min_x, min_y, max_x, max_y = bbox(silhouette)
    pad = 6.0
    ox, oy = min_x - pad, min_y - pad
    w = int(math.ceil((max_x - min_x + 2 * pad) * ppm))
    h = int(math.ceil((max_y - min_y + 2 * pad) * ppm))
    poly = [((x - ox) * ppm, (y - oy) * ppm) for (x, y) in silhouette]
    mask = _polys_to_mask([poly], w, h)
    dt = cv2.distanceTransform(cv2.bitwise_not(mask), cv2.DIST_L2, 3)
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


def fit_closed_beziers_contained(guide, silhouette, c_fit=0.3, eps=0.06, ppm=10.0):
    """MÍNIMO de Béziers tal que a peça cabe: escolhe a MAIOR tolerância de ajuste
    cuja curva não penetra a peça+`c_fit` além de `eps` (mais tolerância = menos
    nós). Usa o ajuste por tolerância (`fit_closed_beziers`), que é bem-comportado
    (não estufa para fora) — só varia a quantidade de curvas."""
    g = dedup_closing_point(guide)
    field = _floor_field(silhouette, c_fit, ppm)
    for tol in sorted(_FIT_TOL_GRID, reverse=True):
        cub = fit_closed_beziers(g, tol=tol)
        if cub and _beziers_max_penetration(cub, field) <= eps:
            return cub
    return fit_closed_beziers(g, tol=min(_FIT_TOL_GRID))


def _fit_segment_contained(seg, that1, that2, field, eps, out, ceil_field=None,
                           out_cap=ANCHOR_OUT_CAP_MM):
    """Ajusta o trecho [âncora→âncora] pela MAIOR tolerância cuja cúbica não penetra
    o piso além de `eps`: 1 curva onde a peça é lisa, mais só onde a forma exige.
    Com `ceil_field` (modo fiel), a cúbica também não pode ESTUFAR p/ fora além de
    `out_cap` — fidelidade vale nos dois sentidos (ver ANCHOR_OUT_CAP_MM)."""
    chosen, tmp = None, []
    for tol in sorted(_FIT_TOL_GRID, reverse=True):
        tmp = []
        _fit_cubic_recursive(seg, that1, that2, tol, tmp)
        if _beziers_max_penetration(tmp, field) <= eps and (
                ceil_field is None or
                _beziers_max_penetration(tmp, ceil_field) <= out_cap):
            chosen = tmp
            break
    out.extend(chosen if chosen is not None else tmp)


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
