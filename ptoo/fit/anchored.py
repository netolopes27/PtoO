#!/usr/bin/env python3
# =============================================================================
# fit/anchored.py — o ajuste ANCORADO do pocket (ponto de entrada do fit)
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.5): fit_closed_beziers_anchored é o
# coração do fit — suaviza a silhueta, escolhe âncoras, ajusta retas/arcos e
# cúbicas contidas entre elas (pocket que CONTÉM a peça, justeza por min-dist),
# ou constrói a forma declarada; depois garante um contorno simples (sem
# auto-interseção) e, opcionalmente, simétrico.
# =============================================================================

from ptoo.contour import SMOOTH_MM
from ptoo.fit.anchors import (ANCHOR_MIN_DIST_MM, ANCHOR_SIMPLIFY_MM, PROTRUSION_DEV_MM,
                              _anchor_segments, _anchor_tangents, _poly_step,
                              _preserve_spikes, _protrusion_anchors, _quadrant_anchors,
                              hull_anchor_indices)
from ptoo.fit.contained import (_ceil_field, _fit_segment_contained, _floor_field,
                                _one_cubic_contained)
from ptoo.fit.primitives import (ARC_TOL_MM, CORNER_RADIUS_MM, LINE_TOL_MM,
                                 _detect_arc_runs, _detect_line_runs, _fit_primitives)
from ptoo.fit.shapes import _fit_shape_rect
from ptoo.fit.symmetry import symmetrize_beziers
from ptoo.geom import (_cubic_is_simple, _segments_cross, _shrink_handles, bbox,
                       bezier_point, ensure_ccw, flatten_beziers, lowpass_closed,
                       resample_uniform)

ANCHOR_EPS_MM = 0.08       # penetração máx. (mm) tolerada no piso ao ajustar cada trecho (modo fiel)
POCKET_EPS_MM = 0.5        # penetração tolerada (mm) no modo POCKET de encaixe: a curva pode
                            # TOCAR/cortar de leve a peça em vez de estufar p/ fora a span inteira
                            # por ruído sub-mm → pocket bem mais justo, ainda contendo ~0.998


def _fit_anchored(rp, field, eps, min_dist_mm=ANCHOR_MIN_DIST_MM,
                  line_tol_mm=LINE_TOL_MM, arc_tol_mm=ARC_TOL_MM,
                  corner_radius_mm=CORNER_RADIUS_MM):
    """Âncoras BALANCEADAS POR QUADRANTE (ver `_quadrant_anchors`): as extremidades de cada
    setor angular, espaçadas a ≥ `min_dist_mm`, mais as âncoras de SALIÊNCIA local
    (`_protrusion_anchors`); entre âncoras consecutivas UMA cúbica suave CONTIDA
    (`_one_cubic_contained`, estufa p/ fora se preciso → a peça cabe). Todas G1. É o
    contorno de ENCAIXE: não busca fidelidade máxima, e sim um pocket que contém a peça e
    fica mais justo conforme `min_dist_mm` diminui (mais âncoras). SEM teto de nós.

    v0.10: com `line_tol_mm` > 0, RETAS e ARCOS detectados no contorno viram primitivas
    (ver `_fit_primitives`) e as âncoras acima regem só os trechos livres; 0 = legado."""
    n = len(rp)
    if line_tol_mm and line_tol_mm > 0:
        step = _poly_step(rp)
        lines = _detect_line_runs(rp, step, tol_mm=line_tol_mm)
        arcs = (_detect_arc_runs(rp, step, lines, tol_mm=arc_tol_mm,
                                 r_prior_mm=corner_radius_mm)
                if arc_tol_mm and arc_tol_mm > 0 else [])
        if lines or arcs:
            return _fit_primitives(rp, field, eps, lines, arcs, min_dist_mm, step,
                                   r_prior_mm=corner_radius_mm)
    prot = _protrusion_anchors(rp, PROTRUSION_DEV_MM, span_mm=min_dist_mm)
    radial = _quadrant_anchors(rp, min_dist_mm=min_dist_mm)
    anchors = sorted(set(radial) | set(prot))        # densidade ditada só por min_dist
    if len(anchors) < 2:
        anchors = [0, n // 2]
    tang = _anchor_tangents(rp, anchors)
    return [_one_cubic_contained(s, field, eps)
            for s in _anchor_segments(rp, anchors, tang)]


def _self_intersecting_indices(cubics, window=8, nsamp=20):
    """Índices das cúbicas envolvidas em alguma AUTO-SOBREPOSIÇÃO do contorno fechado:
    laço próprio (`_cubic_is_simple` falso) OU cruzamento com uma vizinha a ≤ `window` de
    índice (onde os cruzamentos reais ocorrem — handles de trechos próximos se ultrapassam
    numa aresta de baixa curvatura). Ignora o TOQUE legítimo no nó compartilhado entre
    cúbicas consecutivas. Janela limitada → O(n·window), não O(n²)."""
    n = len(cubics)
    polys = [[bezier_point(b, k / nsamp) for k in range(nsamp + 1)] for b in cubics]
    bad = set()
    for i in range(n):
        if not _cubic_is_simple(cubics[i]):
            bad.add(i)
        Pi = polys[i]
        for dj in range(1, min(window, n)):
            j = (i + dj) % n
            Pj = polys[j]
            crossed = False
            for a in range(len(Pi) - 1):
                for b in range(len(Pj) - 1):
                    if dj == 1 and a == len(Pi) - 2 and b == 0:
                        continue                       # nó compartilhado i→i+1
                    if dj == n - 1 and a == 0 and b == len(Pj) - 2:
                        continue                       # nó compartilhado da emenda
                    if _segments_cross(Pi[a], Pi[a + 1], Pj[b], Pj[b + 1]):
                        crossed = True
                        break
                if crossed:
                    break
            if crossed:
                bad.add(i)
                bad.add(j)
    return bad


def _repair_self_intersections(cubics, window=8, max_iter=12):
    """Passe global anti-auto-sobreposição (v0.4): enquanto houver cúbicas que se cruzam,
    ENCURTA os handles das envolvidas em direção à corda. Handle só encurta → a curva anda
    p/ DENTRO (nunca expõe a peça além do que já estava), então a contenção se mantém. Pega
    os cruzamentos de VIZINHAS que a guarda por-segmento de `_one_cubic_contained` não
    enxerga. Converge em poucas iterações (0.7 por passo); para no teto de iterações."""
    cubs = list(cubics)
    if len(cubs) < 3:
        return cubs
    for _ in range(max_iter):
        bad = _self_intersecting_indices(cubs, window)
        if not bad:
            break
        for i in bad:
            cubs[i] = _shrink_handles(cubs[i], 0.7)
    return cubs


def fit_closed_beziers_anchored(silhouette, smooth_mm=SMOOTH_MM,
                                simplify_mm=ANCHOR_SIMPLIFY_MM, eps=ANCHOR_EPS_MM,
                                step=0.4, ppm=12.0, faithful=False,
                                min_dist_mm=ANCHOR_MIN_DIST_MM,
                                pocket_eps=POCKET_EPS_MM, symmetry='none',
                                line_tol_mm=LINE_TOL_MM, arc_tol_mm=ARC_TOL_MM,
                                shape="off", corner_radius_mm=CORNER_RADIUS_MM,
                                return_report=False):
    """Ajuste com TODOS os nós SUAVES (G1), contendo a peça. Devolve lista de
    (p0,c1,c2,p3) no referencial da silhueta; o snap de bbox (depois) fixa a dimensão real.
    `return_report=True` anexa o RELATO do ajuste — hoje `{"shape": …|None}`, o modelo
    declarado que de fato rodou (ver _fit_shape_rect), `None` quando não houve modelo ou
    ele caiu no fallback. O relato sobe pelo retorno até as métricas do CLI.

    v0.13 (priors do --describe): `corner_radius_mm` > 0 cola os arcos detectados no
    raio MEDIDO pelo usuário (ver _arc_check); `shape='rect'` constrói o pocket como
    retângulo arredondado EXATO (ver _fit_shape_rect) — só no modo pocket (ignorado
    com `faithful`); se o modelo não bate com a peça, cai no caminho genérico.

    Dois regimes:
    • POCKET de encaixe (default, `faithful=False`): âncoras por QUADRANTE (ver
      `_fit_anchored`/`_quadrant_anchors`) — as extremidades de cada setor angular,
      espaçadas a ≥ `min_dist_mm`, cúbicas contidas que ESTUFAM p/ fora se preciso.
      Contorno de ENCAIXE (a peça cabe), mais justo conforme `min_dist_mm` diminui. SEM
      teto de nós: a densidade emerge só do espaçamento.
    • FIEL (`faithful=True`): ancora nas extremidades do fecho convexo (RDP `simplify_mm`)
      e subdivide cada trecho por contenção até caber (mais nós, contorno fiel à peça)."""
    # O low-pass denoisa a silhueta, mas RECUA a ponta de espigões finos reais —
    # `_preserve_spikes` restaura os trechos crus proeminentes ANTES do piso/âncoras.
    rp0 = resample_uniform(silhouette, 0.15, closed=True)
    clean = ensure_ccw(_preserve_spikes(rp0, lowpass_closed(rp0, win_mm=smooth_mm, step=0.15),
                                        span_mm=min_dist_mm))
    rp = resample_uniform(clean, step, closed=True)
    n = len(rp)
    report = {"shape": None}
    if n < 4:
        return ([], report) if return_report else []
    modeled = None
    if shape == "rect" and not faithful:         # forma DECLARADA: modelo exato (v0.13)
        modeled, report["shape"] = _fit_shape_rect(clean, corner_radius_mm, pocket_eps)
    if modeled is not None:
        cubics = modeled
    elif not faithful:                           # POCKET de encaixe (âncoras por quadrante)
        field = _floor_field(clean, 0.0, ppm)    # piso de contenção = peça denoisada
        cubics = _fit_anchored(rp, field, pocket_eps, min_dist_mm=min_dist_mm,
                               line_tol_mm=line_tol_mm, arc_tol_mm=arc_tol_mm,
                               corner_radius_mm=corner_radius_mm)
    else:
        # FIEL/ilimitado: âncoras do fecho convexo + subdivisão por contenção (legado).
        field = _floor_field(clean, 0.0, ppm)
        cfield = _ceil_field(clean, ppm)             # teto: fiel também p/ FORA
        anchors = hull_anchor_indices(rp, simplify_mm=simplify_mm)
        if len(anchors) < 2:
            anchors = [0, n // 2]
        tang = _anchor_tangents(rp, anchors)         # tangente suave (marcha) por âncora
        cubics = []
        for seg, t1, t2 in _anchor_segments(rp, anchors, tang):
            _fit_segment_contained(seg, t1, t2, field, eps, cubics, ceil_field=cfield)

    # Modelo paramétrico já é exato e simétrico na PRÓPRIA pose; espelhar em torno do
    # eixo da bbox (que ignora a rotação da peça) o entortaria — simetria só no genérico.
    if symmetry and symmetry != 'none' and modeled is None:
        min_x, min_y, max_x, max_y = bbox(silhouette)
        if symmetry == 'both':
            cubics = symmetrize_beziers(cubics, 'vertical', 0.5 * (min_x + max_x))
            cubics = symmetrize_beziers(cubics, 'horizontal', 0.5 * (min_y + max_y))
        else:
            c = 0.5 * (min_x + max_x) if symmetry == 'vertical' else 0.5 * (min_y + max_y)
            cubics = symmetrize_beziers(cubics, symmetry, c)

    # De-loop: garante um contorno fechado SIMPLES (sem auto-cruzar) — exigência geométrica
    # do pocket (dentro/fora bem definido p/ o boolean a jusante). Roda após a simetria p/
    # também limpar cruzamentos na emenda das metades espelhadas.
    cubics = _repair_self_intersections(cubics)
    return (cubics, report) if return_report else cubics


def _scale_cubics_to_bbox(cubics, target_w, target_h):
    """Normaliza as cúbicas (por eixo, em torno do canto da bbox) p/ a bbox achatada
    ficar EXATAMENTE `target_w × target_h` — garante a dimensão real medida pela grade."""
    flat = flatten_beziers(cubics)
    min_x, min_y, max_x, max_y = bbox(flat)
    cw, ch = max_x - min_x, max_y - min_y
    sx = target_w / cw if cw > 1e-9 else 1.0
    sy = target_h / ch if ch > 1e-9 else 1.0
    return [tuple((min_x + (qx - min_x) * sx, min_y + (qy - min_y) * sy) for (qx, qy) in bez)
            for bez in cubics]
