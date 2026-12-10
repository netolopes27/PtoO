#!/usr/bin/env python3
# =============================================================================
# segment_trace.py — estágio 2 (modo TRAÇO): miolo cercado pela tinta
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.3): a entrada é o SCAN da base com a
# peça contornada a caneta (ortográfico, sem sombra nem paralaxe); a silhueta é
# a maior região que a faixa de tinta fecha. Mudanças da cópia: avisos
# estruturados (diag) e mensagens em inglês (D3).
# =============================================================================

import os

import cv2
import numpy as np

from ptoo import diag
from ptoo.imageio import write_image
from ptoo.maskops import regularize_silhouette
from ptoo.rectify import PX_PER_MM, GridDetectionError
from ptoo.segment_photo import _bg_frame_median

TRACE_INK_FRAC = 0.60       # traço soberano (--traced): TINTA = V ≤ frac × fundo do scan. O teto é o
                            # que separa a caneta das GUIAS IMPRESSAS do base.svg (#cccccc ≈ 0,80×fundo,
                            # anel de nadir e cruz): se elas entrassem como tinta, o anel fecharia uma
                            # região MAIOR que a peça e viraria a saída. Medido no thermpro traçado: o
                            # miolo é o mesmo de 0,40 a 0,75 (a tinta fica em V≈3, o papel em 255).
TRACE_SEAL_MM = 0.5         # --traced: raio do closing que SELA falhas do traço (a caneta levantou)
                            # antes de procurar a região fechada — sem ele um vão de 1 px vaza o miolo
                            # inteiro. É DESFEITO depois por dilatação geodésica dentro da tinta
                            # original, senão o selo comeria este raio da borda entregue.
TRACE_SMOOTH_MM = 0.5       # --traced: raio da LIMPEZA da borda do miolo (regularização do campo de
                            # distância com sinal, isotrópica). O traço é hachurado e repassado: um
                            # risco que escapou p/ dentro MORDE o miolo (encolhe o pocket bem onde a
                            # peça precisa caber) e um trecho onde nenhum risco encostou o deixa
                            # VAZAR p/ fora. Os dois são ruído de mão, não geometria — e a união
                            # crua da tinta guarda os dois. Medido no thermpro traçado: a tremida
                            # (perímetro excedente sobre o próprio low-pass) cai de 4,03% p/ 1,82%,
                            # ABAIXO dos 2,34% da silhueta segmentada da foto, movendo a borda no
                            # máximo 0,38 mm e a bbox 0,25 mm. Raios maiores não compram tremida
                            # (1,6% a partir de 1 mm) e custam envelope. 0 = entrega a tinta crua.
TRACE_MIN_AREA_MM2 = 100.0  # --traced: piso de área do miolo. Abaixo disto o que se fechou é laço de
                            # impureza (um rabisco que se cruzou), não a peça → erro com diagnóstico
                            # em vez de entregar um contorno de 2 cm² calado.
TRACE_AMBIG_FRAC = 0.20     # --traced: se a SEGUNDA maior região fechada passa disto da maior, o traço
                            # é ambíguo (duas peças na folha? traço duplo?) — avisa e segue com a maior.


# --- traço soberano (--traced): scan da base com a peça contornada a caneta ----
# Protocolo: apoiar a peça na base impressa, contornar a caneta, retirá-la e
# ESCANEAR a folha INTEIRA (sem os marcadores ArUco não há homografia). O scan é
# ortográfico por construção (sem paralaxe da altura) e não tem sombra — as duas
# fontes de erro que nenhuma base corrige na foto. Desde a v0.22 o scan é a
# ENTRADA do pipeline, não um segundo arquivo: não há foto a alinhar a ele. O que o scan mostra NÃO é a peça: é uma FAIXA de riscos
# que a cerca, hachurada e repassada, com rabiscos soltos por fora. A silhueta é
# o MIOLO que a faixa fecha — só o lado de DENTRO do traço é a borda real, e ele
# vem de graça sem depender da largura nem da regularidade dos riscos.
def segment_trace(img, ppmm=PX_PER_MM, smooth_mm=TRACE_SMOOTH_MM, debug_dir=None):
    """Silhueta a partir do SCAN retificado do traço a caneta: maior região fechada
    pela tinta. Em cinco passos:
    1. TINTA = V ≤ TRACE_INK_FRAC × fundo (moldura da borda, `_bg_frame_median`) — o
       teto deixa as guias impressas do base.svg (#cccccc) fora, senão o anel de
       nadir fecharia uma região maior que a peça e venceria.
    2. SELA falhas do traço com um closing de TRACE_SEAL_MM (um vão de 1 px vazaria
       o miolo inteiro) e inunda a partir da borda: o que sobra é o que a tinta cerca.
    3. Maior região fechada; abaixo de TRACE_MIN_AREA_MM2 não é peça, é laço de
       impureza → erro com diagnóstico. Segunda região grande demais → aviso.
    4. DESFAZ a selagem por dilatação geodésica dentro da tinta ORIGINAL, senão o
       closing entregaria a borda encolhida do seu próprio raio.
    5. LIMPA a borda (`smooth_mm`, regularização isotrópica do campo de distância com
       sinal). A união crua da tinta guarda os dois erros de mão do traço hachurado:
       o risco que escapou p/ DENTRO (morde o miolo — encolhe o pocket bem onde a peça
       precisa caber) e o trecho onde nenhum risco encostou (o miolo VAZA p/ fora).
       Nenhum dos dois é geometria da peça, e ambos sobrevivem ao `--smooth-mm` lá na
       frente porque o ajuste ancorado ancora justamente nos extremos. `smooth_mm = 0`
       entrega a tinta crua. Ver TRACE_SMOOTH_MM p/ os números medidos.
    Devolve a máscara 0/255 no mesmo canvas métrico da foto."""
    V = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 2].astype(np.int16)
    ink = (V <= TRACE_INK_FRAC * _bg_frame_median(V)).astype(np.uint8) * 255
    r = max(1, int(round(TRACE_SEAL_MM * ppmm)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    free = cv2.bitwise_not(cv2.morphologyEx(ink, cv2.MORPH_CLOSE, k))
    # Moldura de 1 px LIVRE antes de inundar: garante uma semente fora da tinta
    # mesmo que o traço encoste no canto do canvas (o (0,0) cru poderia ser tinta).
    free = cv2.copyMakeBorder(free, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=255)
    cv2.floodFill(free, np.zeros((free.shape[0] + 2, free.shape[1] + 2), np.uint8),
                  (0, 0), 0)                      # zera o que é alcançável de FORA
    enclosed = free[1:-1, 1:-1]                   # sobra: o que a tinta cerca
    n, labels, stats, _ = cv2.connectedComponentsWithStats(enclosed, connectivity=8)
    if n <= 1:
        raise GridDetectionError(
            "trace: no region is enclosed by the pen line — the outline has a gap (the "
            "pen lifted) or the scanned sheet is not the traced one")
    order = sorted(range(1, n), key=lambda i: -stats[i, cv2.CC_STAT_AREA])
    area_mm2 = stats[order[0], cv2.CC_STAT_AREA] / (ppmm * ppmm)
    if area_mm2 < TRACE_MIN_AREA_MM2:
        raise GridDetectionError(
            f"trace: the largest enclosed region is only {area_mm2:.1f} mm² (minimum "
            f"{TRACE_MIN_AREA_MM2:.0f}) — that is a stray loop, not the part; "
            "check that the outline is closed")
    if len(order) > 1:
        second = stats[order[1], cv2.CC_STAT_AREA] / (ppmm * ppmm)
        if second > TRACE_AMBIG_FRAC * area_mm2:
            diag.warn("trace_ambiguous",
                      f"Trace: a second enclosed region of {second:.1f} mm² was found "
                      f"(the largest is {area_mm2:.1f} mm²) — ambiguous trace; using the largest.",
                      second_mm2=round(second, 1), largest_mm2=round(area_mm2, 1))
    region = np.where(labels == order[0], 255, 0).astype(np.uint8)
    # Desfaz o selo: cresce de volta APENAS onde não há tinta original (geodésica),
    # Sem isto a borda sai TRACE_SEAL_MM p/ dentro.
    not_ink = cv2.bitwise_not(ink)
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    for _ in range(r):
        region = cv2.bitwise_and(cv2.dilate(region, k3), not_ink)
    # Preenche buracos internos (marca impressa que caiu sob a peça, respingo de
    # tinta): o contorno externo os ignoraria, mas --symmetry e --mask-smooth-mm
    # trabalham no campo de distância e um furo afunda o sinal ali. Mesmo idioma
    # do fecho de buracos do `segment_tool`.
    ff = region.copy()
    cv2.floodFill(ff, np.zeros((region.shape[0] + 2, region.shape[1] + 2), np.uint8),
                  (0, 0), 255)
    region = cv2.bitwise_or(region, cv2.bitwise_not(ff))
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "02d_trace_ink.png"), ink)
        write_image(os.path.join(debug_dir, "02d2_trace_region.png"), region)
    if smooth_mm and smooth_mm > 0:
        # Sem aviso de saliência removida: quem está sendo removido aqui é a tremida
        # da mão, o alvo declarado — e o texto do aviso fala de `--mask-smooth-mm`,
        # que é outra flag, rodando mais tarde e sobre esta máscara já limpa.
        region = regularize_silhouette(region, smooth_mm, ppmm=ppmm, warn_removed=False)
        if debug_dir:
            write_image(os.path.join(debug_dir, "02d3_trace_clean.png"), region)
    return region
