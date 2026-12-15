#!/usr/bin/env python3
# =============================================================================
# segment_photo.py — estágio 2 (modo FOTO): luz + segmentação da peça
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.3): normalize_illumination (campo
# de luz por closing → divisão hue-preserving) e segment_tool (objeto sobre o
# miolo branco: croma/matiz/escuro, histerese de sombra 'remove' e subtrator
# de sombra por textura + watershed 'texture'). Mudanças da cópia: mensagens
# em inglês (D3).
# =============================================================================

import os

import cv2
import numpy as np

from ptoo.imageio import write_image
from ptoo.rectify import PX_PER_MM, GridDetectionError

SEG_SAT_MARGIN = 45        # saturação ACIMA do fundo (branco) → pixel colorido = objeto
SEG_VAL_FRAC = 0.30        # DEFAULT do corte escuro (flag --val-frac): brilho ABAIXO de
                           # SEG_VAL_FRAC × fundo → pixel escuro = objeto. 0.30 (não 0.5): exclui
                           # a SOMBRA DE CONTATO (faixa fofa V≈90-130 na base da peça) mantendo o
                           # corpo preto real (V≈30-50) — sem ela o teste de escuro abocanhava a
                           # sombra e serrilhava a base. SUBA (~0.7-0.8) p/ capturar CORPOS
                           # CINZA-NEUTROS de baixo contraste (V≈0.6-0.7·fundo, sem croma p/ os
                           # outros predicados); aí pareie com --mask-smooth-mm e atente que a
                           # sombra de contato pode vazar. Ver o histórico da v1 (v0.5, tag v1-final).
SEG_VAL_WEAK_FRAC = 0.65   # corte FRACO da histerese de borda (--shadow): V abaixo disto (não é
                           # papel claro) E com croma continua sendo objeto. Cresce a borda
                           # arredondada (bisel preto no topo, toe laranja no fundo) pela rampa até
                           # parar, recuperando a borda real que o corte único deixava comida/serrilhada.
SEG_WEAK_SAT_MIN = 35      # piso de SATURAÇÃO do corte fraco da histerese: o plástico real (tanto o
                           # bisel preto do topo quanto o toe laranja do fundo) tem CROMA (S≈40-85); a
                           # SOMBRA DE CONTATO é cinza DESATURADA (S≈25). Exigir S ≥ isto faz a histerese
                           # crescer pela borda dos DOIS lados (recupera a borda real) SEM inundar a
                           # sombra cinza da base — que só deixaria o pocket frouxo. Separa os dois.
SEG_SHADOW_GROW_MM = 3.0   # alcance MÁX. do crescimento da histerese a partir dos núcleos (preto+colorido).
                           # Limitado (dilatação geodésica) p/ cobrir a RAMPA da borda; com o piso
                           # de saturação (SEG_WEAK_SAT_MIN) o crescimento é AUTO-LIMITADO — para no
                           # papel claro e não entra na sombra cinza, então 3 mm cobre a borda dos dois
                           # lados sem risco de inflar (medido: topo +2.6 mm preto, fundo +0.4 mm toe).
SEG_TEX_WIN = 9            # janela (px) do DESVIO-PADRÃO local de V que mede TEXTURA no modo
                           # `--shadow texture` (a peça é texturizada; sombra/papel são lisos).
SEG_TEX_GAIN = 6.0         # escala do mapa de textura (std→0..255) antes do Otsu; só normaliza
                           # o histograma p/ o limiar adaptativo, não muda a separação.
SEG_TEX_BG_FRAC = 0.93     # o Otsu do limiar de textura roda SÓ sobre o que não é papel claro
                           # (V < frac·fundo), p/ o histograma não ser dominado pelo oceano liso.
SEG_TEX_BODY_FRAC = 0.80   # corte de VALOR do corpo no modo textura: V ≤ frac·fundo = candidato a
                           # corpo (cinza-neutro escuro, INCLUSIVE o liso que a textura perderia).
SEG_TEX_LIGHT_FRAC = 0.70  # a sombra PROJETADA é LISA e mais clara que isto·fundo (~0.8-0.9): o
                           # recorte tira do corpo só o que é (liso E mais claro) → rejeita a sombra
                           # sem comer o corpo escuro. (Sombra de CONTATO é escura → fora deste termo;
                           # pendência da v0.5, ver o histórico da v1, tag v1-final.)
SEG_WS_ERODE_MM = 2.0      # erosão da máscara p/ virar marcador FG do watershed de refino de borda:
                           # o miolo é peça certa; a casca de ±band vira zona incerta onde a fronteira
                           # é re-decidida pelo GRADIENTE (a borda física é degrau; a sombra é rampa).
SEG_WS_BAND_MM = 3.0       # dilatação da máscara: fora disto = fundo certo (marcador BG).
SEG_WS_FG_VAL_FRAC = 0.50  # tira do marcador FG o que é LISO e mais claro que isto·fundo — a UMBRA
                           # (sombra escura, V≈0.55-0.70·fundo) que o recorte por brilho deixa passar;
                           # ela fica na zona incerta e o watershed a devolve ao fundo (a inundação
                           # do papel entra pela rampa suave; a da peça esbarra no degrau da borda).
ILLUM_SCALE = 0.125        # escala reduzida p/ estimar o campo de luz (só velocidade)
ILLUM_KERNEL_FRAC = 0.9    # kernel do closing ≈ fração do maior lado; DEVE cobrir o objeto
ILLUM_MAX_GAIN = 3.0       # teto do ganho da divisão (não amplifica ruído/JPEG nas zonas escuras)
SEG_HUE_MARGIN = 25        # |matiz − matiz_do_fundo| (unid. OpenCV, ½°) acima disto = pixel cromático
SEG_HUE_SAT_MIN = 60       # saturação mínima p/ aceitar um pixel SÓ pelo matiz (acima do ruído do fundo).
                           # Recupera a BORDA LARANJA arredondada com brilho (highlight) que baixa a
                           # saturação abaixo do corte de `colored` mas continua com matiz quente,
                           # bem longe do fundo azulado — sem isso o realce virava uma "mossa".


def normalize_illumination(img, scale=ILLUM_SCALE, kernel_frac=ILLUM_KERNEL_FRAC,
                           max_gain=ILLUM_MAX_GAIN, debug_dir=None):
    """Estágio 1b (tratamento de luz / remoção de sombra) — entre rectify e segment.
    A sombra é um ESCURECIMENTO SUAVE e multiplicativo do papel branco. Estima-se o
    campo de luz L(x,y) por um CLOSING em escala-cinza com kernel MAIOR que o objeto
    (ele "pinta" a peça escura com o branco ao redor, sobrando só a iluminação),
    seguido de um borrão gaussiano; depois divide-se a imagem por L. O ganho é
    HUE-PRESERVING (mesmo fator nos 3 canais BGR) → o fundo branco fica uniforme e o
    halo de sombra é atenuado SEM mudar a cor da peça. Feito em escala reduzida
    (`scale`) por velocidade e reampliado. NÃO remove a sombra de CONTATO (faixa
    escura justo na base da peça, que é local e fica dentro da estimativa de L) —
    essa é tratada na segmentação (limiar de escuro)."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ks = max(3, int(max(small.shape) * kernel_frac)) | 1
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks))
    L = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kern)     # remove o objeto escuro
    L = cv2.GaussianBlur(L, (0, 0), sigmaX=ks / 4.0)       # suaviza → campo de luz
    L = cv2.resize(L, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    L = np.maximum(L, 1.0)
    target = float(np.median(L))
    gain = np.clip(target / L, 0.0, max_gain)
    out = np.clip(img.astype(np.float32) * gain[:, :, None], 0.0, 255.0).astype(np.uint8)
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "01b_illumination.png"), L.astype(np.uint8))
        write_image(os.path.join(debug_dir, "01b_flat.png"), out)
    return out


def _refine_edge_watershed(img, mask, Vd, smooth, bg_v):
    """Refino de borda do modo texture: re-decide a fronteira da máscara pelo GRADIENTE
    via watershed com marcadores. Motivo: o recorte de sombra por brilho (liso E mais
    claro que LIGHT·fundo) deixa passar a UMBRA — lisa mas ESCURA — que infla a silhueta
    (~4-5 mm medidos na trena cinza). O cue que separa de verdade é a nitidez: a borda
    física peça↔fundo é um DEGRAU de V; sombra→papel é RAMPA suave. Soltando a casca da
    máscara como zona incerta, a inundação do fundo atravessa a rampa e a da peça esbarra
    no degrau — a fronteira assenta na borda real. Marcadores: FG = miolo erodido MENOS o
    liso-e-meio-claro (umbra provável, SEG_WS_FG_VAL_FRAC); BG = fora da máscara dilatada."""
    def kell(mm):
        d = max(3, int(round(mm * PX_PER_MM)) | 1)
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))
    sure_fg = cv2.erode(mask, kell(SEG_WS_ERODE_MM))
    sure_fg[smooth & (Vd > SEG_WS_FG_VAL_FRAC * bg_v)] = 0
    if not sure_fg.any():
        return mask                                  # sem marcador FG → não refina
    markers = np.zeros(mask.shape, np.int32)
    markers[cv2.dilate(mask, kell(SEG_WS_BAND_MM)) == 0] = 1     # fundo certo
    markers[sure_fg > 0] = 2                                     # peça certa
    cv2.watershed(img, markers)
    return np.where(markers == 2, 255, 0).astype(np.uint8)


def _bg_frame_median(chan):
    """Mediana do canal na MOLDURA da borda (3% do menor lado) do canvas retificado.
    O miolo da base é branco conhecido e o que interessa está centrado, então a
    moldura é fundo puro — é o modelo de "papel" que auto-adapta ao balanço de
    branco, à luz da foto e à exposição do scanner. Fonte única de `segment_tool`
    (que amostra H/S/V) e de `segment_trace` (só V)."""
    hh, ww = chan.shape
    b = max(2, int(round(0.03 * min(hh, ww))))
    frame = np.ones((hh, ww), bool)
    frame[b:-b, b:-b] = False
    return float(np.median(chan[frame]))


def segment_tool(img, deshadow=False, val_frac=SEG_VAL_FRAC, debug_dir=None):
    """Estágio 2: máscara da ferramenta sobre o miolo BRANCO da base. O fundo é
    branco conhecido e o objeto está centrado, então a MOLDURA da borda do canvas é
    fundo puro — amostrada p/ modelar o branco (auto-adapta ao balanço de branco e à
    iluminação). Um pixel é OBJETO se for COLORIDO (saturação bem acima do fundo —
    a borda laranja) OU ESCURO (brilho bem abaixo do fundo — a moldura preta); a
    SOMBRA suave é dessaturada e só um pouco mais escura, então fica no fundo. Depois:
    morfologia (abre respingos, fecha vãos), maior componente conectado e preenche
    buracos internos (display, texto) p/ um contorno cheio.

    `deshadow` ∈ {False/"off", True/"remove", "texture"} (True = "remove", compat. retro):

    - **"remove"** liga a HISTERESE de borda por CROMA: a borda arredondada que vira p/ a base
      cai no VÃO entre `colored` e `dark` (o corte único a come e serrilha) dos DOIS lados — o
      BISEL PRETO no topo (escurece, mas com croma) e o TOE LARANJA no fundo (dessatura, mas
      com croma). A histerese cresce os DOIS núcleos (preto `dark` + colorido `colored`) pelos
      pixels "fracos" — não-claros (≤ SEG_VAL_WEAK_FRAC·fundo) E COM CROMA (S ≥ SEG_WEAK_SAT_MIN)
      — recuperando a borda real e PARANDO na sombra de contato CINZA desaturada da base.
    - **"texture"** (v0.5, p/ corpo CINZA-NEUTRO sem croma): VALOR pega o corpo escuro inteiro e a
      TEXTURA (std local de V, limiar Otsu adaptativo) RECORTA do corpo as regiões LISAS-E-mais-
      CLARAS = sombra PROJETADA. Ver o histórico da v1 (v0.5, tag v1-final).

    Só roda no modo FOTO: com `--traced` a geometria vem do `segment_trace`, e nenhum
    predicado daqui é consultado."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H = hsv[:, :, 0].astype(np.int16)
    S = hsv[:, :, 1].astype(np.int16)
    V = hsv[:, :, 2].astype(np.int16)
    hh, ww = V.shape
    bg_h, bg_s, bg_v = (_bg_frame_median(c) for c in (H, S, V))
    dh = np.abs(H - bg_h)
    dh = np.minimum(dh, 180 - dh)                 # distância CIRCULAR de matiz (0..90)
    colored = S >= bg_s + SEG_SAT_MARGIN          # laranja/colorido saturado
    chromatic = (dh >= SEG_HUE_MARGIN) & (S >= SEG_HUE_SAT_MIN)  # matiz quente ≠ fundo (borda c/ realce)
    dark = V <= val_frac * bg_v                   # núcleo escuro (default 0.30; --val-frac sobe p/ cinza)
    # deshadow ∈ {False/"off", True/"remove", "texture"}. True = "remove" (compat. retro dos testes).
    mode = "remove" if deshadow is True else (deshadow or "off")
    if mode == "texture":
        # VALOR-primário + TEXTURA-subtratora-de-sombra (v0.5; corpos CINZA-NEUTROS, sem croma).
        # O valor pega o corpo escuro INTEIRO (inclusive o liso, que a textura sozinha perde); a
        # TEXTURA (std local de V) então RECORTA do corpo as regiões que são ao mesmo tempo LISAS
        # (textura < limiar Otsu ADAPTATIVO da própria foto) E mais CLARAS (V > LIGHT·fundo) — i.e.
        # a SOMBRA PROJETADA, que tem o mesmo brilho do corpo mas é lisa. Inverte o papel da textura:
        # de crescedor/localizador p/ SUBTRATOR de sombra. Ver o histórico da v1 (v0.5, tag v1-final).
        Vd = cv2.bilateralFilter(V.astype(np.uint8), 7, 40, 7).astype(np.float32)  # denoise preserva borda
        win = (SEG_TEX_WIN, SEG_TEX_WIN)
        mu = cv2.boxFilter(Vd, -1, win)
        mu2 = cv2.boxFilter(Vd * Vd, -1, win)
        tex = np.sqrt(np.maximum(mu2 - mu * mu, 0.0))            # desvio-padrão local de V
        tex_u = np.clip(tex * SEG_TEX_GAIN, 0, 255).astype(np.uint8)
        not_bg = Vd < SEG_TEX_BG_FRAC * bg_v
        if int(np.count_nonzero(not_bg)) >= 50:
            th, _ = cv2.threshold(tex_u[not_bg], 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        else:
            th = 0.0                                             # nada p/ separar → não recorta
        body_val = Vd < SEG_TEX_BODY_FRAC * bg_v
        shadow_like = (tex_u < th) & (Vd > SEG_TEX_LIGHT_FRAC * bg_v)   # liso E mais claro = sombra
        # O recorte vale p/ TODO o candidato (valor OU croma), não só o valor: em fundo de papel
        # CROMÁTICO (lavanda saturada) a sombra projetada também fica cromática → sem subtrair do
        # `colored|chromatic` ela voltaria por essa porta. A textura é o único cue que a separa.
        cand = body_val | colored | chromatic
        tool = (cand & ~shadow_like).astype(np.uint8) * 255
        # guarda os cues p/ o refino por watershed no fim (borda física por gradiente)
        ws_cues = (Vd, tex_u < th)
    else:
        if mode == "remove":
            # Histerese (estilo Canny) p/ recuperar a BORDA arredondada do objeto, dos DOIS
            # lados, com o MESMO separador físico (croma). A borda vira p/ a base e cai no VÃO
            # entre `colored` e `dark`, então o corte único a perde e serrilha:
            #   • TOPO  — BISEL PRETO: escurece (V cai) mas mantém croma → semeado por `dark`.
            #   • FUNDO — TOE LARANJA: dessatura (S cai p/ ~40) e escurece um pouco → o corte
            #             `colored` (S alto) o larga; semeado por `colored`.
            # Os dois NÚCLEOS (preto + colorido) crescem pelos pixels "fracos" — não-claros
            # (V ≤ WEAK·fundo, exclui o papel) E COM CROMA (S ≥ SAT_MIN) — por ALCANCE LIMITADO
            # (dilatação geodésica). O piso de saturação é o que separa o PLÁSTICO (croma → entra,
            # recupera a borda real) da SOMBRA DE CONTATO cinza desaturada (S≈25 → barrada): o
            # crescimento para exatamente na sombra. Sem ele inundaria o anel de sombra e deixaria
            # o pocket frouxo (medido: base inflava +2 mm; topo recupera ~2.6 mm de preto real).
            weak = ((V <= SEG_VAL_WEAK_FRAC * bg_v) & (S >= SEG_WEAK_SAT_MIN)).astype(np.uint8) * 255
            core = ((dark | colored).astype(np.uint8) * 255)    # núcleo: preto (topo) E colorido (fundo)
            seed = cv2.bitwise_and(core, weak)
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            for _ in range(max(1, int(round(SEG_SHADOW_GROW_MM * PX_PER_MM)))):
                seed = cv2.bitwise_and(cv2.dilate(seed, k), weak)   # cresce 1px, contido em weak
            dark = dark | (seed > 0)                            # une a borda recuperada ao núcleo
        tool = (colored | chromatic | dark).astype(np.uint8) * 255

    # Abertura remove respingos finos; fechamento tapa vãos internos do corpo.
    tool = cv2.morphologyEx(tool, cv2.MORPH_OPEN,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    tool = cv2.morphologyEx(tool, cv2.MORPH_CLOSE,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))

    n, labels, stats, _ = cv2.connectedComponentsWithStats(tool, connectivity=8)
    if n <= 1:
        raise GridDetectionError("no object segmented on the white center of the base")
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    mask = np.where(labels == biggest, 255, 0).astype(np.uint8)
    # Preenche buracos internos (display, texto gravado, reflexos) → contorno cheio.
    ff = mask.copy()
    cv2.floodFill(ff, np.zeros((hh + 2, ww + 2), np.uint8), (0, 0), 255)
    mask = cv2.bitwise_or(mask, cv2.bitwise_not(ff))

    if mode == "texture":
        # Refino de borda por gradiente (watershed): expulsa a UMBRA que o recorte por
        # brilho não pega e assenta a fronteira no degrau físico da peça.
        mask = _refine_edge_watershed(img, mask, ws_cues[0], ws_cues[1], bg_v)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        if n > 1:                       # re-limpa: watershed pode soltar farelos
            biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            mask = np.where(labels == biggest, 255, 0).astype(np.uint8)
            ff = mask.copy()
            cv2.floodFill(ff, np.zeros((hh + 2, ww + 2), np.uint8), (0, 0), 255)
            mask = cv2.bitwise_or(mask, cv2.bitwise_not(ff))

    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "02_mask.png"), mask)
    return mask
