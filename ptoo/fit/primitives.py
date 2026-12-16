#!/usr/bin/env python3
# =============================================================================
# fit/primitives.py — RETAS e ARCOS detectados no contorno
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.5): trechos que são reta (desvio da
# corda < tol) viram UMA reta; nos vãos, círculos com resíduo < tol viram arcos
# tangentes (com prior de raio declarado). _fit_primitives monta o pocket com
# eles e preenche o resto com cúbicas contidas.
# =============================================================================

import math

import numpy as np

from ptoo.fit.anchors import (PROTRUSION_DEV_MM, _anchor_tangents, _protrusion_anchors,
                              _quadrant_anchors)
from ptoo.fit.contained import _contained_split
from ptoo.geom import _unit

LINE_TOL_MM = 0.3           # detecção de RETAS no contorno (flag --line-tol): trecho maximal
                            # onde TODOS os pontos desviam < isto da corda vira UMA reta
                            # (cúbica degenerada, deslocada p/ fora pela contenção). 0 = desliga
                            # retas E arcos (caminho legado, só âncoras por quadrante). Ver
                            # _detect_line_runs / v0.10 "primitivas".
ARC_TOL_MM = 0.3            # detecção de ARCOS (flag --arc-tol): nos vãos entre retas, um
                            # círculo por mínimos quadrados com resíduo radial < isto (e
                            # varredura monótona) vira arco tangente (canto = filete). 0 =
                            # desliga só os arcos. Ver _detect_arc_runs.
LINE_MIN_MM = 5.0           # comprimento mínimo (mm) de uma reta detectável — abaixo disso o
                            # trecho fica p/ os arcos/âncoras (evita retalhar curvas em cordas)
ARC_MIN_MM = 2.5            # comprimento mínimo (mm) de arco detectável nos vãos
ARC_R_MIN_MM = 0.8          # faixa de raio plausível de um arco: abaixo é ruído de borda,
ARC_R_MAX_MM = 60.0         # acima é quase-reta (deixa p/ a reta/cúbica livre). Também VETA
                            # retas: trecho que um círculo nesta faixa ajusta melhor que a
                            # corda é arco, não reta (círculo grande não vira polígono).
PRIM_TRIM_MM = 0.8          # recuo (mm) das pontas de cada reta detectada: garante um vão
                            # curvo entre primitivas → a junção reta↔canto vira filete G1
                            # (mantém o invariante "todo nó suave") e tira a ponta da reta
                            # de dentro da curvatura do canto.
CORNER_RADIUS_MM = 0.0      # prior de RAIO de canto (flag --corner-radius, v0.13): > 0 = raio
                            # MEDIDO pelo usuário (via --describe da skill /ptoo). Arco
                            # detectado com raio na janela ±max(1 mm, 20%) é REFIT com raio
                            # FIXO (só o centro) — o canto sai com o raio declarado, não o
                            # estatístico. 0 = desligado. Ver _arc_check/_detect_arc_runs.
_PRIM_COS_G1 = 0.906                             # consenso de tangentes ≈ até ~25°


def _seg_pts(rp, i0, i1):
    """Pontos `i0..i1` (inclusivo) do polígono FECHADO `rp`; `i1` pode passar de n."""
    n = len(rp)
    return [rp[k % n] for k in range(i0, i1 + 1)]


def _chord_dev(a, b, seg):
    """Desvio perpendicular MÁXIMO dos pontos `seg` à reta a→b (mm)."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(ux, uy)
    if L < 1e-9:
        return 0.0
    s = np.asarray(seg, np.float64)
    return float(np.max(np.abs((s[:, 0] - a[0]) * uy - (s[:, 1] - a[1]) * ux)) / L)


def _circle_fit(seg):
    """Círculo por mínimos quadrados (Kasa). Devolve `(cx, cy, r, resíduo_máx)` ou
    None se degenerado (colinear demais / raio imaginário)."""
    s = np.asarray(seg, np.float64)
    x, y = s[:, 0], s[:, 1]
    A = np.column_stack([x, y, np.ones(len(s))])
    b = -(x * x + y * y)
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy = -sol[0] / 2.0, -sol[1] / 2.0
    r2 = cx * cx + cy * cy - sol[2]
    if not np.isfinite(r2) or r2 <= 0:
        return None
    r = math.sqrt(r2)
    res = np.abs(np.hypot(x - cx, y - cy) - r)
    return cx, cy, r, float(res.max())


def _refit_center_fixed_r(seg, r, cx, cy, iters=3):
    """Reajusta SÓ o centro do círculo com raio FIXO `r` (prior do usuário): ponto
    fixo de Gauss–Newton — o centro vira a média de `p - r·û(p−c)`. Devolve
    `(cx, cy, resíduo_máx)`."""
    s = np.asarray(seg, np.float64)
    for _ in range(iters):
        dx, dy = s[:, 0] - cx, s[:, 1] - cy
        d = np.hypot(dx, dy)
        d[d < 1e-9] = 1e-9
        cx = float(np.mean(s[:, 0] - r * dx / d))
        cy = float(np.mean(s[:, 1] - r * dy / d))
    res = np.abs(np.hypot(s[:, 0] - cx, s[:, 1] - cy) - r)
    return cx, cy, float(res.max())


def _arc_check(seg, tol_mm, r_prior_mm=0.0):
    """`seg` é um ARCO de verdade? Exige: resíduo radial < tol, raio plausível
    (`ARC_R_MIN_MM..ARC_R_MAX_MM`) e varredura angular MONÓTONA de 10°–350° (não é
    serpentina que por acaso tangencia o círculo). Devolve `(cx, cy, r, sigma)` com
    `sigma` = sentido (+1 anti-horário em torno do centro), ou None.

    `r_prior_mm` > 0 (v0.13, flag --corner-radius): raio MEDIDO pelo usuário. Arco
    aceito cujo raio livre cai na janela ±max(1 mm, 20%) do prior é REFIT com o raio
    FIXO (só o centro) e aceito com tolerância frouxa (2×) — a medida do usuário vence
    o viés da segmentação. Fora da janela, o arco não é o canto descrito: fica livre."""
    if len(seg) < 5:
        return None
    fit = _circle_fit(seg)
    if fit is None:
        return None
    cx, cy, r, res = fit
    if res >= tol_mm or not (ARC_R_MIN_MM <= r <= ARC_R_MAX_MM):
        return None
    s = np.asarray(seg, np.float64)
    ang = np.unwrap(np.arctan2(s[:, 1] - cy, s[:, 0] - cx))
    sweep = ang[-1] - ang[0]
    if not (math.radians(10) <= abs(sweep) <= math.radians(350)):
        return None
    dif = np.diff(ang)
    if np.count_nonzero(np.sign(dif) == np.sign(sweep)) < 0.9 * len(dif):
        return None
    # GIRO por ponto ~constante (≈ passo/r): um CANTO engolido (bico arredondado pelo
    # low-pass) gira 20–30° num único ponto e passaria no resíduo — o círculo grande
    # tangencia as duas flancas. Sem isto, arcos atravessam bicos/vales e as tangentes
    # nas fronteiras saem erradas (caso estrela).
    d = np.diff(s, axis=0)
    turn = np.abs(np.arctan2(d[:-1, 0] * d[1:, 1] - d[:-1, 1] * d[1:, 0],
                             (d[:-1] * d[1:]).sum(axis=1)))
    step_local = float(np.median(np.hypot(d[:, 0], d[:, 1])))
    if float(turn.max()) > max(3.0 * step_local / r, 0.12):
        return None
    sg = 1.0 if sweep > 0 else -1.0
    if r_prior_mm and abs(r - r_prior_mm) <= max(1.0, 0.2 * r_prior_mm):
        cx2, cy2, res2 = _refit_center_fixed_r(seg, r_prior_mm, cx, cy)
        if res2 < 2.0 * tol_mm:
            return cx2, cy2, r_prior_mm, sg
    return cx, cy, r, sg


def _detect_line_runs(rp, step, tol_mm=LINE_TOL_MM, min_len_mm=LINE_MIN_MM):
    """Trechos RETOS maximais do polígono fechado `rp` (reamostrado a `step` mm):
    cresce cada trecho enquanto TODOS os pontos desviam < `tol_mm` da corda; aceita se
    ≥ `min_len_mm`. VETO POR CÍRCULO: se um círculo de raio plausível ajusta o trecho
    bem melhor que a corda, é arco — rejeita (círculo grande não vira polígono). Runs
    colineares adjacentes são FUNDIDOS (uma aresta física = UMA reta) e cada reta tem
    as pontas RECUADAS `PRIM_TRIM_MM` (junta G1 com o vizinho). Devolve [(i0, i1)]
    ordenado; só o último run pode atravessar a emenda (i1 ≥ n)."""
    n = len(rp)
    if n < 8:
        return []
    # gira o início da varredura p/ a extremidade mais distante do centróide (um canto,
    # nunca o MEIO de uma aresta) — evita partir em dois a aresta que cruza o índice 0.
    cx = sum(p[0] for p in rp) / n
    cy = sum(p[1] for p in rp) / n
    ofs = max(range(n), key=lambda i: (rp[i][0] - cx) ** 2 + (rp[i][1] - cy) ** 2)
    rot = rp[ofs:] + rp[:ofs]
    min_pts = max(3, int(round(min_len_mm / step)))
    runs = []
    i = 0
    while i < n:
        j, best = i + 2, None
        while j <= i + n - 2:
            if _chord_dev(rot[i], rot[j % n], _seg_pts(rot, i, j)) < tol_mm:
                best = j
                j += 1
            else:
                break
        if best is None or best - i < min_pts:
            i += 1
            continue
        seg = _seg_pts(rot, i, best)
        circ = _circle_fit(seg)
        if circ is not None and ARC_R_MIN_MM <= circ[2] <= ARC_R_MAX_MM \
                and circ[3] < 0.5 * tol_mm:
            i += 1                               # arco disfarçado de reta: NÃO consome o
            continue                             # trecho — a reta real pode começar adiante
        runs.append((i, best))
        i = best
    # fusão COLINEAR de adjacentes (inclusive pela emenda): a corda da UNIÃO ainda
    # respeita a tolerância (frouxa 1.3× p/ absorver o leve abaulamento da aresta real).
    merged = True
    while merged and len(runs) > 1:
        merged = False
        out, k = [], 0
        while k < len(runs):
            a = runs[k]
            if k + 1 < len(runs):
                b = runs[k + 1]
                if b[0] - a[1] <= 2 and _chord_dev(rot[a[0] % n], rot[b[1] % n],
                                                   _seg_pts(rot, a[0], b[1])) < 1.3 * tol_mm:
                    out.append((a[0], b[1]))
                    k += 2
                    merged = True
                    continue
            out.append(a)
            k += 1
        runs = out
    if len(runs) > 1:                            # emenda circular: último ↔ primeiro
        a, b = runs[-1], runs[0]
        if (b[0] + n) - a[1] <= 2 and (b[1] + n) - a[0] <= n - 2 and \
                _chord_dev(rot[a[0] % n], rot[b[1] % n],
                           _seg_pts(rot, a[0], b[1] + n)) < 1.3 * tol_mm:
            runs = runs[1:-1] + [(a[0], b[1] + n)]
    # recuo das pontas (PRIM_TRIM_MM) — mantém o mínimo de pontos da reta
    trim = max(0, int(round(PRIM_TRIM_MM / step)))
    trimmed = []
    for (i0, i1) in runs:
        t = min(trim, (i1 - i0 - min_pts) // 2)
        if t > 0:
            i0, i1 = i0 + t, i1 - t
        trimmed.append((i0, i1))
    # de volta ao referencial original, ordenado por i0 (mod n)
    return sorted(((i0 + ofs) % n, (i0 + ofs) % n + (i1 - i0)) for (i0, i1) in trimmed)


def _detect_arc_runs(rp, step, line_runs, tol_mm=ARC_TOL_MM, r_prior_mm=CORNER_RADIUS_MM):
    """ARCOS nos vãos entre retas consecutivas (contorno inteiro se não há retas):
    tenta o vão INTEIRO como um arco (`_arc_check`); senão cresce sub-arcos gulosos.
    Fronteiras coladas (≤ 3 pontos) são SOLDADAS às vizinhas — sem nós gêmeos.
    Devolve [(i0, i1, cx, cy, r, sigma)] no mesmo referencial de `line_runs`.
    `r_prior_mm` > 0 = prior de raio do usuário (--corner-radius; ver _arc_check)."""
    n = len(rp)
    min_pts = max(4, int(round(ARC_MIN_MM / step)))
    weld = 3
    gaps = []
    if not line_runs:
        gaps = [(0, n)] if n >= min_pts else []
    else:
        m = len(line_runs)
        for k in range(m):
            g0 = line_runs[k][1]
            g1 = line_runs[(k + 1) % m][0] + (n if k + 1 == m else 0)
            if g1 - g0 >= 2:
                gaps.append((g0, g1))
    arcs = []
    for (g0, g1) in gaps:
        whole = _arc_check(_seg_pts(rp, g0, g1), tol_mm, r_prior_mm=r_prior_mm)
        if whole is not None:
            arcs.append((g0, g1) + whole)
            continue
        found = []
        i = g0
        while i <= g1 - min_pts:
            j, best = i + min_pts, None
            while j <= g1:
                got = _arc_check(_seg_pts(rp, i, j), tol_mm, r_prior_mm=r_prior_mm)
                if got is not None:
                    best = (j,) + got
                    j += 1
                elif best is not None:
                    break
                else:
                    j += 1
            if best is not None:
                found.append([i, best[0], best[1], best[2], best[3], best[4]])
                i = best[0]
            else:
                i += 1
        # solda: cola as fronteiras dos sub-arcos nos limites do vão e entre si
        for a in found:
            if a[0] - g0 <= weld:
                a[0] = g0
            if g1 - a[1] <= weld:
                a[1] = g1
        for a, b in zip(found, found[1:]):
            if 0 < b[0] - a[1] <= weld:
                a[1] = b[0]
        arcs.extend(tuple(a) for a in found)
    return arcs


def _arc_split_indices(arc, step):
    """Índices INTERNOS que dividem o arco em pedaços de ≤ ~90° de varredura (uma
    cúbica aproxima até 90° com erro desprezível; acima, laçaria/achataria)."""
    i0, i1, _cx, _cy, r, _sg = arc
    sweep_deg = math.degrees((i1 - i0) * step / max(r, 1e-9))
    parts = max(1, int(math.ceil(sweep_deg / 90.0)))
    return [i0 + (i1 - i0) * k // parts for k in range(1, parts)]


def _arc_tangent(rp, k, cx, cy, sg):
    """Tangente do círculo (cx,cy) no ponto `rp[k % n]`, no sentido de marcha `sg`."""
    v = _unit((rp[k % len(rp)][0] - cx, rp[k % len(rp)][1] - cy))
    return (-v[1] * sg, v[0] * sg)


def _open_corner_gaps(rp, lines, arcs, step):
    """Abre um VÃO nos CANTOS entre primitivas coladas: quando o fim de uma encosta
    (≤ 1 ponto) no início da outra com tangentes DISCORDANTES (> ~25° — bico/vale da
    peça, não junção tangente), RECUA a fronteira do lado que é ARCO — cada arco
    mantém as tangentes do próprio círculo e o canto vira um trecho livre curto,
    emitido G1 como no legado (as retas já nascem recuadas por PRIM_TRIM_MM).
    Devolve (lines, arcs) ajustados; primitiva que encolher demais é descartada
    (ex.: flancos curtos de um espigão em V — a região volta ao legado, que o
    contém melhor que retas com tangente envenenada pelo bico)."""
    pull = max(2, int(round(PRIM_TRIM_MM / step)))
    min_arc = max(4, int(round(ARC_MIN_MM / step)))
    min_line = max(3, int(round(LINE_MIN_MM / step)))
    n = len(rp)
    prims = sorted([["line", i0, i1, None] for (i0, i1) in lines] +
                   [["arc", a[0], a[1], a[2:]] for a in arcs], key=lambda p: p[1] % n)
    m = len(prims)
    for k in range(m):
        a, b = prims[k], prims[(k + 1) % m]
        b0 = b[1] + (n if k + 1 == m else 0)
        if b0 - a[2] > 1:
            continue                             # já há vão (canto/trecho livre)
        ta = (_unit((rp[a[2] % n][0] - rp[a[1] % n][0], rp[a[2] % n][1] - rp[a[1] % n][1]))
              if a[0] == "line" else _arc_tangent(rp, a[2], a[3][0], a[3][1], a[3][3]))
        tb = (_unit((rp[b[2] % n][0] - rp[b[1] % n][0], rp[b[2] % n][1] - rp[b[1] % n][1]))
              if b[0] == "line" else _arc_tangent(rp, b[1], b[3][0], b[3][1], b[3][3]))
        if ta[0] * tb[0] + ta[1] * tb[1] >= _PRIM_COS_G1:
            continue                             # tangentes concordam: junção G1 direta
        a[2] -= pull
        b[1] += pull
    lines2 = [(p[1], p[2]) for p in prims
              if p[0] == "line" and p[2] - p[1] >= min_line]
    arcs2 = [(p[1], p[2]) + p[3] for p in prims
             if p[0] == "arc" and p[2] - p[1] >= min_arc]
    return lines2, arcs2


def _fit_primitives(rp, field, eps, lines, arcs, min_dist_mm, step,
                    r_prior_mm=CORNER_RADIUS_MM):
    """Emissão do pocket COM primitivas: âncoras = pontas de reta/arco (+ divisões de
    arco > 90°) + âncoras de quadrante/saliência dos trechos LIVRES. Tangente nas
    pontas = direção da primitiva (reta: corda; arco: tangente do círculo) → junção
    G1. Pontas de RETA são DESLOCADAS p/ fora pelo desvio residual máximo (a corda
    vira reta-suporte externa: contenção garantida — estufar uma cúbica colinear não
    a move de lado). Cada trecho vira UMA `_one_cubic_contained`, como sempre.
    Arco COLADO no prior (--corner-radius; raio == `r_prior_mm`): as pontas são
    PROJETADAS radialmente no círculo declarado — só quando o movimento é p/ FORA
    (p/ dentro penetraria a peça) e sem sobrepor o deslocamento de ponta de reta."""
    n = len(rp)
    lines, arcs = _open_corner_gaps(rp, lines, arcs, step)
    covered = [False] * n
    for (i0, i1) in lines:
        for k in range(i0 + 1, i1):
            covered[k % n] = True
    for a in arcs:
        for k in range(a[0] + 1, a[1]):
            covered[k % n] = True
    bounds = set()
    want, pos_over = {}, {}                      # want: nó → tangentes DESEJADAS pelas primitivas
    line_dir = {}                                # nó que é ponta de RETA → direção da reta
    for (i0, i1) in lines:
        a, b = rp[i0 % n], rp[i1 % n]
        u = _unit((b[0] - a[0], b[1] - a[1]))
        nh = (u[1], -u[0])                       # CCW: p/ FORA = direita da marcha
        s = np.asarray(_seg_pts(rp, i0, i1), np.float64)
        sign = (s[:, 0] - a[0]) * u[1] - (s[:, 1] - a[1]) * u[0]   # >0 = lado de FORA
        d_out = max(0.0, float(sign.max()))      # quanto a peça abaúla além da corda
        for k, p in ((i0 % n, a), (i1 % n, b)):
            bounds.add(k)
            want.setdefault(k, []).append(u)
            line_dir[k] = u
            pos_over[k] = (p[0] + nh[0] * d_out, p[1] + nh[1] * d_out)
    for arc in arcs:
        i0, i1, cx, cy, _r, sg = arc
        snapped = bool(r_prior_mm) and _r == r_prior_mm
        for k in [i0, i1] + _arc_split_indices(arc, step):
            km = k % n
            bounds.add(km)
            want.setdefault(km, []).append(_arc_tangent(rp, km, cx, cy, sg))
            if snapped and km not in pos_over:
                p = rp[km]
                d = math.hypot(p[0] - cx, p[1] - cy)
                if 1e-9 < d < _r:                # projeta SÓ p/ fora (contenção)
                    pos_over[km] = (cx + (p[0] - cx) * _r / d,
                                    cy + (p[1] - cy) * _r / d)
    # Tangente por nó: a da primitiva quando há CONSENSO (junção tangente: reta↔arco
    # do filete, arcos encadeados — após `_open_corner_gaps`, a regra geral). Se ainda
    # houver DISCÓRDIA (> ~25°) num nó, fica a tangente de MARCHA do legado — o
    # compromisso arredondado que o estufamento contém, G1 preservado.
    tang_over = {}
    for km, dirs in want.items():
        if all(dirs[a][0] * dirs[b][0] + dirs[a][1] * dirs[b][1] >= _PRIM_COS_G1
               for a in range(len(dirs)) for b in range(a + 1, len(dirs))):
            # RETA manda no consenso (é rígida — girar a tangente a entortaria em S);
            # o arco vizinho absorve a diferença. Só arcos: média das tangentes.
            tang_over[km] = line_dir.get(km) or \
                _unit((sum(d[0] for d in dirs), sum(d[1] for d in dirs)))
    prot = _protrusion_anchors(rp, PROTRUSION_DEV_MM, span_mm=min_dist_mm)
    radial = _quadrant_anchors(rp, min_dist_mm=min_dist_mm)
    free = {a for a in set(radial) if not covered[a]
            and all(min((a - b) % n, (b - a) % n) > 2 for b in bounds)}
    # Saliência é SAGRADA (espigão fino/pega lateral): entra mesmo colada/coberta —
    # sem a âncora da ponta o filete atalharia por cima dela (mesma razão do legado).
    free |= {a for a in set(prot) if a not in bounds}
    anchors = sorted(bounds | free)
    if len(anchors) < 2:
        anchors = [0, n // 2]
    tang = _anchor_tangents(rp, anchors)
    tang.update(tang_over)
    segs = []
    m = len(anchors)
    for k in range(m):
        i0, i1 = anchors[k], anchors[(k + 1) % m]
        seg = rp[i0:i1 + 1] if i1 > i0 else rp[i0:] + rp[:i1 + 1]
        if len(seg) < 2:
            continue
        seg = list(seg)
        if i0 in pos_over:
            seg[0] = pos_over[i0]
        if i1 in pos_over:
            seg[-1] = pos_over[i1]
        segs.append((seg, tang[i0], (-tang[i1][0], -tang[i1][1])))
    return [b for s in segs for b in _contained_split(s, field, eps)]
