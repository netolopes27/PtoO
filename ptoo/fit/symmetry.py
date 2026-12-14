#!/usr/bin/env python3
# =============================================================================
# fit/symmetry.py — simetria das Béziers e utilidades de cúbicas
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.5): raízes de cúbica (robustas à
# raiz dupla), polinômio e divisão de cúbica, e symmetrize_beziers (espelha a
# metade do contorno no eixo, cortando as cúbicas exatamente no cruzamento).
# Mudanças da cópia: avisos estruturados (diag) e mensagens em inglês (D3);
# symmetrize_part escolhe o eixo da peça e o gira junto com o giro manual.
# =============================================================================

import math

from ptoo import diag
from ptoo.geom import bbox, bezier_point

def cubic_roots(A, B, C, D):
    roots = []
    if abs(A) < 1e-9:
        if abs(B) < 1e-9:
            if abs(C) > 1e-9:
                t = -D / C
                if 0 <= t <= 1: roots.append(t)
            return roots
        det = C*C - 4*B*D
        if det >= 0:
            t1 = (-C + math.sqrt(det)) / (2*B)
            t2 = (-C - math.sqrt(det)) / (2*B)
            for t in (t1, t2):
                if 0 <= t <= 1: roots.append(t)
        return roots
        
    p = (3*A*C - B*B) / (3*A*A)
    q = (2*B*B*B - 9*A*B*C + 27*A*A*D) / (27*A*A*A)
    det = (q*q)/4 + (p*p*p)/27
    # Tolerância RELATIVA p/ o caso de raiz dupla: det = 0 matemático arredonda p/
    # ±~1e-19 em float e a comparação exata caía no ramo de raiz única, PERDENDO a
    # raiz dupla (um cruzamento tangente do eixo sumia em symmetrize_beziers).
    eps = 1e-12 * ((q*q)/4 + abs(p*p*p)/27) + 1e-30

    if det > eps:
        u1 = -q/2 + math.sqrt(det)
        u1 = math.copysign(abs(u1)**(1/3), u1)
        u2 = -q/2 - math.sqrt(det)
        u2 = math.copysign(abs(u2)**(1/3), u2)
        t = u1 + u2 - B/(3*A)
        roots.append(t)
    elif det >= -eps:                          # raiz dupla (det ≈ 0)
        u = math.copysign(abs(-q/2)**(1/3), -q/2)
        roots.append(2*u - B/(3*A))
        roots.append(-u - B/(3*A))
    else:
        r = math.sqrt(-(p*p*p)/27)
        phi = math.acos(max(-1.0, min(1.0, -q / (2*r))))
        rho = 2 * math.sqrt(-p/3)
        roots.append(rho * math.cos(phi/3) - B/(3*A))
        roots.append(rho * math.cos((phi + 2*math.pi)/3) - B/(3*A))
        roots.append(rho * math.cos((phi + 4*math.pi)/3) - B/(3*A))
        
    return [t for t in roots if 0 <= t <= 1]


def _get_bezier_poly(bez, axis_idx):
    p0, p1, p2, p3 = [p[axis_idx] for p in bez]
    A = -p0 + 3*p1 - 3*p2 + p3
    B = 3*p0 - 6*p1 + 3*p2
    C = -3*p0 + 3*p1
    D = p0
    return A, B, C, D


def _split_cubic(bez, t):
    p0, p1, p2, p3 = bez
    p01 = (p0[0] + t*(p1[0]-p0[0]), p0[1] + t*(p1[1]-p0[1]))
    p12 = (p1[0] + t*(p2[0]-p1[0]), p1[1] + t*(p2[1]-p1[1]))
    p23 = (p2[0] + t*(p3[0]-p2[0]), p2[1] + t*(p3[1]-p2[1]))
    p012 = (p01[0] + t*(p12[0]-p01[0]), p01[1] + t*(p12[1]-p01[1]))
    p123 = (p12[0] + t*(p23[0]-p12[0]), p12[1] + t*(p23[1]-p12[1]))
    p0123 = (p012[0] + t*(p123[0]-p012[0]), p012[1] + t*(p123[1]-p012[1]))
    return (p0, p01, p012, p0123), (p0123, p123, p23, p3)


def _turn(pts, deg, center):
    """Rotação rígida de pontos (mm, Y p/ cima, + = anti-horário) em torno de `center`."""
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    cx, cy = center
    return [(cx + (x - cx) * ca - (y - cy) * sa, cy + (x - cx) * sa + (y - cy) * ca)
            for (x, y) in pts]


def symmetrize_part(cubics, symmetry, silhouette, turn_deg=0.0):
    """Espelha as cúbicas no(s) eixo(s) DA PEÇA: centro da bbox da silhueta, no quadro em
    que a simetria da máscara foi imposta. `turn_deg` = quanto a peça girou desde então (giro
    manual): o eixo gira junto — desfaz o giro, espelha, refaz (rotação é rígida e as cúbicas
    são invariantes a ela, então é exato). Sem isso o espelho num eixo vertical do quadro
    girado cortava a peça (bug achado na F8.1)."""
    if not cubics or symmetry in (None, "none"):
        return cubics
    pivot = (0.0, 0.0)
    if turn_deg:
        x0, y0, x1, y1 = bbox(silhouette)
        pivot = (0.5 * (x0 + x1), 0.5 * (y0 + y1))
        silhouette = _turn(silhouette, -turn_deg, pivot)
        cubics = [tuple(_turn(b, -turn_deg, pivot)) for b in cubics]
    min_x, min_y, max_x, max_y = bbox(silhouette)
    cx, cy = 0.5 * (min_x + max_x), 0.5 * (min_y + max_y)
    if symmetry in ("vertical", "both"):
        cubics = symmetrize_beziers(cubics, "vertical", cx)
    if symmetry in ("horizontal", "both"):
        cubics = symmetrize_beziers(cubics, "horizontal", cy)
    if turn_deg:
        cubics = [tuple(_turn(b, turn_deg, pivot)) for b in cubics]
    return cubics


def symmetrize_beziers(cubics, axis, c):
    if not cubics: return []
    axis_idx = 0 if axis == 'vertical' else 1
    split_cubics = []
    for bez in cubics:
        A, B, C, D = _get_bezier_poly(bez, axis_idx)
        D -= c
        roots = cubic_roots(A, B, C, D)
        valid_roots = sorted(list(set([t for t in roots if 1e-5 < t < 1 - 1e-5])))
        
        if not valid_roots:
            split_cubics.append(bez)
            continue
            
        rem = bez
        t_offset = 0.0
        for t in valid_roots:
            t_rel = (t - t_offset) / (1.0 - t_offset)
            left, right = _split_cubic(rem, t_rel)
            cross_pt = list(left[3])
            cross_pt[axis_idx] = c
            p2 = list(left[2])
            p2[1 - axis_idx] = cross_pt[1 - axis_idx]
            left = (left[0], left[1], tuple(p2), tuple(cross_pt))
            p1 = list(right[1])
            p1[1 - axis_idx] = cross_pt[1 - axis_idx]
            right = (tuple(cross_pt), tuple(p1), right[2], right[3])
            split_cubics.append(left)
            rem = right
            t_offset = t
        split_cubics.append(rem)
        
    is_right = []
    for bez in split_cubics:
        bx, by = bezier_point(bez, 0.5)
        v = bx if axis == 'vertical' else by
        is_right.append(v >= c - 1e-7)
        
    n = len(split_cubics)
    if all(is_right) or not any(is_right): return cubics

    # nº de ARCOS do lado mantido = nº de transições esquerda→direita na ordem circular.
    runs = sum(1 for i in range(n) if is_right[i] and not is_right[(i - 1) % n])
    if runs > 1:
        # O contorno cruza o eixo MAIS de 2 vezes (forma côncava através do eixo): o lado
        # mantido tem 2+ arcos e cada arco+espelho fecharia um LAÇO separado (furo/multi-
        # contorno) — não existe simetrizado de caminho ÚNICO. Devolve o contorno ORIGINAL
        # intacto (antes: só o 1º arco sobrevivia e o resto era descartado em silêncio).
        diag.warn("bezier_symmetry_skipped",
                  "Curve symmetry skipped: the outline crosses the symmetry axis more than "
                  "twice — kept the outline unmirrored (mask symmetry still applies).")
        return cubics

    start_idx = 0
    for i in range(n):
        if is_right[i] and not is_right[(i - 1) % n]:
            start_idx = i
            break

    rotated = split_cubics[start_idx:] + split_cubics[:start_idx]
    rotated_is_right = is_right[start_idx:] + is_right[:start_idx]

    right_cubics = []
    for i in range(n):
        if rotated_is_right[i]: right_cubics.append(rotated[i])
        else: break
            
    left_cubics = []
    for bez in reversed(right_cubics):
        mirrored = []
        for p in reversed(bez):
            mx = 2*c - p[0] if axis == 'vertical' else p[0]
            my = 2*c - p[1] if axis == 'horizontal' else p[1]
            mirrored.append((mx, my))
        left_cubics.append(tuple(mirrored))
        
    return right_cubics + left_cubics
