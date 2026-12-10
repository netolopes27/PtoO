#!/usr/bin/env python3
# =============================================================================
# maskops.py — operações na máscara: nível, simetria, regularização, humilde
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.4). Tudo aqui age na MÁSCARA, antes
# da extração do contorno:
#   - level: auto-nível fino (minAreaRect + reta longa) gira foto+máscara juntas;
#   - symmetrize_mask: média das metades pelo campo de distância com sinal;
#   - regularize_silhouette: limpa a borda (isotrópica ou só reentrâncias);
#   - humble_rewrite: troca vãos sem apoio visual por cordas e os sinaliza.
# Mudanças da cópia: avisos estruturados (diag) e mensagens em inglês (D3).
# =============================================================================

import math
import os

import cv2
import numpy as np

from ptoo import diag
from ptoo.contour import extract_outline
from ptoo.fit.anchors import PROTRUSION_DEV_MM
from ptoo.fit.primitives import _detect_line_runs
from ptoo.geom import resample_uniform
from ptoo.imageio import write_image
from ptoo.rectify import PX_PER_MM

MASK_SMOOTH_MM = 0.0        # regularização da SILHUETA (raio mm): borra o campo de distância com
                            # sinal e re-corta em 0, removendo saliências/ondulações de amplitude
                            # < este valor na borda da MÁSCARA (típicas na carcaça PRETA, de baixo
                            # contraste) sem arredondar os cantos macro. 0 = desligado. Ortogonal
                            # ao SMOOTH_MM (que age na curva); aqui a forma é limpa na FONTE.
MASK_SMOOTH_WARN_AREA_MM2 = 1.0  # área mínima (mm²) de uma saliência REMOVIDA pelo
                            # --mask-smooth-mm p/ disparar o aviso (junto com proeminência
                            # ≥ PROTRUSION_DEV_MM): abaixo disso é ruído de borda, que
                            # remover é justamente o trabalho da regularização.
SYM_SEARCH_MM = 4.0         # busca do eixo de simetria em torno do centroide (± mm), maximizando IoU
LEVEL_MIN_DEG = 0.2         # --level (F3): desvio MÍNIMO p/ aplicar a correção — abaixo disto a
                            # peça já está nivelada e girar só degradaria a foto (INTER_LINEAR);
                            # garante saída IDÊNTICA ao baseline no que já está no nível.
LEVEL_MAX_DEG = 7.0         # --level: teto da correção FINA. A foto deve vir "o mais no nível
                            # possível"; acima disto a inclinação não é acidente de apoio — warn
                            # e segue sem girar (reposicione a peça em vez de confiar no giro).
LEVEL_ASPECT_MIN = 1.05     # --level: razão de aspecto do minAreaRect abaixo disto = peça
                            # ~quadrada/redonda → envelope instável (num disco o ângulo é ruído).
                            # Só corrige se uma RETA longa do contorno confirmar que há aresta.
LEVEL_LINE_MIN_MM = 8.0     # --level: comprimento mínimo (mm) da reta "alinhável" que resgata a
                            # peça ~quadrada da guarda acima (quadrado tem aresta; disco não).
HUMBLE_MIN_FIRM_FRAC = 0.5  # gatilho do modo AUTO do contorno HUMILDE (v0.12): fração da
                            # borda com apoio visual (gradiente) abaixo disto = "não existe
                            # borda clara em quase todo o objeto" → ativa o fallback de
                            # cordas entre trechos firmes. Ver humble_rewrite.
HUMBLE_GRAD_WIN_MM = 0.5    # janela de tolerância da FIRMEZA: a borda da máscara pode estar
                            # a ~meio mm do degrau real da foto — dilata |Sobel| por este
                            # raio antes de amostrar sob cada ponto do contorno.
HUMBLE_SLIVER_TEX_FRAC = 0.03  # guarda de LISURA do descarte: a lasca entre o vão original e
                            # a corda só é descartável se MENOS disto dos pixels têm gradiente
                            # acima do limiar (papel/sombra são lisos; peça real tem textura).
HUMBLE_SLIVER_MIN_MM2 = 4.0 # lasca menor que isto (mm²) é descartável SEM olhar a textura:
                            # pequena demais p/ conter feature real (e a fração seria ruidosa).
HUMBLE_MIN_GAP_MM = 10.0    # piso da SUBDIVISÃO: vão texturizado menor que isto não divide
                            # mais — mantém a borda original e FLAGRA p/ revisão no --edit.
HUMBLE_FIRM_CLOSE_MM = 1.0  # limpeza da classificação: buraco INCERTO < isto entre firmes
                            # fecha (vira firme) — evita retalhar um degrau real por ruído.
HUMBLE_FIRM_ISLAND_MM = 2.0 # ...e ilha FIRME < isto vira incerta (âncora de chatter não
                            # sustenta corda; melhor cair no vão vizinho).
HUMBLE_CHORD_STEP_MM = 1.0  # densificação das cordas (~1 ponto/mm): o resto do pipeline
                            # (low-pass, reamostragem, primitivas) espera contorno denso.
HUMBLE_GRAD_FLOOR = 8.0     # piso ABSOLUTO de |Sobel| do "apoio visual": abaixo disto (e de
                            # 4× a mediana global do gradiente) é ruído de papel/JPEG, não
                            # degrau. Borda sem NENHUM valor acima do piso = 0% firme (§9).
HUMBLE_GRAD_CAP = 3.0       # teto do limiar de firmeza = este fator × o piso: impede o Otsu
                            # de dividir uma borda TODA forte (thermpro: p5=51 ≫ papel ~6)
                            # e chamar a metade menos contrastada de incerta — acima de
                            # 3× o nível liso da foto já é degrau real, não halo.


# --- simetria: espelha a máscara e tira a MÉDIA das duas metades --------------
# Muitos objetos são simétricos: se o eixo é conhecido, a metade esquerda e a
# metade direita (ou topo/baixo) são DUAS medições do MESMO contorno. Espelhar e
# fazer a média cancela o ruído aleatório da foto (sombra, serrilhado de um lado
# só, realce assimétrico) e FORÇA a simetria perfeita. A média de duas formas é
# feita pelo campo de distância COM SINAL (positivo dentro, negativo fora): médio
# os dois campos e corto em 0 → a "forma média" (média morfológica), não a
# interseção (AND) nem a união (OR), que enviesariam p/ dentro/fora.
def _signed_distance(mask):
    """Distância com sinal (mm-agnóstica, em px): >0 dentro, <0 fora da máscara."""
    inside = cv2.distanceTransform(mask, cv2.DIST_L2, 5).astype(np.float32)
    outside = cv2.distanceTransform(255 - mask, cv2.DIST_L2, 5).astype(np.float32)
    return inside - outside


def _mask_from_sdf(sdf):
    """Re-binariza um campo de distância com sinal em máscara 0/255 (corte em 0)."""
    return (sdf >= 0.0).astype(np.uint8) * 255


def _reflect_mask(mask, axis, c):
    """Reflete a máscara na linha de simetria: 'vertical' = linha VERTICAL em x=c
    (espelha esquerda↔direita), 'horizontal' = linha HORIZONTAL em y=c (topo↔baixo)."""
    h, w = mask.shape
    if axis == "vertical":
        M = np.array([[-1.0, 0.0, 2.0 * c], [0.0, 1.0, 0.0]], np.float32)
    else:
        M = np.array([[1.0, 0.0, 0.0], [0.0, -1.0, 2.0 * c]], np.float32)
    return cv2.warpAffine(mask, M, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)


def snap90(angle_deg):
    """Desvio (graus) de `angle_deg` ao múltiplo de 90° mais próximo, em [−45°, +45°).
    É o "quanto falta p/ ficar no nível" de um envelope retangular (F3/--level)."""
    return (angle_deg + 45.0) % 90.0 - 45.0


def estimate_level_angle(mask, ppmm=PX_PER_MM):
    """F3 (--level auto): estima a inclinação FINA da peça pelo ENVELOPE —
    `cv2.minAreaRect` da maior componente, desvio ao múltiplo de 90° mais próximo
    (mod 90 em [−45°,+45°)). Recuperou EXATO os ângulos injetados no experimento do
    plano 011. Devolve `(desvio°, centro_px, None)`, ou `(None, None, motivo)` quando
    não dá p/ confiar: peça ~quadrada/redonda (aspecto < LEVEL_ASPECT_MIN) SEM nenhuma
    reta ≥ LEVEL_LINE_MIN_MM alinhável no contorno — um disco deixa o envelope
    instável; um quadrado tem arestas que o confirmam."""
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None, None, "no contour in the mask"
    c = max(cnts, key=cv2.contourArea)
    (cx, cy), (w, h), ang = cv2.minAreaRect(c)
    if min(w, h) < 1e-6:
        return None, None, "degenerate mask"
    dev = snap90(ang)
    if max(w, h) / min(w, h) < LEVEL_ASPECT_MIN:
        step = 0.4
        rp = resample_uniform(extract_outline(mask, 1.0 / ppmm), step, closed=True)
        n = len(rp)
        aligned = False
        for (i0, i1) in _detect_line_runs(rp, step, min_len_mm=LEVEL_LINE_MIN_MM):
            a, b = rp[i0 % n], rp[i1 % n]
            la = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
            if abs(snap90(la)) <= LEVEL_MAX_DEG:
                aligned = True
                break
        if not aligned:
            return None, None, "part is ~square/round with no straight edge to align (unstable envelope)"
    return dev, (cx, cy), None


def level_rect_and_mask(rect, mask, ppmm=PX_PER_MM, debug_dir=None, return_matrix=False):
    """F3 (--level auto): "coloca no nível" a peça apoiada levemente torta na base —
    estima o desvio (estimate_level_angle) e gira `rect` E `mask` com a MESMA matriz
    (centro da peça; máscara em NEAREST), SEM re-segmentar: overlay e todos os
    estágios seguintes consomem o par já nivelado de graça. Aplica só na faixa
    LEVEL_MIN_DEG ≤ |desvio| ≤ LEVEL_MAX_DEG (abaixo: já nivelado, não mexe — saída
    idêntica; acima: warn e segue sem girar). Devolve (rect, mask, desvio | None) e, com
    `return_matrix`, também a matriz 2×3 do giro (px → px; None sem giro) — o pipeline a
    usa para levar os cliques da IA da tela ao referencial da segmentação (F6.3)."""
    out = (lambda r, m, d, M=None: (r, m, d, M) if return_matrix else (r, m, d))
    dev, center, reason = estimate_level_angle(mask, ppmm=ppmm)
    if dev is None:
        diag.warn("level_skipped", f"Auto-level: no correction — {reason}.", reason=reason)
        return out(rect, mask, None)
    if abs(dev) < LEVEL_MIN_DEG:
        return out(rect, mask, None)
    if abs(dev) > LEVEL_MAX_DEG:
        diag.warn("level_out_of_range",
                  f"Auto-level: estimated tilt {dev:+.2f}° is outside the fine range "
                  f"(±{LEVEL_MAX_DEG:.0f}°) — place the part straighter; no correction.",
                  tilt_deg=round(dev, 2), limit_deg=LEVEL_MAX_DEG)
        return out(rect, mask, None)
    # Sinal validado em sintético: girar por +desvio (getRotationMatrix2D) ZERA o
    # resíduo (o referencial mm tem Y p/ cima e a imagem p/ baixo — a convenção do
    # OpenCV já absorve a inversão; ver TestAutoLevel).
    M = cv2.getRotationMatrix2D(center, dev, 1.0)
    h, w = mask.shape[:2]
    rect2 = cv2.warpAffine(rect, M, (w, h), flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_REPLICATE)
    mask2 = cv2.warpAffine(mask, M, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "02a_leveled.png"), mask2)
    return out(rect2, mask2, dev, M)


def symmetrize_mask(mask, axis, ppmm=PX_PER_MM, search_mm=SYM_SEARCH_MM, debug_dir=None):
    """Impõe a simetria do objeto: acha o eixo (parte do centroide, refina por máx.
    IoU entre a máscara e seu espelho ±`search_mm`) e devolve a MÉDIA morfológica
    das duas metades (média dos campos de distância com sinal). `axis` ∈
    {'vertical','horizontal','both'}; 'both' aplica os dois eixos em sequência."""
    if axis == "both":
        return symmetrize_mask(symmetrize_mask(mask, "vertical", ppmm, search_mm),
                               "horizontal", ppmm, search_mm, debug_dir=debug_dir)
    m = cv2.moments(mask, binaryImage=True)
    if m["m00"] == 0:
        return mask
    c0 = (m["m10"] / m["m00"]) if axis == "vertical" else (m["m01"] / m["m00"])

    # Refina o eixo: o centroide é o eixo exato p/ uma forma perfeita, mas a foto
    # tem ruído/leve perspectiva — varre ±search_mm a 0,5 px e fica com o de maior IoU.
    rng = max(1, int(round(search_mm * ppmm)))
    best_c, best_iou = c0, -1.0
    for c in (c0 + 0.5 * d for d in range(-rng, rng + 1)):
        refl = _reflect_mask(mask, axis, c)
        inter = np.count_nonzero(cv2.bitwise_and(mask, refl))
        union = np.count_nonzero(cv2.bitwise_or(mask, refl))
        iou = (inter / union) if union else 0.0
        if iou > best_iou:
            best_iou, best_c = iou, c

    refl = _reflect_mask(mask, axis, best_c)
    sdf = 0.5 * (_signed_distance(mask) + _signed_distance(refl))
    out = _mask_from_sdf(sdf)
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        dbg = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
        dbg[:, :, 2] = refl                                # vermelho = espelho
        write_image(os.path.join(debug_dir, "02b_symmetry_pair.png"), dbg)
        write_image(os.path.join(debug_dir, "02b_symmetric.png"), out)
    return out


def regularize_silhouette(mask, radius_mm, ppmm=PX_PER_MM, debug_dir=None,
                          preserve_convex=False, warn_removed=True):
    """Suaviza a SILHUETA da máscara borrando o campo de distância com sinal (reusa
    `_signed_distance`) e re-cortando em 0. Remove saliências e reentrâncias de amplitude
    < `radius_mm` de forma ISOTRÓPICA — some com as ondulações da borda serrilhada (típicas
    na carcaça PRETA, onde o contraste contra a sombra é baixo) SEM arredondar os cantos
    macro (raio ≫ radius_mm). É ortogonal ao `--smooth-mm` (que age na curva já extraída):
    aqui a forma é limpa na FONTE, antes de extrair o contorno. `radius_mm` ≤ 0 = no-op.

    `preserve_convex=True` (v0.5, Etapa B): em vez do borrado puro, toma `max(sdf, blur)` —
    um *closing* no campo de distância. Só preenche REENTRÂNCIAS (côncavas, ruído da serrilha)
    e PRESERVA os RESSALTOS convexos (ex.: a aba lateral da peça), que o borrado isotrópico
    arredondaria junto. Cuidado: também mantém picos de ruído convexo (raros sub-mm).

    `warn_removed=False` cala o aviso de saliência convexa removida: ele nomeia o
    `--mask-smooth-mm`, então só cabe quando é ELE que está chamando. O `segment_trace`
    reusa esta função p/ limpar a tremida da mão — o alvo declarado, não uma perda."""
    if not radius_mm or radius_mm <= 0:
        return mask
    sdf = _signed_distance(mask)
    blur = cv2.GaussianBlur(sdf, (0, 0), sigmaX=radius_mm * ppmm)
    # max(sdf,blur) = closing no SDF: escolhe o mais "dentro" → enche côncavos, mantém convexos.
    sdf = np.maximum(sdf, blur) if preserve_convex else blur
    out = _mask_from_sdf(sdf)
    # v0.7: a remoção de uma saliência convexa REAL (ex.: o gancho da fita de uma trena) é
    # silenciosa p/ o gate `contém` (medido sobre a silhueta já regularizada) — então AVISA
    # quando some algo com proeminência ≥ PROTRUSION_DEV_MM e área ≥ o piso (ruído de borda,
    # que é o alvo legítimo da regularização, fica abaixo dos dois cortes).
    removed = cv2.bitwise_and(mask, cv2.bitwise_not(out))
    if warn_removed and np.any(removed):
        dist = cv2.distanceTransform(cv2.bitwise_not(out), cv2.DIST_L2, 5)
        num, labels, stats, _ = cv2.connectedComponentsWithStats(removed, 8)
        for i in range(1, num):
            area_mm2 = stats[i, cv2.CC_STAT_AREA] / (ppmm * ppmm)
            if area_mm2 < MASK_SMOOTH_WARN_AREA_MM2:
                continue
            prom_mm = float(dist[labels == i].max()) / ppmm
            if prom_mm >= PROTRUSION_DEV_MM:
                diag.warn("mask_smooth_removed_bump",
                          f"Mask smoothing removed a convex bump of ~{area_mm2:.1f} mm² "
                          f"(prominence ~{prom_mm:.1f} mm) — if it is a real feature of the "
                          f"part, keep bumps or use a smaller mask smoothing.",
                          area_mm2=round(area_mm2, 1), prominence_mm=round(prom_mm, 1))
                break
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "02c_regularized.png"), out)
    return out


def _cyclic_true_runs(flags):
    """Runs cíclicos de True no array booleano `flags`: [(start, stop)] com stop
    EXCLUSIVO em índice DESENROLADO (stop > n quando o run cruza a emenda do anel)."""
    n = len(flags)
    if flags.all():
        return [(0, n)]
    if not flags.any():
        return []
    # Gira p/ começar num False: no array girado nenhum run de True cruza a emenda.
    off = int(np.flatnonzero(~flags)[0])
    f = np.roll(flags, -off)
    d = np.diff(f.astype(np.int8))
    starts = np.flatnonzero(d == 1) + 1
    stops = list(np.flatnonzero(d == -1) + 1) + [n]
    runs = []
    for s in starts:
        e = next(x for x in stops if x > s)
        runs.append((int((s + off) % n), int((s + off) % n + (e - s))))
    return runs


def _flip_short_runs(flags, seglen, value, max_mm):
    """Limpeza da classificação firme/incerto: inverte os runs cíclicos de `value`
    com comprimento de arco < `max_mm` (fecha buracos incertos curtos / derruba
    ilhas firmes de chatter). Modifica e devolve `flags`."""
    n = len(flags)
    for s, e in _cyclic_true_runs(flags if value else ~flags):
        idx = np.arange(s, e) % n
        if float(seglen[idx].sum()) < max_mm:
            flags[idx] = not value
    return flags


def _humble_classify(mask, gray, ppmm):
    """Classifica cada ponto do contorno externo da máscara como FIRME (apoiado num
    degrau de gradiente da foto retificada) ou INCERTO. Limiar por Otsu sobre os
    valores da própria borda (adaptativo por foto, mesmo espírito do --shadow texture),
    com guarda p/ distribuição unimodal (borda toda parecida → decide contra o piso
    absoluto). Devolve (contorno Nx2 px, firm bool[N], seglen mm[N], gm, thr,
    firm_frac) ou None se não há contorno utilizável."""
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea).reshape(-1, 2)
    if len(c) < 8:
        return None
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    gm = cv2.magnitude(cv2.Sobel(blur, cv2.CV_32F, 1, 0, ksize=3),
                       cv2.Sobel(blur, cv2.CV_32F, 0, 1, ksize=3))
    r = max(1, int(round(HUMBLE_GRAD_WIN_MM * ppmm)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    gmd = cv2.dilate(gm, k)                      # máximo local = janela de tolerância
    vals = gmd[c[:, 1], c[:, 0]]
    floor = max(HUMBLE_GRAD_FLOOR, 4.0 * float(np.median(gm)))
    vmax = float(vals.max())
    if vmax <= floor:                            # foto sem degrau NENHUM sob a borda
        firm = np.zeros(len(c), bool)
        thr = floor
    else:
        v8 = np.clip(vals * (255.0 / vmax), 0, 255).astype(np.uint8)
        t8, _ = cv2.threshold(v8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        # Teto: numa borda TODA forte o Otsu divide a própria moda e chamaria a metade
        # menos contrastada de incerta; acima de CAP× o nível liso já é degrau real.
        thr = min(float(t8) * vmax / 255.0, HUMBLE_GRAD_CAP * floor)
        firm = vals > thr
    seglen = np.hypot(*(np.roll(c, -1, axis=0) - c).T) / ppmm     # mm, ponto i → i+1
    firm = _flip_short_runs(firm.copy(), seglen, False, HUMBLE_FIRM_CLOSE_MM)
    firm = _flip_short_runs(firm, seglen, True, HUMBLE_FIRM_ISLAND_MM)
    total = float(seglen.sum())
    firm_frac = float(seglen[firm].sum() / total) if total > 0 else 1.0
    return c, firm, seglen, gm, float(thr), firm_frac


def _sliver_stats(ring_px, gm, thr, ppmm):
    """(área mm², fração texturizada) da LASCA delimitada pelo anel de pontos px
    `ring_px` — a região que uma corda descartaria. Rasteriza só no ROI da lasca."""
    p = np.asarray(np.rint(ring_px), np.int32)
    x0, y0 = p.min(axis=0); x1, y1 = p.max(axis=0)
    x0 = max(0, int(x0) - 1); y0 = max(0, int(y0) - 1)
    x1 = min(gm.shape[1] - 1, int(x1) + 1); y1 = min(gm.shape[0] - 1, int(y1) + 1)
    if x1 <= x0 or y1 <= y0:
        return 0.0, 0.0
    roi = np.zeros((y1 - y0 + 1, x1 - x0 + 1), np.uint8)
    cv2.fillPoly(roi, [p - (x0, y0)], 255)
    area_px = int(np.count_nonzero(roi))
    if area_px == 0:
        return 0.0, 0.0
    tex = int(np.count_nonzero((gm[y0:y1 + 1, x0:x1 + 1] > thr) & (roi > 0)))
    return area_px / (ppmm * ppmm), tex / area_px


def _sliver_is_smooth(ring_px, gm, thr, ppmm):
    """Guarda de lisura do descarte (§2 do plano v0.12): a lasca é descartável se for
    LISA (sem textura de peça) ou pequena demais p/ conter feature real."""
    area_mm2, tex = _sliver_stats(ring_px, gm, thr, ppmm)
    return area_mm2 < HUMBLE_SLIVER_MIN_MM2 or tex < HUMBLE_SLIVER_TEX_FRAC


def _humble_gap(c, seglen, gm, thr, ppmm, i0, i1, out, depth=0):
    """Processa o vão INCERTO entre os pontos firmes c[i0] e c[i1] (índices
    desenrolados, i1 > i0): corda se o descarte é liso; senão subdivide ao meio (por
    arco) e recursa; vão pequeno e ainda texturizado mantém a borda original (flag).
    Anexa segmentos ['chord'|'keep', i0, i1] a `out`."""
    n = len(c)
    ring = [c[j % n] for j in range(i0, i1 + 1)]     # vão + corda de volta (implícita)
    if _sliver_is_smooth(ring, gm, thr, ppmm):
        out.append(["chord", i0, i1])
        return
    arclen = float(sum(seglen[j % n] for j in range(i0, i1)))
    if arclen < HUMBLE_MIN_GAP_MM or i1 - i0 < 4 or depth > 12:
        out.append(["keep", i0, i1])                 # regra 3: honestidade > palpite
        return
    acc, m = 0.0, i0 + (i1 - i0) // 2                # divide no MEIO do arco
    for j in range(i0, i1):
        acc += seglen[j % n]
        if acc >= arclen / 2:
            m = j + 1
            break
    m = min(max(m, i0 + 2), i1 - 2)
    _humble_gap(c, seglen, gm, thr, ppmm, i0, m, out, depth + 1)
    _humble_gap(c, seglen, gm, thr, ppmm, m, i1, out, depth + 1)


def _humble_merge(c, gm, thr, ppmm, segs):
    """Passada 2b: tenta derrubar cada VÉRTICE DE EMENDA entre cordas adjacentes da
    subdivisão — se o triângulo (a, emenda, b) entre as duas cordas e a corda fundida
    for liso, funde (remove a 'tenda' que a subdivisão deixa no ápice do halo)."""
    n = len(c)
    changed = True
    while changed:
        changed = False
        k = 0
        while k + 1 < len(segs):
            a, b = segs[k], segs[k + 1]
            if (a[0] == "chord" and b[0] == "chord" and a[2] == b[1]
                    and _sliver_is_smooth([c[a[1] % n], c[a[2] % n], c[b[2] % n]],
                                          gm, thr, ppmm)):
                segs[k] = ["chord", a[1], b[2]]
                del segs[k + 1]
                changed = True
            else:
                k += 1
    return segs


def humble_rewrite(mask, gray, ppmm, mode="auto", merge=True):
    """Contorno HUMILDE (v0.12): quando a borda da máscara não tem apoio visual na
    foto (fração firme < HUMBLE_MIN_FIRM_FRAC no modo `auto`, ou sempre com `on`),
    troca o CHUTE da segmentação nos vãos incertos por CORDAS RETAS entre os trechos
    firmes vizinhos — halo de penumbra some, concavidade real fecha (ambos seguros
    p/ um pocket que deve CONTER a peça) — e FLAGRA o que ficou sem resposta.

    Devolve `(mask2, report)`: `mask2` é a máscara reescrita (ou a PRÓPRIA `mask`
    quando nada muda) e `report` = {firm_frac, active, chords [((x0,y0),(x1,y1)) px],
    flags [((cx,cy) mm frame da foto, extensão mm)], flag_runs_px [ndarray Nx2 p/ o
    overlay], note}. Pura (não faz I/O) — testável com fixtures sintéticas."""
    report = {"firm_frac": 1.0, "active": False, "chords": [], "flags": [],
              "flag_runs_px": [], "note": None}
    res = _humble_classify(mask, gray, ppmm)
    if res is None:
        return mask, report
    c, firm, seglen, gm, thr, firm_frac = res
    report["firm_frac"] = firm_frac
    if mode != "on" and firm_frac >= HUMBLE_MIN_FIRM_FRAC:
        return mask, report                          # gatilho auto não dispara
    report["active"] = True
    if not firm.any():
        report["note"] = ("no stretch of the edge has visual support — no anchors for "
                          "chords; original outline kept")
        return mask, report
    if firm.all():
        return mask, report                          # nada a reescrever
    n = len(c)
    runs = sorted(_cyclic_true_runs(firm))
    gaps = []                                        # [((s,e) firme, [segmentos do vão])]
    for k, (s, e) in enumerate(runs):
        s2 = runs[(k + 1) % len(runs)][0]
        i0 = e - 1                                   # último ponto firme deste run
        i1 = s2 if s2 > i0 % n else s2 + n           # primeiro firme do próximo
        while i1 <= i0:
            i1 += n
        segs = []
        _humble_gap(c, seglen, gm, thr, ppmm, i0, i1, segs)
        if merge:
            _humble_merge(c, gm, thr, ppmm, segs)
        gaps.append(((s, e), segs))
    poly, chords, flags, flag_runs = [], [], [], []
    step_px = max(1.0, HUMBLE_CHORD_STEP_MM * ppmm)
    for (s, e), segs in gaps:
        poly.extend(c[j % n] for j in range(s, e))   # trecho firme: mantém como está
        for si, (kind, i0, i1) in enumerate(segs):
            p0, p1 = c[i0 % n].astype(float), c[i1 % n].astype(float)
            if kind == "chord":
                m = max(1, int(round(math.hypot(*(p1 - p0)) / step_px)))
                poly.extend(p0 + (p1 - p0) * (t / m) for t in range(1, m))
                chords.append((tuple(int(v) for v in c[i0 % n]),
                               tuple(int(v) for v in c[i1 % n])))
            else:                                    # keep: borda original + flag
                run = [c[j % n] for j in range(i0 + 1, i1)]
                poly.extend(run)
                arclen = float(sum(seglen[j % n] for j in range(i0, i1)))
                mid = c[(i0 + (i1 - i0) // 2) % n]
                flags.append(((float(mid[0]) / ppmm, float(mid[1]) / ppmm), arclen))
                flag_runs.append(np.asarray([c[j % n] for j in range(i0, i1 + 1)],
                                            np.int32))
            if si < len(segs) - 1:                   # emenda interna do vão
                poly.append(c[i1 % n])
    report.update(chords=chords, flags=flags, flag_runs_px=flag_runs)
    if not chords:
        return mask, report                          # só keeps = máscara original intacta
    mask2 = np.zeros_like(mask)
    cv2.fillPoly(mask2, [np.asarray(np.rint(np.asarray(poly, float)), np.int32)], 255)
    return mask2, report
