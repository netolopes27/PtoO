#!/usr/bin/env python3
# =============================================================================
# test_segment.py — segmentação da foto e do traço
# -----------------------------------------------------------------------------
# Portado de test_photo_to_outline.py da v1 (método a método, por script):
# `P.x` virou o módulo da v2 que define `x`. Métodos que dependem do pipeline
# (generate_outline, polygon_to_svg, cache do fit) entram com a F1.7.
# =============================================================================

import contextlib  # noqa: F401
import io  # noqa: F401
import math  # noqa: F401
import os  # noqa: F401
import unittest

import numpy as np  # noqa: F401

from ptoo import constraints as K  # noqa: F401
from ptoo import contour as C  # noqa: F401
from ptoo import geom as G  # noqa: F401
from ptoo import imageio as IO  # noqa: F401
from ptoo import maskops as M  # noqa: F401
from ptoo import rectify as R  # noqa: F401
from ptoo import segment_photo as SP  # noqa: F401
from ptoo import segment_trace as ST  # noqa: F401
from ptoo import svg as SV  # noqa: F401
from ptoo import target as CT  # noqa: F401
from ptoo.fit import anchored as F  # noqa: F401
from ptoo.fit import anchors as FA  # noqa: F401
from ptoo.fit import contained as FC  # noqa: F401
from ptoo.fit import primitives as FP  # noqa: F401
from ptoo.fit import shapes as FS  # noqa: F401
from ptoo.fit import symmetry as FY  # noqa: F401
from tests.scenes import aruco_scene as _aruco_scene  # noqa: F401
from tests.shapes import rectangle, regular_polygon  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THERMPRO_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro.jpg")
THERMPRO_TRACED_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro_traced.jpg")


def rounded_rect(w, h, r, n=60):
    """Retângulo arredondado (forma típica de um gadget: thermpro, controle, etc.) —
    cantos em arco, p/ exercitar o POCKET de encaixe por quadrante."""
    pts = []
    corners = [(w / 2 - r, h / 2 - r, 0.0), (-(w / 2 - r), h / 2 - r, math.pi / 2),
               (-(w / 2 - r), -(h / 2 - r), math.pi), (w / 2 - r, -(h / 2 - r), 3 * math.pi / 2)]
    for cx, cy, a0 in corners:
        for s in range(n):
            a = a0 + (math.pi / 2) * s / n
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _shadow_scene():
    """Canvas retificado sintético p/ exercitar a histerese de `segment_tool`. Fundo
    branco; objeto central com (de cima p/ baixo): um BISEL escuro-mas-cromático
    (S=40) que o corte único NÃO pega, um NÚCLEO preto (semente da histerese) e,
    embaixo, uma faixa de SOMBRA DE CONTATO escura-mas-CINZA (S=20). A histerese com
    piso de saturação deve crescer p/ o bisel (topo) e NÃO p/ a sombra (base)."""
    import cv2
    H, W = 480, 400
    hsv = np.zeros((H, W, 3), np.uint8)
    hsv[:, :, 0] = 15                              # matiz único (perto do fundo → não cromático)
    hsv[:, :, 2] = 235                             # fundo branco (V alto, S=0)
    x0, x1 = 150, 250
    bands = {"bevel": (100, 116, 40, 110),         # (r0, r1, S, V) — cromático fraco: cresce
             "core":  (116, 300, 40, 40),          # núcleo escuro: semente (V ≤ 0.30·fundo)
             "shadow": (300, 316, 20, 110)}        # cinza fraco: sombra de contato → barrada
    for r0, r1, s, v in bands.values():
        hsv[r0:r1, x0:x1, 1] = s
        hsv[r0:r1, x0:x1, 2] = v
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), bands


def _rim_scene():
    """Espelho cromático da cena do bisel: a borda do fundo NÃO é preta, é a borda
    LARANJA arredondada. Ao virar p/ a mesa ela DESSATURA e escurece (S cai), caindo
    no VÃO entre `colored` e `dark` — o corte único a perde, igual o bisel preto no
    topo. De cima p/ baixo: um CORPO colorido (S=120, semente cromática), um TOE
    laranja-fraco (S=40: ≥ piso 35 mas < corte de `colored` → só a histerese pega) e,
    embaixo, a SOMBRA DE CONTATO cinza (S=20 < piso). A mesma histerese com piso de
    saturação deve crescer p/ o TOE (recupera a borda real) e parar na SOMBRA."""
    import cv2
    H, W = 480, 400
    hsv = np.zeros((H, W, 3), np.uint8)
    hsv[:, :, 0] = 15
    hsv[:, :, 2] = 235                              # fundo branco (V alto, S=0)
    x0, x1 = 150, 250
    bands = {"body":   (100, 300, 120, 120),       # (r0, r1, S, V) — colorido: semente
             "toe":    (300, 316, 40, 110),        # laranja dessaturado: cresce (recupera)
             "shadow": (316, 340, 20, 110)}        # cinza: sombra de contato → barrada
    for r0, r1, s, v in bands.values():
        hsv[r0:r1, x0:x1, 1] = s
        hsv[r0:r1, x0:x1, 2] = v
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), bands


def _texture_shadow_scene():
    """Fundo branco (V=200). CORPO cinza-neutro ESCURO e TEXTURADO (colunas
    alternadas 60/140 → desvio-padrão local alto) encostado, à direita, numa
    SOMBRA projetada cinza-neutra LISA e mais clara (V=150, sem textura). Os dois
    caem sob o corte de valor (V < 0.80·fundo = 160) — então o valor sozinho UNE
    corpo+sombra. Só a textura separa: o corpo acende, a sombra lisa é recortada."""
    import cv2
    H, W = 480, 440
    hsv = np.zeros((H, W, 3), np.uint8)
    hsv[:, :, 0] = 15
    hsv[:, :, 1] = 0
    hsv[:, :, 2] = 200                                  # fundo branco neutro
    # corpo texturado (colunas de 3 px alternando 60/140; amplitude > sigmaColor do
    # bilateral → a textura sobrevive ao denoise)
    for c in range(120, 220):
        hsv[100:300, c, 2] = 60 if (c // 3) % 2 == 0 else 140
    hsv[100:300, 220:320, 2] = 150                      # sombra projetada LISA, mais clara
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


class TestRectifyAruco(unittest.TestCase):
    def test_object_size_recovered_flat(self):
        layout = CT.default_layout()
        img = _aruco_scene(layout, obj_mm=(40.0, 30.0))
        rect, mx, my, _ = R.rectify(img)
        sil = C.extract_outline(SP.segment_tool(rect), mx, my)
        w, h = G.size(sil)
        self.assertAlmostEqual(w, 40.0, delta=1.0)
        self.assertAlmostEqual(h, 30.0, delta=1.0)

    def test_object_size_recovered_under_perspective(self):
        # Mesmo com keystone, a homografia ArUco devolve o tamanho real (≤ ~1 mm).
        layout = CT.default_layout()
        img = _aruco_scene(layout, warp=0.05, obj_mm=(40.0, 30.0))
        rect, mx, my, _ = R.rectify(img)
        sil = C.extract_outline(SP.segment_tool(rect), mx, my)
        w, h = G.size(sil)
        self.assertAlmostEqual(w, 40.0, delta=1.5)
        self.assertAlmostEqual(h, 30.0, delta=1.5)


class TestDeshadowHysteresis(unittest.TestCase):
    def setUp(self):
        self.scene, self.b = _shadow_scene()
        self.off = SP.segment_tool(self.scene, deshadow=False)
        self.on = SP.segment_tool(self.scene, deshadow=True)

    @staticmethod
    def _top_bot(mask):
        ys, _ = np.where(mask > 0)
        return ys.min(), ys.max()

    def test_off_misses_bevel(self):
        # SEM histerese o corte único só pega o núcleo: o bisel cromático fraco fica de fora.
        top, _ = self._top_bot(self.off)
        self.assertGreaterEqual(top, self.b["core"][0] - 4)   # topo ≈ núcleo (não subiu p/ o bisel)

    def test_deshadow_recovers_dark_bevel(self):
        # COM histerese o núcleo cresce pelo bisel cromático → o topo sobe ≥ 1 mm (8 px).
        top_off, _ = self._top_bot(self.off)
        top_on, _ = self._top_bot(self.on)
        self.assertLessEqual(top_on, top_off - 8)

    def test_deshadow_rejects_gray_shadow(self):
        # A SOMBRA DE CONTATO cinza (S baixa) NÃO é absorvida: a base fica no núcleo,
        # não desce p/ a faixa de sombra (auto-limitação pela saturação).
        _, bot_off = self._top_bot(self.off)
        _, bot_on = self._top_bot(self.on)
        self.assertLessEqual(bot_on, bot_off + 4)
        self.assertLess(bot_on, self.b["shadow"][0] + 4)      # não invadiu a sombra

    def test_saturation_floor_is_the_separator(self):
        # Documenta o contrato: derrubar o piso de saturação faria a sombra cinza
        # voltar a inflar a base — é ele que separa bisel (croma) de sombra (cinza).
        self.assertEqual(SP.SEG_WEAK_SAT_MIN, 35)
        orig = SP.SEG_WEAK_SAT_MIN
        try:
            SP.SEG_WEAK_SAT_MIN = 0                             # sem piso → cinza S=20 entra
            no_floor = SP.segment_tool(self.scene, deshadow=True)
        finally:
            SP.SEG_WEAK_SAT_MIN = orig
        _, bot_no_floor = self._top_bot(no_floor)
        _, bot_on = self._top_bot(self.on)
        self.assertGreater(bot_no_floor, bot_on + 4)          # sem piso a base inflaria


class TestRimToeHysteresis(unittest.TestCase):
    """Recuperação da BORDA COLORIDA (toe) no fundo — simétrica ao bisel preto do topo.
    A mesma histerese, semeada também pelo núcleo `colored`, cresce pelo toe laranja
    dessaturado e para na sombra cinza (mesmo piso de croma SEG_WEAK_SAT_MIN)."""

    def setUp(self):
        self.scene, self.b = _rim_scene()
        self.off = SP.segment_tool(self.scene, deshadow=False)
        self.on = SP.segment_tool(self.scene, deshadow=True)

    @staticmethod
    def _top_bot(mask):
        ys, _ = np.where(mask > 0)
        return ys.min(), ys.max()

    def test_off_misses_rim_toe(self):
        # SEM histerese o toe laranja-fraco (não `colored`, não `dark`) fica de fora:
        # a base para no corpo, sem descer p/ o toe.
        _, bot = self._top_bot(self.off)
        self.assertLess(bot, self.b["toe"][0] + 6)            # base ≈ corpo (não desceu p/ o toe)

    def test_deshadow_recovers_colored_rim(self):
        # COM histerese o núcleo colorido cresce pelo toe → a base desce ≥ 1 mm (8 px).
        _, bot_off = self._top_bot(self.off)
        _, bot_on = self._top_bot(self.on)
        self.assertGreaterEqual(bot_on, bot_off + 8)

    def test_deshadow_rejects_gray_shadow_below_rim(self):
        # A SOMBRA cinza (S baixa) abaixo do toe NÃO entra: a base para no fim do toe,
        # não invade a faixa de sombra (auto-limitação pelo piso de saturação).
        _, bot_on = self._top_bot(self.on)
        self.assertLess(bot_on, self.b["shadow"][0] + 4)


class TestTextureShadowSubtractor(unittest.TestCase):
    """`--shadow texture`: valor pega o corpo cinza, textura recorta a sombra lisa."""

    BODY = (200, 170)      # (linha, coluna) no meio do corpo texturado

    SHADOW = (200, 270)    # no meio da sombra projetada lisa

    def setUp(self):
        self.scene = _texture_shadow_scene()

    def test_texture_keeps_body(self):
        tex = SP.segment_tool(self.scene, deshadow="texture")
        self.assertGreater(int(tex[self.BODY]), 0)        # corpo cinza é segmentado

    def test_texture_subtracts_smooth_light_shadow(self):
        # O corte de VALOR sozinho (sem textura) engloba a sombra lisa mais clara;
        # o modo textura a RECORTA. É o ganho central da v0.5.
        val = SP.segment_tool(self.scene, deshadow=False, val_frac=0.80)
        tex = SP.segment_tool(self.scene, deshadow="texture")
        self.assertGreater(int(val[self.SHADOW]), 0)      # valor sozinho VAZA a sombra
        self.assertEqual(int(tex[self.SHADOW]), 0)        # textura REJEITA a sombra

    def test_texture_is_opt_in(self):
        # default (deshadow=False) não roda o caminho de textura: a sombra lisa
        # continua vazando — prova que 'texture' é opcional e não regride os modos atuais.
        off = SP.segment_tool(self.scene, deshadow=False, val_frac=0.80)
        self.assertGreater(int(off[self.SHADOW]), 0)


class TestWatershedEdgeRefine(unittest.TestCase):
    """v0.8 — refino de borda do modo texture: a UMBRA (sombra de contato, LISA e
    ESCURA — passa pelo recorte liso-E-mais-claro) é re-decidida pelo GRADIENTE
    (watershed): a inundação do papel entra pela rampa suave; a da peça esbarra no
    degrau físico. Numa cena sintética a corrida de inundação é mais frágil que em
    foto real (regiões planas = vencedor leva tudo), então o teste fixa as
    INVARIANTES: a borda avança PARA DENTRO da umbra (ganho mínimo), sem comer o
    corpo, e a guarda sem-marcador é no-op."""

    BODY_EDGE = 220        # última coluna do corpo texturado

    @staticmethod
    def _umbra_scene():
        # Corpo texturado (colunas 60/140) + UMBRA lisa escura (V=120, 5 mm)
        # decaindo em RAMPA suave (120→200 em 40 px) até o papel; ruído gaussiano
        # leve (σ=4, seed fixa) reproduz o grão da foto real — sem ele, a inundação
        # em região perfeitamente plana degenera (quem encosta primeiro leva tudo).
        import cv2
        rng = np.random.default_rng(7)
        H, W = 480, 440
        hsv = np.zeros((H, W, 3), np.uint8)
        hsv[:, :, 0] = 15
        V = np.full((H, W), 200, np.int16)                  # papel neutro
        for c in range(120, 220):                           # corpo texturado
            V[100:300, c] = 60 if (c // 3) % 2 == 0 else 140
        V[100:300, 220:260] = 120                           # umbra: lisa E escura
        for i, c in enumerate(range(260, 300)):             # rampa suave umbra→papel
            V[100:300, c] = 120 + int(80 * (i + 1) / 40)
        hsv[:, :, 2] = np.clip(V + rng.normal(0, 4, (H, W)), 0, 255).astype(np.uint8)
        return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)

    @staticmethod
    def _right_edge(mask):
        # Borda direita TÍPICA (mediana por linha): a fronteira do watershed é
        # irregular no ruído — uma linha atípica não deve decidir o teste.
        band = mask[150:250] > 0
        per_row = [int(np.where(r)[0].max()) for r in band if r.any()]
        return float(np.median(per_row))

    def test_watershed_tightens_umbra_without_eating_body(self):
        scene = self._umbra_scene()
        val = SP.segment_tool(scene, deshadow=False, val_frac=0.80)  # corte de valor puro
        tex = SP.segment_tool(scene, deshadow="texture")             # + refino watershed
        self.assertGreater(int(val[200, 240]), 0)       # valor puro ENGOLE a umbra
        self.assertGreater(int(tex[200, 170]), 0)       # corpo continua segmentado
        # ganho: a borda re-decidida entra ≥ 2 mm (16 px) na umbra que o valor mantinha…
        self.assertLessEqual(self._right_edge(tex), self._right_edge(val) - 16)
        # …sem recuar p/ dentro do corpo (não come a peça)
        self.assertGreaterEqual(self._right_edge(tex), self.BODY_EDGE - 1)

    def test_refine_noop_without_fg_marker(self):
        # Corpo LISO e meio-claro inteiro (tudo cai no recorte de umbra provável):
        # sem marcador FG restante, a guarda devolve a máscara intacta.
        import cv2
        img = np.full((200, 200, 3), 200, np.uint8)
        img[60:140, 60:140] = 130
        mask = np.zeros((200, 200), np.uint8)
        mask[60:140, 60:140] = 255
        Vd = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
        smooth = np.ones((200, 200), bool)
        out = SP._refine_edge_watershed(img, mask, Vd, smooth, 200.0)
        self.assertTrue(bool((out == mask).all()))


class TestValFrac(unittest.TestCase):
    """v0.4 Etapa 1 — --val-frac captura CORPO CINZA-NEUTRO de baixo contraste."""

    @staticmethod
    def _gray_body_scene():
        # Fundo branco; corpo cinza neutro grande (V≈0.67·fundo, sem croma) e um NÚCLEO
        # escuro pequeno (V baixo) no meio — réplica do caso da trena (carcaça cinza + botão).
        import cv2
        H, W = 480, 400
        hsv = np.zeros((H, W, 3), np.uint8)
        hsv[:, :, 0] = 15
        hsv[:, :, 2] = 240                                  # fundo branco
        hsv[140:340, 120:280, 1] = 12                       # corpo: cinza dessaturado
        hsv[140:340, 120:280, 2] = 160                      #        V ≈ 0.67·fundo
        hsv[220:260, 180:220, 1] = 12                       # núcleo escuro (botão)
        hsv[220:260, 180:220, 2] = 40
        return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)

    def test_default_misses_gray_body_high_captures_it(self):
        scene = self._gray_body_scene()
        lo = int((SP.segment_tool(scene, val_frac=0.30) > 0).sum())   # só o núcleo
        hi = int((SP.segment_tool(scene, val_frac=0.75) > 0).sum())   # corpo inteiro
        self.assertGreater(hi, 5 * lo)

    def test_default_param_is_seg_val_frac(self):
        # Default inalterado → zero regressão nas peças cromáticas (thermpro).
        scene = self._gray_body_scene()
        a = SP.segment_tool(scene)
        b = SP.segment_tool(scene, val_frac=SP.SEG_VAL_FRAC)
        self.assertTrue(bool((a == b).all()))


class TestSegmentTrace(unittest.TestCase):
    """--traced: a geometria vem do SCAN da base com a peça contornada a caneta. A
    peça NÃO está na imagem — o que existe é uma faixa de riscos fechada, e a
    silhueta é o MIOLO que ela cerca (só o lado de DENTRO do traço conta)."""

    PPMM = 8.0

    SHAPE = (640, 800)                       # 80 × 100 mm de canvas retificado

    CX, CY = 50.0, 40.0                      # centro da peça (mm)

    @classmethod
    def _piece(cls):
        """Retângulo arredondado 40×30 mm: a peça que foi contornada (≈1169 mm²)."""
        import cv2
        m = np.zeros(cls.SHAPE, np.uint8)
        pts = np.array([[(x + cls.CX) * cls.PPMM, (y + cls.CY) * cls.PPMM]
                        for (x, y) in rounded_rect(40.0, 30.0, 6.0)], np.int32)
        cv2.fillPoly(m, [pts.reshape(-1, 1, 2)], 255)
        return m

    @classmethod
    def _scan(cls, band_mm=4.0, gap_mm=0.0, stray_r_mm=0.0, guide_ring=False,
              blank=False, speck=False, bite_mm=0.0, notch_mm=0.0, notch_w_mm=0.8):
        """'Scan' BGR do traço: faixa PRETA cercando a peça (a caneta risca POR FORA,
        então o lado de dentro da faixa É a borda real), mais os rabiscos soltos que
        toda folha traçada tem. `gap_mm` abre uma falha no traço; `stray_r_mm` põe um
        laço de impureza fechado; `guide_ring` desenha a guia impressa (#cccccc).
        `bite_mm` = risco que escapou p/ DENTRO da peça (morde o miolo); `notch_mm` =
        trecho onde nenhum risco encostou na borda (o miolo vaza p/ FORA)."""
        import cv2
        img = np.full(cls.SHAPE + (3,), 255, np.uint8)
        if guide_ring:                       # anel-guia do base.svg: cinza claro, nunca é tinta
            cv2.circle(img, (int(cls.CX * cls.PPMM), int(cls.CY * cls.PPMM)),
                       int(32.0 * cls.PPMM), (204, 204, 204), 2)
        if blank:
            return img
        piece = cls._piece()
        r = int(round(band_mm * cls.PPMM))
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        band = cv2.bitwise_and(cv2.dilate(piece, k), cv2.bitwise_not(piece))
        if gap_mm > 0:                       # a caneta levantou no meio da aresta de cima
            g = max(1, int(round(gap_mm * cls.PPMM)))
            x0 = int(round(cls.CX * cls.PPMM)) - g // 2
            band[int(round((cls.CY - 15.0 - band_mm - 1.0) * cls.PPMM)):
                 int(round((cls.CY - 15.0 + 1.0) * cls.PPMM)), x0:x0 + g] = 0
        if notch_mm > 0:
            # Trecho da aresta de BAIXO onde nenhum risco chegou até a peça: o miolo
            # se estende `notch_mm` p/ fora ali (sobra da caneta frouxa).
            y0 = int(round((cls.CY + 15.0) * cls.PPMM))
            x0 = int(round((cls.CX - notch_w_mm / 2) * cls.PPMM))
            band[y0:y0 + int(round(notch_mm * cls.PPMM)),
                 x0:x0 + max(1, int(round(notch_w_mm * cls.PPMM)))] = 0
        img[band > 0] = 0
        if bite_mm > 0:
            # Risco de ~0,5 mm que escapou p/ dentro da peça na aresta de CIMA.
            y0 = int(round((cls.CY - 15.0) * cls.PPMM))
            x0 = int(round((cls.CX - 0.25) * cls.PPMM))
            img[y0:y0 + int(round(bite_mm * cls.PPMM)),
                x0:x0 + max(1, int(round(0.5 * cls.PPMM)))] = 0
        # Rabiscos soltos ABERTOS (não cercam nada) — o caso comum de impureza.
        cv2.line(img, (int(20 * cls.PPMM), int(8 * cls.PPMM)),
                 (int(26 * cls.PPMM), int(19 * cls.PPMM)), (0, 0, 0), 2)
        cv2.line(img, (int(74 * cls.PPMM), int(62 * cls.PPMM)),
                 (int(90 * cls.PPMM), int(70 * cls.PPMM)), (0, 0, 0), 2)
        if stray_r_mm > 0:                   # laço FECHADO de impureza, longe da peça
            cv2.circle(img, (int(12 * cls.PPMM), int(12 * cls.PPMM)),
                       int(stray_r_mm * cls.PPMM), (0, 0, 0), 2)
        if speck:                            # marca impressa/respingo DENTRO do miolo
            cv2.circle(img, (int(cls.CX * cls.PPMM), int(cls.CY * cls.PPMM)),
                       int(1.5 * cls.PPMM), (0, 0, 0), -1)
        return img

    @staticmethod
    def _iou(a, b):
        A, B = a > 0, b > 0
        return np.count_nonzero(A & B) / float(np.count_nonzero(A | B))

    def _area_mm2(self, m):
        return np.count_nonzero(m) / (self.PPMM * self.PPMM)

    def test_recovers_inner_edge_of_the_band(self):
        # O miolo do traço é a peça — não o lado de FORA da faixa (que seria +4 mm).
        out = ST.segment_trace(self._scan(), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, self._piece()), 0.99)
        self.assertAlmostEqual(self._area_mm2(out), 1169.0, delta=25.0)

    def test_seals_small_gap_without_shrinking(self):
        # Falha sub-milimétrica no traço é selada (closing) e a selagem é DESFEITA
        # por dilatação geodésica — a área tem de bater com a do traço íntegro.
        ref = ST.segment_trace(self._scan(), ppmm=self.PPMM)
        out = ST.segment_trace(self._scan(gap_mm=0.8), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)

    def test_open_trace_raises(self):
        # Falha grande = traço aberto: o miolo vaza p/ fora e não há o que entregar.
        with self.assertRaises(R.GridDetectionError):
            ST.segment_trace(self._scan(gap_mm=8.0), ppmm=self.PPMM)

    def test_blank_scan_raises(self):
        with self.assertRaises(R.GridDetectionError):
            ST.segment_trace(self._scan(blank=True), ppmm=self.PPMM)

    def test_stray_closed_loop_is_ignored(self):
        # Laço de impureza fechado (≈113 mm², acima do piso) perde p/ o miolo real.
        ref = ST.segment_trace(self._scan(), ppmm=self.PPMM)
        out = ST.segment_trace(self._scan(stray_r_mm=6.0), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)

    def test_fills_holes_inside_the_piece(self):
        # Marca impressa da base (ou respingo) que caiu DENTRO do miolo vira buraco
        # na máscara. O contorno externo a ignoraria, mas --symmetry/--mask-smooth-mm
        # trabalham no campo de distância, onde um furo afunda o sinal.
        ref = ST.segment_trace(self._scan(), ppmm=self.PPMM)
        out = ST.segment_trace(self._scan(speck=True), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)
        self.assertEqual(int(out[int(self.CY * self.PPMM), int(self.CX * self.PPMM)]), 255)

    def _dev_from_piece(self, m):
        """Maior desvio (mm) entre a borda de `m` e a borda verdadeira da peça, nos
        dois sentidos — é o que "precisão do contorno" quer dizer aqui."""
        import cv2
        piece = self._piece()
        d_in = cv2.distanceTransform(cv2.bitwise_not(piece), cv2.DIST_L2, 5)   # fora da peça
        d_out = cv2.distanceTransform(piece, cv2.DIST_L2, 5)                   # dentro da peça
        extra = cv2.bitwise_and(m, cv2.bitwise_not(piece))                     # sobra p/ fora
        missing = cv2.bitwise_and(piece, cv2.bitwise_not(m))                   # mordida p/ dentro
        f = lambda d, s: (float(d[s > 0].max()) / self.PPMM) if np.any(s) else 0.0
        return f(d_in, extra), f(d_out, missing)

    def test_stray_inward_stroke_is_cleaned(self):
        # Um risco que escapou p/ dentro MORDE o miolo — e uma mordida encolhe o
        # pocket bem onde a peça precisa caber. A limpeza da borda a desfaz.
        raw = ST.segment_trace(self._scan(bite_mm=1.2), ppmm=self.PPMM, smooth_mm=0.0)
        clean = ST.segment_trace(self._scan(bite_mm=1.2), ppmm=self.PPMM)
        self.assertGreater(self._dev_from_piece(raw)[1], 0.8)      # cru: mordido
        self.assertLess(self._dev_from_piece(clean)[1], 0.4)       # limpo: recomposto

    def test_narrow_gap_in_the_inner_rim_is_trimmed(self):
        # E o erro oposto: um ponto onde nenhum risco encostou na peça, e o miolo vaza
        # p/ fora. Some junto — a limpeza é isotrópica, corrige os dois sentidos.
        raw = ST.segment_trace(self._scan(notch_mm=1.2), ppmm=self.PPMM, smooth_mm=0.0)
        clean = ST.segment_trace(self._scan(notch_mm=1.2), ppmm=self.PPMM)
        self.assertGreater(self._dev_from_piece(raw)[0], 0.5)      # cru: vazado
        self.assertLess(self._dev_from_piece(clean)[0], 0.35)

    def test_wide_gap_survives_the_cleanup(self):
        # LIMITE declarado: a limpeza tira ruído da ESCALA DA CANETA, não conserta um
        # trecho LARGO sem traço — ali não há evidência nenhuma, e inventá-la seria
        # pior que mostrar o buraco. Fica visível no overlay p/ o --edit ou p/ retraçar.
        clean = ST.segment_trace(self._scan(notch_mm=1.2, notch_w_mm=6.0), ppmm=self.PPMM)
        self.assertGreater(self._dev_from_piece(clean)[0], 0.8)

    def test_smooth_zero_returns_the_raw_boundary(self):
        # Escotilha de escape: `--trace-smooth-mm 0` entrega o que a tinta disse, sem
        # nenhum juízo — para quem quer inspecionar a fonte.
        m0 = ST.segment_trace(self._scan(bite_mm=1.2), ppmm=self.PPMM, smooth_mm=0.0)
        self.assertEqual(m0[int((self.CY - 15.0 + 0.6) * self.PPMM),
                            int(self.CX * self.PPMM)], 0)

    def test_clean_boundary_does_not_move_the_dimensions(self):
        # A limpeza tira TREMIDA, não milímetros: o envelope da peça fica de pé.
        clean = ST.segment_trace(self._scan(), ppmm=self.PPMM)
        extra, missing = self._dev_from_piece(clean)
        self.assertLess(extra, 0.5)
        self.assertLess(missing, 0.5)

    def test_printed_guide_ring_is_not_ink(self):
        # O anel-guia do base.svg (#cccccc ≈ 0,80×fundo) fecha uma região MAIOR que a
        # peça; se contasse como tinta, a saída seria o anel inteiro.
        ref = ST.segment_trace(self._scan(), ppmm=self.PPMM)
        out = ST.segment_trace(self._scan(guide_ring=True), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)


if __name__ == "__main__":
    unittest.main()
