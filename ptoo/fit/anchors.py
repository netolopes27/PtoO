#!/usr/bin/env python3
# =============================================================================
# fit/anchors.py — escolha das ÂNCORAS do contorno
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.5): onde a curva do pocket é
# obrigada a passar — extremos por quadrante (min-dist), fecho convexo (RDP),
# saliências locais e espigões preservados do low-pass — e as tangentes e
# trechos entre âncoras. Puro (numpy), sem raster.
# =============================================================================

import math

import cv2
import numpy as np

from ptoo.geom import _dist_point_seg, _unit

ANCHOR_SIMPLIFY_MM = 2.0   # RDP do fecho convexo: MAIOR = menos âncoras/nós (mais "hull"),
                            # MENOR = mais âncoras = contorno mais justo (porém mais nós)
ANCHOR_MIN_DIST_MM = 10.0  # distância mínima (mm) entre âncoras DO MESMO QUADRANTE — a ÚNICA
                            # alavanca de densidade do pocket: cada quadrante recebe TODAS as
                            # extremidades a ≥ este valor umas das outras (sem teto de nós).
                            # MENOR = mais âncoras = pocket mais justo; MAIOR = menos = folgado
PROTRUSION_DEV_MM = 0.8    # proeminência mín. (mm) de uma SALIÊNCIA local p/ virar âncora forçada:
                            # o seletor radial por quadrante ancora os CANTOS (mais externos ao
                            # centro) e ignora ressaltos no MEIO de uma aresta (pega lateral etc.).
                            # Um pico convexo que se ergue ≥ este valor acima da vizinhança ganha
                            # âncora própria → a cúbica não arredonda por cima dele.
                            # Ver _protrusion_anchors.
SPIKE_MIN_RECEDE_MM = 0.3   # recuo mínimo (mm) da ponta pelo low-pass p/ um pico virar
                            # candidato a restauração (`_preserve_spikes`): abaixo disso o
                            # suavizado praticamente cobre o pico — restaurar só reinjetaria
                            # a serrilha crua (picos de ruído recuam ~0.1-0.2 mm).
SPIKE_MAX_WIDTH_MM = 3.0    # boca máxima (mm) da base de um ESPIGÃO restaurável: separa a
                            # protuberância fina real (gancho da trena, ~1-2 mm) dos CANTOS
                            # e curvaturas macro (boca ≫ 3 mm), cujo recuo é o arredondamento
                            # LEGÍTIMO do smooth-mm p/ impressão.


def douglas_peucker_idx(pts, eps):
    """RDP sobre a CADEIA ABERTA pts[0..n-1] → lista ordenada dos ÍNDICES mantidos
    (cantos dominantes; descarta pontos quase-colineares). Os dois extremos ficam
    sempre e a aresta de fechamento n-1→0 NÃO é simplificada — suficiente p/ o uso
    (destilar o fecho convexo nas extremidades dominantes), não um RDP circular."""
    n = len(pts)
    if n <= 3:
        return list(range(n))
    keep = {0, n - 1}

    def rec(a, b):
        dmax, idx = 0.0, -1
        for i in range(a + 1, b):
            d = _dist_point_seg(pts[i], pts[a], pts[b])
            if d > dmax:
                dmax, idx = d, i
        if dmax > eps and idx != -1:
            keep.add(idx)
            rec(a, idx)
            rec(idx, b)

    rec(0, n - 1)
    return sorted(keep)


def hull_anchor_indices(rp, simplify_mm=ANCHOR_SIMPLIFY_MM):
    """Índices em `rp` das EXTREMIDADES dominantes: vértices do fecho convexo,
    destilados por RDP (`simplify_mm`) p/ remover os quase-colineares das bordas
    retas. São os pontos mais distantes do objeto — ancorar neles garante caber."""
    pts = np.asarray(rp, np.float32).reshape(-1, 1, 2)
    hidx = sorted(int(i) for i in cv2.convexHull(pts, returnPoints=False).flatten())
    if len(hidx) <= 3:
        return hidx
    hull_pts = [rp[i] for i in hidx]
    keep = douglas_peucker_idx(hull_pts, simplify_mm)
    return sorted(hidx[j] for j in keep)


def _anchor_tangents(rp, anchors):
    """Tangente SUAVE em cada âncora = direção de marcha do contorno ali (corda pelos
    vizinhos imediatos no `rp`). Usar a MESMA tangente nos dois trechos que se encontram
    numa âncora torna o nó SUAVE (G1, sem bico) — assim TODO nó do contorno fica liso."""
    n = len(rp)
    return {i: _unit((rp[(i + 1) % n][0] - rp[(i - 1) % n][0],
                      rp[(i + 1) % n][1] - rp[(i - 1) % n][1])) for i in anchors}


def _anchor_segments(rp, anchors, tang):
    """Quebra o contorno reamostrado `rp` nos trechos âncora→âncora. Cada trecho vira
    um (pontos, tangente_inicial, tangente_final) que ajusta para UMA cúbica suave: a
    tangente em cada âncora é COMPARTILHADA com o trecho vizinho → nó G1 (sem bico)."""
    m = len(anchors)
    segs = []
    for k in range(m):
        i0, i1 = anchors[k], anchors[(k + 1) % m]
        seg = rp[i0:i1 + 1] if i1 > i0 else rp[i0:] + rp[:i1 + 1]
        if len(seg) < 2:
            continue
        segs.append((seg, tang[i0], (-tang[i1][0], -tang[i1][1])))
    return segs


def _quadrant_anchors(rp, min_dist_mm=ANCHOR_MIN_DIST_MM):
    """Âncoras BALANCEADAS POR QUADRANTE p/ um pocket que CONTÉM a peça (encaixe num case
    3D). Divide a peça em 4 quadrantes (sinal de x-cx, y-cy em torno do MEIO da bbox) e, em
    cada um, ancora os pontos MAIS EXTERNOS (maior distância ao centro = as extremidades que
    TÊM de caber), das pontas p/ dentro, com a ÚNICA restrição de que âncoras DO MESMO
    QUADRANTE fiquem a ≥ `min_dist_mm` umas das outras — assim a 1ª é a ponta, a 2ª/3ª caem
    ~`min_dist_mm` adiante (espalhadas pelas bordas, sem aglomerar na ponta). NÃO há teto:
    a quantidade de âncoras emerge só do espaçamento — `min_dist_mm` MENOR = mais âncoras
    (pocket mais justo), MAIOR = menos (mais folgado). Devolve índices em `rp` ordenados ao
    longo do contorno."""
    xs = [p[0] for p in rp]
    ys = [p[1] for p in rp]
    cx = 0.5 * (min(xs) + max(xs))               # centro = meio da bbox ("divide ao meio")
    cy = 0.5 * (min(ys) + max(ys))
    quads = [(True, True), (False, True), (False, False), (True, False)]
    md2 = min_dist_mm * min_dist_mm
    kept = []
    for q in quads:
        cand = sorted(((  (rp[i][0] - cx) ** 2 + (rp[i][1] - cy) ** 2, i)
                       for i in range(len(rp)) if (rp[i][0] >= cx, rp[i][1] >= cy) == q),
                      reverse=True)                # mais externos primeiro
        sel = []
        for _d2, i in cand:                        # TODOS os que respeitam o espaçamento
            if all((rp[i][0] - rp[k][0]) ** 2 + (rp[i][1] - rp[k][1]) ** 2 >= md2
                   for k in sel):                  # ≥ min_dist das já escolhidas do quadrante
                sel.append(i)
        kept.extend(sel)
    return sorted(kept)


def _protrusion_anchors(rp, min_dev_mm, span_mm=ANCHOR_MIN_DIST_MM):
    """Âncoras de CONVEXIDADE LOCAL (saliências) que o seletor radial por quadrante
    (`_quadrant_anchors`) não pega: um ressalto no MEIO de uma aresta não é 'externo ao
    centro' como um canto, então nunca entra no orçamento — e a cúbica suave arredonda
    por cima dele. Aqui se mede, em cada ponto, o desvio CONVEXO (p/ fora) em relação à
    corda dos vizinhos a ~`span_mm` de arco; um PICO local cuja PROEMINÊNCIA (altura
    acima do desvio nas bordas da janela) seja ≥ `min_dev_mm` vira âncora. A proeminência
    (não o desvio absoluto) é o que separa um ressalto de uma curvatura suave/uniforme:
    num círculo o desvio é constante → proeminência ~0 → nada é marcado. Devolve índices
    em `rp` (ordem ao longo do contorno), sem dois picos a < `span_mm` (fica o + proeminente)."""
    n = len(rp)
    if n < 8 or min_dev_mm <= 0:
        return []
    cx = sum(p[0] for p in rp) / n
    cy = sum(p[1] for p in rp) / n
    per = sum(math.hypot(rp[(i + 1) % n][0] - rp[i][0], rp[(i + 1) % n][1] - rp[i][1])
              for i in range(n))
    k = max(2, int(round(span_mm / (per / n))))      # meia-janela da corda, em amostras
    dev = [0.0] * n
    for i in range(n):
        ax, ay = rp[(i - k) % n]
        bx, by = rp[i]
        dx, dy = rp[(i + k) % n][0] - ax, rp[(i + k) % n][1] - ay
        L = math.hypot(dx, dy)
        if L < 1e-9:
            continue
        d = abs((bx - ax) * dy - (by - ay) * dx) / L     # dist. perpendicular à corda
        # convexo = a ponta está MAIS LONGE do centro que o meio da corda (bojo p/ fora)
        if math.hypot(bx - cx, by - cy) > math.hypot(ax + 0.5 * dx - cx,
                                                      ay + 0.5 * dy - cy):
            dev[i] = d
    cand = []
    for i in range(n):
        if dev[i] < min_dev_mm:
            continue
        if not all(dev[i] >= dev[(i + j) % n] for j in range(-k, k + 1)):
            continue                                     # tem de ser máximo local
        prom = dev[i] - min(dev[(i - k) % n], dev[(i + k) % n])   # altura sobre a janela
        if prom >= min_dev_mm:
            cand.append((prom, i))
    cand.sort(reverse=True)                              # mais proeminentes primeiro
    chosen = []
    for _prom, i in cand:                                # supressão de não-máximos por arco
        if all(min((i - j) % n, (j - i) % n) >= k for j in chosen):
            chosen.append(i)
    return sorted(chosen)


def _preserve_spikes(raw, smoothed, min_dev_mm=PROTRUSION_DEV_MM, span_mm=ANCHOR_MIN_DIST_MM):
    """Reinjeta na curva SUAVIZADA os espigões convexos REAIS da curva crua (v0.7, caso
    "gancho da trena"): o low-pass do `smooth_mm` RECUA a ponta de uma protuberância fina
    antes da seleção de âncoras — o piso de contenção nasce sem ela e o pocket corta o
    topo do espigão sem que o `contém` mal se mova. Os picos vêm de `_protrusion_anchors`
    sobre a curva CRUA (proeminência ≥ `min_dev_mm`) e um pico só é restaurado se for
    mesmo ESPIGÃO, com dois filtros medidos no trecho contíguo p/ FORA do suavizado
    (≥ 0.1 mm além, pela distância ao centróide):
    • recuo da ponta ≥ SPIKE_MIN_RECEDE_MM — pico de serrilha recua ~0.1-0.2 mm; restaurá-lo
      só reinjetaria o ruído que o smooth-mm removeu;
    • boca da base ≤ SPIKE_MAX_WIDTH_MM — canto/curvatura macro tem boca larga; seu recuo é
      o arredondamento LEGÍTIMO p/ impressão, não perda de feature.
    `raw` e `smoothed` pareiam índice-a-índice (mesmo passo de reamostragem — o mesmo
    pareamento de `boundary_roughness`)."""
    n = min(len(raw), len(smoothed))
    if n < 8 or min_dev_mm <= 0:
        return smoothed
    peaks = _protrusion_anchors(raw[:n], min_dev_mm, span_mm=span_mm)
    if not peaks:
        return smoothed
    raw = raw[:n]
    out = list(smoothed[:n])
    cx = sum(p[0] for p in raw) / n
    cy = sum(p[1] for p in raw) / n

    def outward(i):
        return (math.hypot(raw[i][0] - cx, raw[i][1] - cy)
                - math.hypot(out[i][0] - cx, out[i][1] - cy))

    for pk in peaks:
        if outward(pk) < SPIKE_MIN_RECEDE_MM:
            continue                            # o suavizado praticamente cobre este pico
        lo = pk                                 # varre as duas flancas até voltar p/ dentro
        while True:
            j = (lo - 1) % n
            if j == pk or outward(j) < 0.1:
                break
            lo = j
        hi = pk
        while True:
            j = (hi + 1) % n
            if j == pk or outward(j) < 0.1:
                break
            hi = j
        mouth = math.hypot(raw[lo][0] - raw[hi][0], raw[lo][1] - raw[hi][1])
        if mouth > SPIKE_MAX_WIDTH_MM:
            continue                            # base larga = canto/curvatura, não espigão
        i = lo
        while True:                             # restaura o trecho cru lo..hi
            out[i] = raw[i]
            if i == hi:
                break
            i = (i + 1) % n
    return out


def _poly_step(rp):
    """Passo médio (mm) do polígono fechado reamostrado uniformemente."""
    n = len(rp)
    per = sum(math.hypot(rp[(i + 1) % n][0] - rp[i][0], rp[(i + 1) % n][1] - rp[i][1])
              for i in range(n))
    return per / n if n else 0.0
