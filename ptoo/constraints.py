#!/usr/bin/env python3
# =============================================================================
# constraints.py — restrições do usuário: giro, pins e segmentos fixos
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1): o que o editor grava e o pipeline
# respeita a cada reajuste (design.md §Edições e reajuste) — o giro manual (afim em torno do
# centro), os PINS (nó reposicionado deforma a silhueta localmente) e os
# SEGMENTOS FIXOS (trecho entre dois pins costurado literal na silhueta e
# emitido literal nas cúbicas). Mudanças da cópia: avisos estruturados (diag)
# e mensagens em inglês (D3). A leitura/gravação do sidecar fica no project.py.
# =============================================================================

import math

import numpy as np

from ptoo import diag
from ptoo.fit.symmetry import _split_cubic
from ptoo.geom import _dist_point_seg, bezier_point, flatten_beziers

PIN_FALLOFF_MM = 6.0        # meia-janela (mm de ARCO) da deformação de um PIN (v0.15): o
                            # vértice mais próximo do pin recebe o Δ inteiro (a curva passa
                            # EXATA por ele) e o Δ decai em cos² até zerar a esta distância
                            # ao longo do contorno — correção LOCAL (sombra num trecho) sem
                            # arrastar o resto da silhueta. Ver apply_pins.
SEG_SPLICE_DEV_MM = 15.0    # v0.18: desvio máximo (mm) p/ CASAR um arco do contorno com um
                            # SEGMENTO FIXO salvo no sidecar (apply_segments e
                            # splice_fixed_cubics escolhem, entre os dois arcos possíveis
                            # entre A e B, o de menor desvio à geometria salva). Generoso de
                            # propósito: o desvio legítimo é o ERRO de detecção que o usuário
                            # corrigiu (sombra de vários mm); acima disto a costura é
                            # recusada com aviso e o replay cai no comportamento v0.17
                            # (pins apenas) — melhor não costurar do que costurar errado.
LONE_PIN_NODE_MM = 0.5      # F7.3: pin solto a ≤ isto de um nó da curva ajustada move esse
                            # nó até o pin; mais longe, a cúbica é cortada e ganha um nó
                            # (evita cúbicas minúsculas ao lado de um nó). Ver emit_lone_pins.


def apply_pins(sil, pins, falloff_mm=PIN_FALLOFF_MM):
    """Replay dos PINS (pontos fixos marcados no --edit, v0.15): deforma a silhueta
    `sil` (polilinha fechada em mm) p/ passar EXATAMENTE por cada pin. Para cada pin,
    o vértice mais próximo recebe o Δ inteiro e o Δ decai em cos² ao longo do ARCO
    (dos dois lados) até zerar em `falloff_mm` — correção local (o usuário fixou a
    borda verdadeira onde a segmentação errou, ex.: sombra), o resto do contorno fica
    INTACTO. Pins aplicados em sequência; devolve NOVA lista (cópia se não há pins)."""
    out = list(sil)
    n = len(out)
    if n < 2:
        return out
    for pin in pins:
        px, py = float(pin[0]), float(pin[1])
        base = list(out)                         # arco medido ANTES da deformação DESTE pin
        j = min(range(n), key=lambda i: (base[i][0] - px) ** 2 + (base[i][1] - py) ** 2)
        dx, dy = px - base[j][0], py - base[j][1]
        if dx == 0.0 and dy == 0.0:
            continue
        half = math.pi / (2.0 * falloff_mm)
        out[j] = (px, py)                        # centro da janela: Δ inteiro (exato)
        for sgn in (1, -1):                      # decai p/ os dois lados do arco
            s = 0.0
            k = j
            for _ in range(n - 1):
                k2 = (k + sgn) % n
                s += math.hypot(base[k2][0] - base[k][0], base[k2][1] - base[k][1])
                k = k2
                if s >= falloff_mm or k == j:
                    break
                w = math.cos(half * s) ** 2
                out[k] = (out[k][0] + dx * w, out[k][1] + dy * w)
    return out


# --- segmentos FIXOS (v0.18): replay da geometria salva no sidecar ------------
def _pts_close(p, q, eps=1e-6):
    return abs(p[0] - q[0]) <= eps and abs(p[1] - q[1]) <= eps


def _segment_chains(segments, eps=1e-6):
    """Agrupa os segmentos fixos em CADEIAS de trechos consecutivos (o `b` de um é
    o `a` do próximo) — um setor inteiro protegido é costurado de uma vez, com um
    único par de emendas nas pontas."""
    remaining = list(segments)
    chains = []
    while remaining:
        chain = [remaining.pop(0)]
        grew = True
        while grew and remaining:
            grew = False
            for s in list(remaining):
                if _pts_close(s["a"], chain[-1]["b"], eps):
                    chain.append(s)
                    remaining.remove(s)
                    grew = True
                elif _pts_close(s["b"], chain[0]["a"], eps):
                    chain.insert(0, s)
                    remaining.remove(s)
                    grew = True
        chains.append(chain)
    return chains


def _chain_polyline(chain, seg=16):
    """Polilinha ABERTA a→b da cadeia (cúbicas salvas achatadas + o ponto final —
    flatten_beziers omite o endpoint, que aqui é a ponta B da emenda)."""
    pts = flatten_beziers([s["cubic"] for s in chain], seg=seg)
    b = chain[-1]["cubic"][3]
    pts.append((float(b[0]), float(b[1])))
    return pts


def _mean_dev_to_polyline(pts, poly, max_samples=64):
    """Desvio MÉDIO (mm) dos pontos `pts` à polilinha `poly` (subamostrado — é só o
    critério de escolha do arco, não precisa de precisão fina)."""
    if not pts or len(poly) < 2:
        return float("inf")
    step = max(1, len(pts) // max_samples)
    sample = pts[::step]
    total = 0.0
    for p in sample:
        total += min(_dist_point_seg(p, poly[k], poly[k + 1])
                     for k in range(len(poly) - 1))
    return total / len(sample)


def apply_segments(sil, segments, max_dev_mm=SEG_SPLICE_DEV_MM):
    """Replay dos SEGMENTOS FIXOS (v0.18) na silhueta: p/ cada cadeia de trechos
    fixos, substitui o arco de `sil` entre as pontas A e B pela geometria SALVA
    (cúbicas do editor achatadas). O arco certo (entre os dois possíveis) é o de
    menor desvio à geometria salva — robusto à orientação da silhueta; desvio acima
    de `max_dev_mm` recusa a costura com AVISO (fallback: silhueta intacta, valem só
    os pins). Roda DEPOIS de apply_pins (A e B já estão exatos na silhueta).
    Devolve NOVA lista (cópia se não há segmentos)."""
    out = list(sil)
    if not segments or len(out) < 3:
        return out
    for chain in _segment_chains(segments):
        target = _chain_polyline(chain)
        a, b = target[0], target[-1]
        if _pts_close(a, b):                     # cadeia FECHADA: contorno todo fixo
            return target[:-1]
        n = len(out)
        ia = min(range(n), key=lambda i: (out[i][0] - a[0]) ** 2 + (out[i][1] - a[1]) ** 2)
        ib = min(range(n), key=lambda i: (out[i][0] - b[0]) ** 2 + (out[i][1] - b[1]) ** 2)
        if ia == ib:
            diag.warn("fixed_segment_ignored",
                      f"Fixed segment ignored: both ends fall on the same silhouette vertex "
                      f"near ({a[0]:.1f}, {a[1]:.1f}) mm.", at_mm=[round(a[0], 2), round(a[1], 2)])
            continue
        arc_ab = [out[(ia + k) % n] for k in range(((ib - ia) % n) + 1)]
        arc_ba = [out[(ib + k) % n] for k in range(((ia - ib) % n) + 1)]
        dev_ab = _mean_dev_to_polyline(arc_ab, target)
        dev_ba = _mean_dev_to_polyline(arc_ba, target)
        if min(dev_ab, dev_ba) > max_dev_mm:
            diag.warn("fixed_segment_not_spliced",
                      f"Fixed segment not applied: deviation {min(dev_ab, dev_ba):.1f} mm > "
                      f"{max_dev_mm:.0f} near ({a[0]:.1f}, {a[1]:.1f}) mm — the outline changed "
                      f"too much; redo that stretch in the editor.",
                      deviation_mm=round(min(dev_ab, dev_ba), 2), at_mm=[round(a[0], 2), round(a[1], 2)])
            continue
        if dev_ab <= dev_ba:                     # arco ia→ib é o fixo: entra a→b
            kept = [out[(ib + k) % n] for k in range(1, (ia - ib) % n)]
            out = list(target) + kept
        else:                                    # arco ib→ia é o fixo: entra b→a
            kept = [out[(ia + k) % n] for k in range(1, (ib - ia) % n)]
            out = list(reversed(target)) + kept
    return out


def _nearest_on_path(cubics, pt, coarse=32, refine=24):
    """(índice da cúbica, t, distância) do ponto do caminho fechado `cubics` mais
    próximo de `pt` — amostragem grossa + busca ternária local (precisão de sobra
    p/ um corte de emenda, que depois é ENCAIXADO exato no pin)."""
    best = (0, 0.0, float("inf"))
    for k, bez in enumerate(cubics):
        for i in range(coarse + 1):
            t = i / coarse
            q = bezier_point(bez, t)
            d = math.hypot(q[0] - pt[0], q[1] - pt[1])
            if d < best[2]:
                best = (k, t, d)
    k, t0, _ = best
    lo, hi = max(0.0, t0 - 1.0 / coarse), min(1.0, t0 + 1.0 / coarse)
    for _ in range(refine):
        m1 = lo + (hi - lo) / 3.0
        m2 = hi - (hi - lo) / 3.0
        q1 = bezier_point(cubics[k], m1)
        q2 = bezier_point(cubics[k], m2)
        if math.hypot(q1[0] - pt[0], q1[1] - pt[1]) <= \
           math.hypot(q2[0] - pt[0], q2[1] - pt[1]):
            hi = m2
        else:
            lo = m1
    t = 0.5 * (lo + hi)
    q = bezier_point(cubics[k], t)
    return k, t, math.hypot(q[0] - pt[0], q[1] - pt[1])


def _cubic_len(bez):
    """Comprimento aproximado (corda + polígono de controle) / 2 — só p/ descartar
    pedaços DEGENERADOS de um corte em t≈0/1."""
    chord = math.hypot(bez[3][0] - bez[0][0], bez[3][1] - bez[0][1])
    poly = sum(math.hypot(bez[i + 1][0] - bez[i][0], bez[i + 1][1] - bez[i][1])
               for i in range(3))
    return 0.5 * (chord + poly)


def _path_portion(cubics, k1, t1, k2, t2, min_len=1e-9):
    """Pedaço do caminho fechado de (k1,t1) até (k2,t2) ANDANDO ADIANTE, como lista
    de cúbicas (cortes de de Casteljau nas pontas; pedaços degenerados filtrados)."""
    n = len(cubics)
    if k1 == k2 and t1 < t2:                     # dentro de UMA cúbica
        mid = _split_cubic(cubics[k1], t1)[1]
        piece = _split_cubic(mid, (t2 - t1) / (1.0 - t1))[0] if t1 < 1.0 else mid
        return [piece] if _cubic_len(piece) > min_len else []
    out = [_split_cubic(cubics[k1], t1)[1]]
    k = (k1 + 1) % n
    while k != k2:
        out.append(cubics[k])
        k = (k + 1) % n
    out.append(_split_cubic(cubics[k2], t2)[0])
    return [bez for bez in out if _cubic_len(bez) > min_len]


def _snap_endpoint(bez, which, pt):
    """Encaixa uma ponta da cúbica EXATAMENTE em `pt`, transladando o handle junto
    (posição exata no pin; a tangente do lado calculado se preserva — G1 aproximado,
    G0 garantido, como o plano v0.18 §5.3 admite)."""
    p0, c1, c2, p3 = bez
    if which == 0:
        dx, dy = pt[0] - p0[0], pt[1] - p0[1]
        return ((float(pt[0]), float(pt[1])), (c1[0] + dx, c1[1] + dy), c2, p3)
    dx, dy = pt[0] - p3[0], pt[1] - p3[1]
    return (p0, c1, (c2[0] + dx, c2[1] + dy), (float(pt[0]), float(pt[1])))


def splice_fixed_cubics(cubics, segments, max_dev_mm=SEG_SPLICE_DEV_MM):
    """Emissão LITERAL dos segmentos fixos (v0.18): substitui, no caminho ajustado
    `cubics`, o arco correspondente a cada cadeia de trechos fixos pelas cúbicas
    SALVAS — bit a bit o que o usuário finalizou no --edit. O caminho é CORTADO
    (de Casteljau) nos pontos mais próximos de A e B, o arco de menor desvio à
    geometria salva sai, e as emendas do lado calculado são encaixadas EXATAS em
    A/B (o lado fixo nunca cede). No trecho protegido nenhum nó do ajuste
    sobrevive — o algoritmo não adiciona nem move nada ali. Desvio acima de
    `max_dev_mm` recusa a costura com aviso (caminho intacto)."""
    out = list(cubics)
    if not segments or not out:
        return out
    for chain in _segment_chains(segments):
        stored = [tuple((float(x), float(y)) for (x, y) in s["cubic"]) for s in chain]
        target = _chain_polyline(chain)
        a, b = target[0], target[-1]
        if _pts_close(a, b):                     # cadeia FECHADA: contorno todo fixo
            return stored
        k1, t1, _da = _nearest_on_path(out, a)
        k2, t2, _db = _nearest_on_path(out, b)
        if k1 == k2 and abs(t1 - t2) < 1e-9:
            diag.warn("fixed_segment_ignored",
                      f"Fixed segment ignored on output: both ends fall on the same path "
                      f"point near ({a[0]:.1f}, {a[1]:.1f}) mm.", at_mm=[round(a[0], 2), round(a[1], 2)])
            continue
        arc_ab = flatten_beziers(_path_portion(out, k1, t1, k2, t2))
        arc_ba = flatten_beziers(_path_portion(out, k2, t2, k1, t1))
        dev_ab = _mean_dev_to_polyline(arc_ab, target)
        dev_ba = _mean_dev_to_polyline(arc_ba, target)
        if min(dev_ab, dev_ba) > max_dev_mm:
            diag.warn("fixed_segment_not_emitted",
                      f"Fixed segment not emitted literally: deviation "
                      f"{min(dev_ab, dev_ba):.1f} mm > {max_dev_mm:.0f} near "
                      f"({a[0]:.1f}, {a[1]:.1f}) mm — redo that stretch in the editor.",
                      deviation_mm=round(min(dev_ab, dev_ba), 2), at_mm=[round(a[0], 2), round(a[1], 2)])
            continue
        if dev_ab <= dev_ba:                     # arco (k1,t1)→(k2,t2) é o fixo
            kept = _path_portion(out, k2, t2, k1, t1)
            first_pt, last_pt = b, a             # o que fica vai de B de volta a A
            fixed = stored
        else:                                    # orientação oposta: salvo entra b→a
            kept = _path_portion(out, k1, t1, k2, t2)
            first_pt, last_pt = a, b
            fixed = [(p3, c2, c1, p0) for (p0, c1, c2, p3) in reversed(stored)]
        if not kept:                             # arco calculado sumiu: nada p/ emendar
            out = fixed
            continue
        kept[0] = _snap_endpoint(kept[0], 0, first_pt)
        kept[-1] = _snap_endpoint(kept[-1], 3, last_pt)
        out = list(fixed) + kept
    return out


def emit_lone_pins(cubics, pins, segments, node_snap_mm=LONE_PIN_NODE_MM):
    """Pins SOLTOS viram nós EXATOS da curva emitida (F7.3). O ajuste não conhece pins:
    `apply_pins` só faz a silhueta passar pelo pin, e a suavização e o pocket por cima
    levavam a curva a 0,1–1,3 mm dele, sem nó ali — a correção do usuário sumia no
    re-run. Pin que é ponta de segmento fixo fica com `splice_fixed_cubics`. Para cada
    pin solto: se um nó da cúbica mais próxima está a ≤ `node_snap_mm`, esse nó vai ao
    pin; senão a cúbica é cortada (de Casteljau) no ponto mais próximo e o novo nó vai
    ao pin. Handles transladados junto (G0 exato, G1 aproximado, como nas emendas)."""
    out = list(cubics)
    if not out or not pins:
        return out
    ends = [s["a"] for s in segments] + [s["b"] for s in segments]
    for pin in pins:
        pin = (float(pin[0]), float(pin[1]))
        if any(_pts_close(pin, e) for e in ends):
            continue
        n = len(out)
        k, t, _d = _nearest_on_path(out, pin)
        bez = out[k]
        d0 = math.hypot(bez[0][0] - pin[0], bez[0][1] - pin[1])
        d3 = math.hypot(bez[3][0] - pin[0], bez[3][1] - pin[1])
        if min(d0, d3) <= node_snap_mm:
            j = k if d0 <= d3 else (k + 1) % n      # a cúbica que COMEÇA nesse nó
            if _pts_close(out[j][0], pin, 0.0):
                continue                             # já é nó exato
            out[j] = _snap_endpoint(out[j], 0, pin)
            out[(j - 1) % n] = _snap_endpoint(out[(j - 1) % n], 3, pin)
            continue
        a, b = _split_cubic(bez, t)
        out[k:k + 1] = [_snap_endpoint(a, 3, pin), _snap_endpoint(b, 0, pin)]
    return out


def adjust_rot_affine(rot_deg, center_mm, mmpp_x, mmpp_y):
    """Matriz 2×3 (pixel→pixel) do giro manual: +φ em mm (Y p/ cima) em torno de
    `center_mm` vira K = D·R(φ)·D⁻¹ no referencial do pixel (Y p/ baixo), com
    D = diag(1/mmpp_x, −1/mmpp_y) — anisotropia mmpp_x ≠ mmpp_y incluída. FONTE
    ÚNICA da matriz: a view do editor (fundo girado no modo Rotate) e o replay do
    sidecar compõem/aplicam esta mesma K."""
    phi = math.radians(rot_deg)
    c, s = math.cos(phi), math.sin(phi)
    k01 = (mmpp_y / mmpp_x) * s
    k10 = -(mmpp_x / mmpp_y) * s
    pcx = center_mm[0] / mmpp_x
    pcy = -center_mm[1] / mmpp_y
    return np.array([[c, k01, pcx - c * pcx - k01 * pcy],
                     [k10, c, pcy - k10 * pcx - c * pcy]], np.float64)
