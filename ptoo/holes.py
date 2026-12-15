#!/usr/bin/env python3
# =============================================================================
# holes.py — furos de parafuso do pocket (design.md §Furos)
# -----------------------------------------------------------------------------
# Um furo é (x, y, d): centro em mm e diâmetro do corte. Este módulo valida a lista e
# acha, na foto, o furo que um ponto aponta (`snap_px`: a mancha redonda mais perto, numa
# janela em volta do ponto; o diâmetro do furo continua o do corte, não o da foto).
# =============================================================================

import math

import cv2
import numpy as np

MAX_HOLE_D_MM = 50.0
SNAP_SEARCH_MM = 3.0          # raio da busca em volta do ponto dado
SNAP_D_RANGE = (0.4, 1.3)     # diâmetro da mancha, em frações do diâmetro do corte
SNAP_MIN_CIRCULARITY = 0.7    # 4πA/P² (1 = círculo; o furo do HD dá 0,77–0,91)


def parse(holes):
    """[[x, y, d], …] → tupla de (x, y, d) floats. ValueError com mensagem em inglês."""
    if not isinstance(holes, (list, tuple)):
        raise ValueError("holes must be a list of [x, y, d]")
    out = []
    for h in holes:
        if not isinstance(h, (list, tuple)) or len(h) != 3:
            raise ValueError("every hole must be [x, y, d] (mm)")
        try:
            x, y, d = (float(v) for v in h)
        except (TypeError, ValueError):
            raise ValueError("hole values must be numbers") from None
        if not all(math.isfinite(v) for v in (x, y, d)):
            raise ValueError("hole values must be finite")
        if not 0 < d <= MAX_HOLE_D_MM:
            raise ValueError(f"hole diameter must be > 0 and <= {MAX_HOLE_D_MM:g} mm")
        out.append((x, y, d))
    return tuple(out)


def snap_px(img, xy_px, d_px, search_px):
    """Centro (px, subpixel) do furo que a foto mostra perto de `xy_px`, ou None.

    Numa janela em volta do ponto, Otsu separa claro e escuro; das manchas das duas
    classes (um furo pode ser escuro sobre metal ou claro sobre peça escura) fica a mais
    perto do ponto que seja redonda (circularidade >= SNAP_MIN_CIRCULARITY), não toque a
    janela e tenha diâmetro equivalente entre SNAP_D_RANGE·d_px; o centro é o centróide.
    (Hough, testado antes, achava o ressalto em volta do furo no HD.)"""
    h, w = img.shape[:2]
    half = int(math.ceil(search_px + d_px)) + 2
    cx, cy = int(round(xy_px[0])), int(round(xy_px[1]))
    x0, y0, x1, y1 = max(0, cx - half), max(0, cy - half), min(w, cx + half), min(h, cy + half)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    crop = img[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    gray = cv2.GaussianBlur(np.ascontiguousarray(gray), (3, 3), 0)
    _t, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    lo, hi = SNAP_D_RANGE[0] * d_px, SNAP_D_RANGE[1] * d_px
    best = None
    for m in (bw, 255 - bw):
        n, lab, stats, cent = cv2.connectedComponentsWithStats(m, connectivity=8)
        for k in range(1, n):
            bx, by, bw_, bh, area = (int(v) for v in stats[k])
            if bx == 0 or by == 0 or bx + bw_ >= m.shape[1] or by + bh >= m.shape[0]:
                continue                                   # toca a janela: não é um furo
            if not lo <= 2 * math.sqrt(area / math.pi) <= hi:
                continue
            cnts, _ = cv2.findContours((lab == k).astype(np.uint8), cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_NONE)
            per = cv2.arcLength(cnts[0], True)
            if not per or 4 * math.pi * area / per ** 2 < SNAP_MIN_CIRCULARITY:
                continue
            px, py = float(cent[k][0]) + x0, float(cent[k][1]) + y0
            dist = math.hypot(px - xy_px[0], py - xy_px[1])
            if dist <= search_px and (best is None or dist < best[0]):
                best = (dist, (px, py))
    return best[1] if best else None
