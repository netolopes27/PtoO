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

from ptoo.contour import MAX_CUT_WARN_MM, _polys_to_mask
from ptoo.geom import _cap_handles, _chord_params, _cubic_is_simple, _fit_one_cubic, bbox, bezier_point

PEN_SAMPLE_MM = 0.25        # passo (mm) ao amostrar a cúbica p/ medir penetração no piso
SPLIT_MIN_MM = 0.6          # trecho mais curto que isto não é mais dividido (`_contained_split`)
SPLIT_MAX_DEPTH = 6         # no máximo 2^6 pedaços por trecho
SPLIT_PEN_MM = MAX_CUT_WARN_MM  # só divide a cúbica que penetra o piso mais que o aviso de corte:
                            # com 0,1 o pi_down ia de 93 a 194 nós por ganhos de centésimos
SPLIT_GAIN_MM = 0.1         # a divisão só fica se baixar a penetração ao menos isto
SPLIT_BULGE_MM = 0.6        # ... ou se a cúbica se afasta mais que isto do contorno (pocket
                            # folgado: o Pi tinha 1,09 mm sob o conector; o 2º pior, 0,48)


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


def _max_bulge(bez, pts, nsamp=24):
    """Quanto (mm) a cúbica se afasta do contorno `pts` do trecho (o maior, entre os pontos
    amostrados, da distância ao ponto de contorno mais perto) + parâmetro t do pior ponto."""
    worst, ti = 0.0, 0.5
    for i in range(nsamp + 1):
        t = i / nsamp
        x, y = bezier_point(bez, t)
        d = min((x - p[0]) ** 2 + (y - p[1]) ** 2 for p in pts)
        if d > worst:
            worst, ti = d, t
    return math.sqrt(worst), ti


def _depth_at(field, p):
    """Profundidade (mm) do ponto `p` dentro do piso (0 fora)."""
    dt, ppm, ox, oy = field
    px, py = int(round((p[0] - ox) * ppm)), int(round((p[1] - oy) * ppm))
    H, W = dt.shape
    return float(dt[py, px]) / ppm if 0 <= px < W and 0 <= py < H else 0.0


def _to_floor_edge(p, t, field, max_mm=2.0):
    """Empurra `p` pela normal até a borda do piso, pelo lado em que a profundidade cai (o de
    fora) e no máximo `max_mm` — a curva suavizada recua a ponta de um dente e uma âncora ali
    ficaria dentro da peça."""
    d0 = _depth_at(field, p)
    if d0 <= 0:
        return p
    h = 0.5 / field[1]
    n = (t[1], -t[0])
    if _depth_at(field, (p[0] - n[0] * h * 2, p[1] - n[1] * h * 2)) < \
            _depth_at(field, (p[0] + n[0] * h * 2, p[1] + n[1] * h * 2)):
        n = (-n[0], -n[1])
    q, moved = p, 0.0
    while moved < max_mm:
        d = _depth_at(field, q)
        if d <= 0:
            return q
        step = min(d + h, max_mm - moved)
        q, moved = (q[0] + n[0] * step, q[1] + n[1] * step), moved + step
    return p if _depth_at(field, q) > 0 else q


def _contained_split(seg, field, eps, depth=0):
    """Cúbicas CONTIDAS para o trecho: uma só quando ela contém o piso (`_one_cubic_contained`);
    senão o trecho é DIVIDIDO no ponto do contorno mais perto de onde a cúbica penetra — um
    trecho entalhe-dente-entalhe (medidor de raios) não cabe numa cúbica, e a de menor
    penetração cortava 1 mm do dente. O nó novo vai à borda do piso, com a tangente da marcha
    ali (G1). Também divide a cúbica que ESTUFA mais que SPLIT_BULGE_MM para longe do
    contorno (a tangente de uma âncora vinda de um canto vizinho: o pocket folgado). Para em
    SPLIT_MIN_MM ou SPLIT_MAX_DEPTH: o resto fica para o `max_cut` avisar."""
    bez = _one_cubic_contained(seg, field, eps)
    pts, t1, t2 = seg
    if depth >= SPLIT_MAX_DEPTH or len(pts) < 5:
        return [bez]
    rough = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
                for i in range(len(pts) - 1))
    if rough < 2 * SPLIT_MIN_MM:
        return [bez]
    pen_ok = max(eps, SPLIT_PEN_MM)
    pen, ti = _max_penetration(bez, field, max(12, int(rough / PEN_SAMPLE_MM)))
    bulge, tb = _max_bulge(bez, pts)
    if pen <= pen_ok and bulge <= SPLIT_BULGE_MM:
        return [bez]
    w = bezier_point(bez, ti if pen > pen_ok else tb)
    k = min(range(2, len(pts) - 2), key=lambda i: (pts[i][0] - w[0]) ** 2 + (pts[i][1] - w[1]) ** 2)
    tx, ty = pts[k + 1][0] - pts[k - 1][0], pts[k + 1][1] - pts[k - 1][1]
    L = math.hypot(tx, ty) or 1.0
    tk = (tx / L, ty / L)
    q = _to_floor_edge(pts[k], tk, field)
    a = list(pts[:k]) + [q]
    b = [q] + list(pts[k + 1:])
    parts = (_contained_split((a, t1, (-tk[0], -tk[1])), field, eps, depth + 1)
             + _contained_split((b, tk, t2), field, eps, depth + 1))
    new_pen = _beziers_max_penetration(parts, field)
    if pen > pen_ok:
        if new_pen > pen - SPLIT_GAIN_MM:
            return [bez]                         # dividir não resolveu: nós a mais à toa
    elif new_pen > pen_ok or max(_max_bulge(b, pts)[0] for b in parts) > bulge - SPLIT_GAIN_MM:
        return [bez]                             # estufava, e dividir corta ou não ajuda
    return parts
