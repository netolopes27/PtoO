#!/usr/bin/env python3
# =============================================================================
# contour.py — contorno em mm: extração, preparo p/ impressão e métricas
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1): extract_outline (máscara → polígono
# em mm, Y para cima), process_for_print (low-pass + raio mínimo + folga),
# enforce_min_radius e as MÉTRICAS do pocket — coverage (o `contains` das
# métricas) e boundary_roughness. Mudanças da cópia: mensagens em inglês (D3).
# =============================================================================

import math
import os

import cv2
import numpy as np

from ptoo.geom import (_xy, bbox, dedup_closing_point, ensure_ccw, lowpass_closed,
                       resample_uniform)
from ptoo.imageio import write_image
from ptoo.rectify import GridDetectionError

MIN_RADIUS_MM = 1.5
SMOOTH_MM = 8.0             # janela do low-pass que remove o serrilhado (≪ features reais)
CLEARANCE_MM = 0.0          # ETAPA 1 SEM GANHO: contorno no tamanho REAL; a folga é aplicada
                            # depois (a jusante no OpenSCAD/gridfinity, ou escalando à mão).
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


# --- filete por morfologia raster: arredonda TODO canto ao raio mínimo --------
def _polys_to_mask(polys_px, w, h):
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(np.array(pp, np.float32)).astype(np.int32) for pp in polys_px], 255)
    return mask


def enforce_min_radius(pts, r_min, closed=True, clearance=0.0, ppm=RASTER_PPM):
    """Arredonda cantos a um raio mínimo `r_min` (mm) via abertura+fechamento
    morfológico com disco; opcional `clearance` (mm) dilata o contorno (folga do
    bolso). Garante curvatura mínima ~r_min em TODO canto convexo (inclui o bico).
    """
    p = ensure_ccw(dedup_closing_point(pts))
    if len(p) < 3 or r_min <= 0:
        return p
    min_x, min_y, max_x, max_y = bbox(p)
    pad_mm = r_min + clearance + 2.0
    ox, oy = min_x - pad_mm, min_y - pad_mm
    w = int(math.ceil((max_x - min_x + 2 * pad_mm) * ppm))
    h = int(math.ceil((max_y - min_y + 2 * pad_mm) * ppm))
    poly_px = [((x - ox) * ppm, (y - oy) * ppm) for (x, y) in p]
    mask = _polys_to_mask([poly_px], w, h)

    rr = max(1, int(round(r_min * ppm)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rr + 1, 2 * rr + 1))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)   # arredonda côncavos
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)    # arredonda convexos
    if clearance > 0:
        cr = max(1, int(round(clearance * ppm)))
        kc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * cr + 1, 2 * cr + 1))
        mask = cv2.dilate(mask, kc)

    # Suaviza só o serrilhado de 1px (sigma fixo pequeno; NÃO erode o raio macro).
    mask = cv2.GaussianBlur(mask, (0, 0), sigmaX=1.0)
    _, mask = cv2.threshold(mask, 127, 255, cv2.THRESH_BINARY)

    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return p
    c = max(cnts, key=cv2.contourArea)
    out = [(float(pt[0][0]) / ppm + ox, float(pt[0][1]) / ppm + oy) for pt in c]
    # Low-pass (janela ~r_min) remove o ripple de rasterização preservando o raio
    # macro garantido pela abertura morfológica.
    out = lowpass_closed(out, win_mm=r_min, step=0.15)
    return ensure_ccw(out)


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


def process_for_print(pts_mm, min_radius=MIN_RADIUS_MM, smooth_mm=SMOOTH_MM, clearance=CLEARANCE_MM):
    """Estágio 4: filete dos cantos (≥ r_min) + FOLGA (encaixe) → low-pass forte
    (remove o serrilhado da foto) → decima. A folga `clearance` (dilatação externa)
    mais que compensa o leve recuo do low-pass, garantindo pocket ⊇ ferramenta."""
    # 1) Morfologia: arredonda todo canto a ≥ r_min e dilata `clearance` (margem de
    #    encaixe). É a etapa que GARANTE o raio mínimo e empurra a borda p/ fora.
    p = enforce_min_radius(pts_mm, min_radius, closed=True, clearance=clearance)
    # 2) Low-pass forte (janela ≫ pixel): elimina o serrilhado de alta frequência da
    #    foto, preservando as features reais da peça (todas ≫ smooth_mm).
    if smooth_mm and smooth_mm > 0:
        p = lowpass_closed(p, win_mm=smooth_mm, step=0.15)
    # 3) Decima pontos redundantes (desvio ≤ ~0,02 mm) p/ um polígono leve.
    if len(p) >= 3:
        c = cv2.approxPolyDP(np.array(p, np.float32).reshape(-1, 1, 2), 0.02, True)
        p = [(float(q[0][0]), float(q[0][1])) for q in c]
    return ensure_ccw(p)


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
