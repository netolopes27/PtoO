#!/usr/bin/env python3
# =============================================================================
# parallax.py — pontos de altura: paralaxe por trecho da borda (F8.4)
# -----------------------------------------------------------------------------
# A borda a z mm do papel aparece empurrada para fora do nadir (o ponto sob a
# câmera) por H/(H − z). Numa peça de alturas misturadas (o Pi: placa a ~4 mm, USB
# a ~20) uma escala só não acerta. Cada PONTO DE ALTURA marca uma FACE da borda — o
# ponto da borda mais perto do clique (até HEIGHT_PICK_MM) e os vizinhos enquanto a
# normal não vira mais que HEIGHT_TURN_DEG — e diz a altura dela. A face recua para
# o nadir pela componente normal do deslocamento (z/H)·(p − nadir); o resto da borda
# pela altura base. Do lado virado para o nadir a foto vê a base da parede, no lugar
# certo: lá nada recua.
#
# A face, e não só a parte que o modelo recorta do clique: no Pi a placa aparece
# logo além do lado de cima do USB, e a região do USB levava junto essa borda (a
# placa cortada em 2,7 mm); clicar a placa não ajuda (o modelo devolve o Pi
# inteiro). E não só a face: a alavanca do ZIF do multímetro é um ressalto suave
# numa parede reta, e a face era a parede inteira (91 mm). Com o modelo, a face
# para onde deixa de encostar na região do clique (HEIGHT_TOUCH_MM).
# =============================================================================

import math

import cv2
import numpy as np

from ptoo.contour import extent, extract_outline

HEIGHT_PICK_MM = 3.0          # o clique vale para a borda até esta distância
HEIGHT_TOUCH_MM = 1.0         # a face encosta na região do clique até esta distância
HEIGHT_PROMPT_IN_MM = 1.5     # o modelo é perguntado neste tanto para dentro da borda
HEIGHT_REGION_MAX_FRAC = 0.5  # região maior que isto da peça: o modelo pegou a peça toda
HEIGHT_MIN_SCORE = 0.85       # confiança mínima do modelo na região do clique
HEIGHT_TURN_DEG = 60.0        # a face acaba onde a normal vira mais que isto
NORMAL_HALF_MM = 1.0          # meia janela da tangente ao longo da borda


def _edges_and_normals(mask, ppmm):
    """Contornos externos (px, float) com a normal para FORA de cada ponto."""
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    h, w = mask.shape
    k = max(2, int(round(NORMAL_HALF_MM * ppmm)))
    out = []
    for c in cs:
        c = c[:, 0, :].astype(np.float64)
        if len(c) < 2 * k + 3:
            continue
        t = np.roll(c, -k, 0) - np.roll(c, k, 0)
        t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-9)
        nrm = np.stack([t[:, 1], -t[:, 0]], 1)
        probe = np.round(c + nrm * 2.0).astype(int)
        inside = mask[np.clip(probe[:, 1], 0, h - 1), np.clip(probe[:, 0], 0, w - 1)] > 0
        if inside.mean() > 0.5:
            nrm = -nrm
        out.append((c, nrm))
    return out


def height_regions(mask, points_px, ppmm, predict=None):
    """A região que o modelo recorta de cada clique (`predict(pt)` → (máscara, confiança)),
    perguntada HEIGHT_PROMPT_IN_MM para dentro da borda mais perto; None sem o modelo, sem
    confiança, ou quando ela passa de HEIGHT_REGION_MAX_FRAC da peça (a peça toda)."""
    if predict is None:
        return [None] * len(points_px)
    edges = _edges_and_normals(mask, ppmm)
    part = max(1, np.count_nonzero(mask))
    out = []
    for x, y in points_px:
        q = (x, y)
        if edges:
            e = min(edges, key=lambda en: float(np.min(np.hypot(en[0][:, 0] - x, en[0][:, 1] - y))))
            c, nrm = e
            k = int(np.argmin(np.hypot(c[:, 0] - x, c[:, 1] - y)))
            q = tuple(c[k] - nrm[k] * HEIGHT_PROMPT_IN_MM * ppmm)
        m, score = predict(q)
        m = (np.asarray(m) > 0).astype(np.uint8) * 255
        area = np.count_nonzero(m)
        ok = area and score >= HEIGHT_MIN_SCORE and area <= HEIGHT_REGION_MAX_FRAC * part
        out.append(m if ok else None)
    return out


def _face(c, nrm, k, allowed=None):
    """Índices da face em volta do ponto k: os vizinhos enquanto a normal fica a até
    HEIGHT_TURN_DEG da normal em k (e, com `allowed`, enquanto o ponto é permitido)."""
    n = len(c)
    cos_max = math.cos(math.radians(HEIGHT_TURN_DEG))
    idx = [k]
    for step in (1, -1):
        j = k
        for _ in range(n - 1):
            j = (j + step) % n
            if (j == idx[-1] and step == -1 or float(nrm[j] @ nrm[k]) < cos_max
                    or allowed is not None and not allowed[j]):
                break
            if step == 1:
                idx.append(j)
            else:
                idx.insert(0, j)
            if len(idx) >= n:
                return idx
    return idx


def shrink_edges(mask, points, nadir_px, height_mm, base_z_mm, ppmm, regions=None):
    """Recua cada ponto da borda para o nadir pela altura dele: a do ponto de altura de cuja
    face ele faz parte (`points` = [(x_px, y_px, z_mm)]; o clique mais perto decide quando
    duas faces se cruzam) ou `base_z_mm`. `regions` (uma máscara ou None por ponto) limita a
    face ao que encosta nela. O recuo é a componente normal de (z/H)·(p − nadir), só para
    dentro. Devolve (máscara, comprimento da face de cada ponto em mm). Nunca cresce."""
    edges = _edges_and_normals(mask, ppmm)
    regions = regions or [None] * len(points)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * int(HEIGHT_TOUCH_MM * ppmm) + 1,) * 2)
    lens = [0.0] * len(points)
    pick = HEIGHT_PICK_MM * ppmm
    z_of = [np.full(len(c), float(base_z_mm)) for c, _n in edges]
    owner = [np.full(len(c), np.inf) for c, _n in edges]     # distância do clique dono
    for i, (x, y, z) in enumerate(points):
        best = None
        for e, (c, _n) in enumerate(edges):
            dist = np.hypot(c[:, 0] - x, c[:, 1] - y)
            k = int(np.argmin(dist))
            if dist[k] <= pick and (best is None or dist[k] < best[0]):
                best = (float(dist[k]), e, k)
        if best is None:
            continue
        d0, e, k = best
        c, nrm = edges[e]
        allowed = None
        if regions[i] is not None:
            near = cv2.dilate(regions[i], ker) > 0
            xi = np.clip(np.round(c[:, 0]).astype(int), 0, mask.shape[1] - 1)
            yi = np.clip(np.round(c[:, 1]).astype(int), 0, mask.shape[0] - 1)
            allowed = near[yi, xi]
            if not allowed[k]:
                continue                              # o clique não está na parte recortada
        face = np.asarray(_face(c, nrm, k, allowed))
        lens[i] = len(face) / ppmm
        take = face[owner[e][face] > d0]
        z_of[e][take] = z
        owner[e][take] = d0
    polys, changed = [], False
    n = np.asarray(nadir_px, np.float64)
    for (c, nrm), z in zip(edges, z_of):
        d = np.maximum(0.0, (z / height_mm) * np.einsum("ij,ij->i", c - n, nrm))
        changed |= bool((d > 0).any())
        polys.append(np.round((c - nrm * d[:, None]) * 8).astype(np.int32))
    if not changed:
        return mask, lens
    out = np.zeros_like(mask)
    cv2.fillPoly(out, polys, 255, lineType=cv2.LINE_8, shift=3)
    return cv2.bitwise_and(out, mask), lens


def fit_heights_to_measure(mask, points, nadir_px, height_mm, ppmm, measured, regions=None):
    """O fator (0..1) das alturas dos pontos que deixa a silhueta corrigida no máximo do
    tamanho da medida (`measured` = (comprimento, largura), 0 = não medido): a medida manda.
    No Pi (2026-12-16) as alturas do desenho levavam o comprimento 0,18 mm abaixo do
    paquímetro — a escala da foto erra ~1 % (os furos: 57,77 × 48,85 contra 58 × 49) e anula a
    paralaxe. 1 = as alturas cabem."""
    mmpp = 1.0 / ppmm
    axes = [(i, m) for i, m in enumerate(measured) if m]
    if not axes or not points:
        return 1.0

    def fits(f):
        pts = [(x, y, z * f) for x, y, z in points]
        m, _ = shrink_edges(mask, pts, nadir_px, height_mm, 0.0, ppmm, regions)
        e = extent(extract_outline(m, mmpp, mmpp))
        return all(e[i] >= m_ - 1e-6 for i, m_ in axes)

    if fits(1.0):
        return 1.0
    if not fits(0.0):
        return 0.0
    lo, hi = 0.0, 1.0
    while hi - lo > 0.005:
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if fits(mid) else (lo, mid)
    return lo


def solve_base_z(mask, points, nadir_px, height_mm, ppmm, measured, z_max, regions=None):
    """A altura base que leva a silhueta corrigida (os pontos de altura já aplicados) à
    medida (`measured` = (comprimento, largura), 0 = não medido): o lado que encolhe MENOS,
    para o pocket nunca cortar a peça (0 = um lado já não passa da medida; `z_max` = o lado
    não chega à medida nem com `z_max`)."""
    mmpp = 1.0 / ppmm

    def ext(z0):
        m, _ = shrink_edges(mask, points, nadir_px, height_mm, z0, ppmm, regions)
        return extent(extract_outline(m, mmpp, mmpp))

    seen = ext(0.0)
    zs = []
    for i, m in enumerate(measured):
        if not m:
            continue
        if seen[i] <= m:
            return 0.0
        lo, hi = 0.0, z_max
        if ext(hi)[i] > m:
            zs.append(hi)
            continue
        while hi - lo > 0.02:
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if ext(mid)[i] > m else (lo, mid)
        zs.append(hi)
    return min(zs) if zs else 0.0
