#!/usr/bin/env python3
# =============================================================================
# contour.py — contorno em mm: extração e métricas
# -----------------------------------------------------------------------------
# extract_outline (máscara → polígono em mm, Y para cima) e as MÉTRICAS do
# pocket — coverage (o `contains`), max_cut (o corte máximo) e boundary_roughness.
# =============================================================================

import math
import os

import cv2
import numpy as np

from ptoo.geom import (_xy, bbox, ensure_ccw, lowpass_closed,
                       resample_uniform)
from ptoo.imageio import write_image
from ptoo.rectify import GridDetectionError

MIN_RADIUS_MM = 1.5
SMOOTH_MM = 8.0             # janela do low-pass que remove o serrilhado (≪ features reais)
CONTAIN_COVERAGE = 0.99    # encaixe mínimo p/ dar a peça por "contida"; abaixo disso, no modo
                            # pocket, o CLI avisa p/ diminuir --min-dist (adensa as âncoras)
CONTAIN_TOL_MM = 0.3        # tolerância de PROFUNDIDADE do `contém` (v0.7): medindo contra a
                            # silhueta de REFERÊNCIA crua (pré --mask-smooth-mm), a serrilha de
                            # ruído da segmentação fura o pocket em lascas rasas por todo o
                            # perímetro; penetração ≤ este valor não conta (é ruído de medição,
                            # coberto pelo --clearance a jusante) — um corte profundo (feature
                            # real perdida, ex.: gancho da trena) continua derrubando o gate.
RASTER_PPM = 16.0           # px/mm das operações raster (filete/IoU)
MAX_CUT_WARN_MM = 0.3       # F8.1: o pocket cortando a peça mais fundo que isto vira aviso
                            # (`pocket_cuts_part`) — a mesma profundidade que o `contém` perdoa.
                            # Medido: resultados bons dão 0,06–0,14 mm (ruído da segmentação);
                            # o degrau do thermpro comido pelo photo_tight dava 0,55 mm.
MAX_CUT_OPEN_MM = 0.25      # espinho da segmentação mais estreito que 2× isto não é peça


def _polys_to_mask(polys_px, w, h):
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(np.array(pp, np.float32)).astype(np.int32) for pp in polys_px], 255)
    return mask


def extract_outline(mask, mm_per_px_x, mm_per_px_y=None, debug_dir=None):
    """Estágio 3: maior contorno externo → pontos em mm (escala X/Y separada, Y
    invertido p/ impressão). `mm_per_px_y` default = `mm_per_px_x` (grade quadrada)."""
    if mm_per_px_y is None:
        mm_per_px_y = mm_per_px_x
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        raise GridDetectionError("no outer contour found")
    c = max(cnts, key=cv2.contourArea)
    pts = [(float(p[0][0]) * mm_per_px_x, -float(p[0][1]) * mm_per_px_y) for p in c]
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        dbg = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
        cv2.drawContours(dbg, [c], -1, (0, 0, 255), 2)
        write_image(os.path.join(debug_dir, "03_contour.png"), dbg)
    return ensure_ccw(pts)


OFFSET_PPM = 32.0            # px/mm do raster da folga (0,03 mm: abaixo do pixel da máscara)


def offset_outline(pts, d_mm, ppm=OFFSET_PPM):
    """A silhueta crescida `d_mm` para fora (a folga do pocket): o polígono é rasterizado a
    `ppm` px/mm e a borda nova é a curva de nível `d_mm` da distância a ele — sem laços nos
    cantos côncavos, cantos convexos arredondados com raio `d_mm`. 0 = o próprio polígono."""
    if d_mm <= 0:
        return pts
    x0, y0, x1, y1 = bbox(pts)
    m = d_mm + 1.0
    ox, oy = x0 - m, y0 - m
    w = int(math.ceil((x1 - x0 + 2 * m) * ppm)) + 1
    h = int(math.ceil((y1 - y0 + 2 * m) * ppm)) + 1
    poly = [((x - ox) * ppm, (y - oy) * ppm) for (x, y) in _xy(pts)]
    inside = _polys_to_mask([poly], w, h)
    dist = cv2.distanceTransform(cv2.bitwise_not(inside), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    grown = ((dist <= d_mm * ppm) * 255).astype(np.uint8)
    cnts, _ = cv2.findContours(grown, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    c = max(cnts, key=cv2.contourArea).reshape(-1, 2).astype(np.float64)
    # centro do pixel → mm (o raster de _polys_to_mask amostra no canto: +0,5 px)
    return ensure_ccw([(float(u + 0.5) / ppm + ox, float(v + 0.5) / ppm + oy) for u, v in c])


def boundary_roughness(pts, win_mm=2.0, step=0.2):
    """Aspereza do contorno: desvio máximo (mm) entre o contorno e seu low-pass de
    janela `win_mm`. Alto = serrilhado; ~0 = linha limpa."""
    rp = resample_uniform(pts, step, closed=True)
    sm = lowpass_closed(rp, win_mm, step)
    n = min(len(rp), len(sm))
    if n == 0:
        return 0.0
    return max(math.hypot(rp[i][0] - sm[i][0], rp[i][1] - sm[i][1]) for i in range(n))


def coverage(outer, inner, ppm=8.0, tol_mm=0.0):
    """Fração da área de `inner` contida em `outer` (mesmo referencial mm). 1.0 =
    `inner` totalmente dentro de `outer` (a peça cabe no pocket). `tol_mm` > 0 (v0.7)
    ERODE `inner` por essa profundidade antes de medir: penetrações rasas (≤ tol — a
    serrilha de ruído da referência crua) não contam, sem perdoar cortes profundos
    (uma feature perdida continua descoberta mesmo erodida)."""
    bo, bi = bbox(outer), bbox(inner)
    min_x, min_y = min(bo[0], bi[0]), min(bo[1], bi[1])
    max_x, max_y = max(bo[2], bi[2]), max(bo[3], bi[3])
    w = int(math.ceil((max_x - min_x) * ppm)) + 2
    h = int(math.ceil((max_y - min_y) * ppm)) + 2
    mo = _polys_to_mask([[((x - min_x) * ppm, (y - min_y) * ppm) for (x, y) in _xy(outer)]], w, h)
    mi = _polys_to_mask([[((x - min_x) * ppm, (y - min_y) * ppm) for (x, y) in _xy(inner)]], w, h)
    r = int(round(tol_mm * ppm))
    if r > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        mi = cv2.erode(mi, k)
    inside = np.count_nonzero(cv2.bitwise_and(mo, mi))
    total = np.count_nonzero(mi)
    return (inside / total) if total else 0.0


def extent(points):
    """(lado maior, lado menor) do retângulo mínimo que contém os pontos (mm) — o que um
    paquímetro mede numa peça qualquer que seja o giro dela na foto (F8.2)."""
    if len(points) < 3:
        return 0.0, 0.0
    (_c, (w, h), _a) = cv2.minAreaRect(np.asarray(points, np.float32))
    return float(max(w, h)), float(min(w, h))


def max_cut(outer, inner, ppm=RASTER_PPM, open_mm=MAX_CUT_OPEN_MM):
    """F8.1: o quanto o pocket `outer` CORTA a peça `inner` — a distância (mm) do ponto de
    `inner` mais longe de `outer` entre os que ficam fora dele — e onde (x, y em mm). O
    `coverage` é fração de área e quase não vê um corte raso e comprido (um degrau de
    0,4 × 10 mm comido mal o move); a profundidade é o que diz se a peça entra. `inner` é
    ABERTO por `open_mm` antes: espinho da segmentação mais estreito que 2·`open_mm` é
    ruído, não peça. Devolve (0.0, None) sem corte."""
    bo, bi = bbox(outer), bbox(inner)
    min_x, min_y = min(bo[0], bi[0]) - 1.0, min(bo[1], bi[1]) - 1.0
    max_x, max_y = max(bo[2], bi[2]) + 1.0, max(bo[3], bi[3]) + 1.0
    w = int(math.ceil((max_x - min_x) * ppm)) + 2
    h = int(math.ceil((max_y - min_y) * ppm)) + 2
    to_px = lambda poly: [((x - min_x) * ppm, (y - min_y) * ppm) for (x, y) in _xy(poly)]
    mo = _polys_to_mask([to_px(outer)], w, h)
    mi = _polys_to_mask([to_px(inner)], w, h)
    r = int(round(open_mm * ppm))
    if r > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        mi = cv2.morphologyEx(mi, cv2.MORPH_OPEN, k)
    depth = cv2.distanceTransform(cv2.bitwise_not(mo), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    depth[mi == 0] = 0
    i = int(np.argmax(depth))
    if depth.flat[i] <= 0:
        return 0.0, None
    row, col = divmod(i, w)
    return (float(depth.flat[i]) / ppm,
            (float((col + 0.5) / ppm + min_x), float((row + 0.5) / ppm + min_y)))
