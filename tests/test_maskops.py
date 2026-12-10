#!/usr/bin/env python3
# =============================================================================
# test_maskops.py — operações na máscara: regularização, humilde, auto-nível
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
from ptoo import diag  # noqa: F401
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


def _humble_canvas():
    """Cena base do humilde: máscara retangular sólida (47.5×25 mm, ppmm=8) + 'foto'
    cinza com DEGRAU real sob TODA a borda (fundo claro 230, corpo 90). As variações
    (halo sem degrau, textura) são pintadas por cima pelos helpers abaixo."""
    H, W = 400, 500
    x0, y0, x1, y1 = 60, 80, 440, 280
    mask = np.zeros((H, W), np.uint8)
    mask[y0:y1, x0:x1] = 255
    gray = np.full((H, W), 230, np.uint8)
    gray[y0:y1, x0:x1] = 90
    return mask, gray, (x0, y0, x1, y1)


def _add_halo_bulge(mask, cx, hw, d, y):
    """Meia-elipse p/ BAIXO a partir da aresta y: HALO readmitido pela segmentação —
    entra na MÁSCARA, mas a 'foto' continua lisa ali (sem degrau sob a borda do bojo)."""
    import cv2
    cv2.ellipse(mask, (cx, y), (hw, d), 0, 0, 180, 255, -1)


def _add_checkerboard(gray, x0, y0, x1, y1, sq=4):
    """Xadrez 90/230 (textura de PEÇA real) na região dada da 'foto'."""
    for yy in range(y0, y1, sq):
        for xx in range(x0, x1, sq):
            if ((xx - x0) // sq + (yy - y0) // sq) % 2 == 0:
                gray[yy:min(yy + sq, y1), xx:min(xx + sq, x1)] = 90


def _dev_mm(mask2, ref, ppmm=8.0):
    """(desvio p/ FORA, desvio p/ DENTRO) em mm da máscara `mask2` vs a forma `ref`:
    fora = quão longe mask2 estufa além de ref; dentro = quão fundo mask2 CORTA ref."""
    import cv2
    dt_out = cv2.distanceTransform(cv2.bitwise_not(ref), cv2.DIST_L2, 5)
    dt_in = cv2.distanceTransform(ref, cv2.DIST_L2, 5)
    extra = (mask2 > 0) & (ref == 0)
    cut = (ref > 0) & (mask2 == 0)
    out = float(dt_out[extra].max()) / ppmm if extra.any() else 0.0
    inn = float(dt_in[cut].max()) / ppmm if cut.any() else 0.0
    return out, inn


class TestRegularizeSilhouette(unittest.TestCase):
    """Regularização da silhueta no domínio da MÁSCARA (remove ondulações da borda
    preta de baixo contraste sem arredondar os cantos macro)."""

    @staticmethod
    def _mask_from_poly(poly_px, pad=12):
        import cv2
        pts = np.array(poly_px, np.float32)
        pts = pts - pts.min(0) + pad
        w = int(math.ceil(pts[:, 0].max())) + pad
        h = int(math.ceil(pts[:, 1].max())) + pad
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [np.round(pts).astype(np.int32)], 255)
        return m

    @staticmethod
    def _sawtooth_circle(r=80.0, teeth_amp=6.0, n=720, cx=160.0, cy=160.0):
        poly = []
        for k in range(n):
            ang = 2 * math.pi * k / n
            rr = r + (teeth_amp if (k // 12) % 2 else -teeth_amp)   # dente-de-serra ~8px
            poly.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
        return poly

    @staticmethod
    def _perimeter(pts):
        n = len(pts)
        return sum(math.hypot(pts[(i + 1) % n][0] - pts[i][0],
                              pts[(i + 1) % n][1] - pts[i][1]) for i in range(n))

    def test_regularize_removes_waviness(self):
        # Borda dente-de-serra (ondulação ~0.75 mm): o perímetro cru é ~2.4× o ideal; após
        # regularizar com raio 2 mm ele cai p/ perto do círculo liso, mantendo ~toda a área.
        mask = self._mask_from_poly(self._sawtooth_circle())
        ideal = 2 * math.pi * (80.0 / R.PX_PER_MM)             # círculo liso de raio 10 mm
        raw = self._perimeter(C.extract_outline(mask, 1.0 / R.PX_PER_MM))
        reg = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM)
        smo = self._perimeter(C.extract_outline(reg, 1.0 / R.PX_PER_MM))
        self.assertGreater(raw, 1.5 * ideal)                   # a borda crua é bem ondulada
        self.assertLess(smo, 1.25 * ideal)                     # regularizada ≈ círculo liso
        self.assertGreaterEqual(np.count_nonzero(reg) / np.count_nonzero(mask), 0.95)

    def test_regularize_keeps_macro_size(self):
        # Num disco liso GRANDE (raio macro ≫ raio de regularização) o encolhimento por
        # curvatura é desprezível — não rói a forma real (≈ caso do contorno do thermpro).
        disk = [(260 + 200 * math.cos(2 * math.pi * k / 720),
                 260 + 200 * math.sin(2 * math.pi * k / 720)) for k in range(720)]
        mask = self._mask_from_poly(disk)
        before = int(np.count_nonzero(mask))
        after = int(np.count_nonzero(M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM)))
        self.assertLess(abs(after - before) / before, 0.03)

    def test_regularize_noop_when_zero(self):
        mask = self._mask_from_poly([(10, 10), (120, 14), (118, 122), (14, 118)])
        out = M.regularize_silhouette(mask, 0.0, ppmm=R.PX_PER_MM)
        self.assertTrue(np.array_equal(out, mask))

    # --- Etapa B (v0.5): preservar RESSALTOS convexos -------------------------
    @staticmethod
    def _bump_and_notch():
        """Bloco macro com um RESSALTO convexo (sai do topo) e um ENTALHE côncavo
        (entra pela base), ambos de amplitude sub-raio. A regularização isotrópica
        apaga os DOIS; enviesada p/ fechamento deve apagar só o entalhe (côncavo) e
        PRESERVAR o ressalto (convexo, ex.: a aba lateral da peça)."""
        import cv2
        m = np.zeros((400, 400), np.uint8)
        cv2.rectangle(m, (100, 100), (300, 300), 255, -1)      # corpo macro
        cv2.rectangle(m, (180, 84), (210, 100), 255, -1)       # ressalto convexo (16 px p/ cima)
        cv2.rectangle(m, (140, 284), (170, 300), 0, -1)        # entalhe côncavo (16 px p/ dentro)
        return m

    def test_regularize_preserves_convex_bump(self):
        mask = self._bump_and_notch()
        iso = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM, preserve_convex=False)
        keep = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM, preserve_convex=True)
        # ponta do ressalto convexo: sobrevive SÓ no modo enviesado p/ fechamento
        self.assertGreater(int(keep[88, 195]), 0)
        self.assertEqual(int(iso[88, 195]), 0)

    def test_regularize_fills_concave_notch_either_way(self):
        mask = self._bump_and_notch()
        iso = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM, preserve_convex=False)
        keep = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM, preserve_convex=True)
        # topo (extremo FECHADO) do entalhe côncavo: preenchido nos DOIS modos — o closing
        # tampa a reentrância de amplitude < raio (a "boca" na borda fica aberta, por isso
        # amostro perto do fundo do entalhe, não na boca).
        self.assertGreater(int(iso[287, 155]), 0)
        self.assertGreater(int(keep[287, 155]), 0)

    def test_regularize_preserve_convex_default_off(self):
        # default preserve_convex=False = comportamento atual inalterado (byte-a-byte).
        mask = self._bump_and_notch()
        a = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM)
        b = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM, preserve_convex=False)
        self.assertTrue(np.array_equal(a, b))

    # --- v0.6: AVISAR quando a regularização remove saliência convexa real ---------
    @staticmethod
    def _body_with_spike():
        """Corpo macro com um ESPIGÃO fino no topo (1×5 mm a 8 px/mm — o gancho da
        trena): o modo isotrópico o apaga por inteiro, e nada no `contém` acusa."""
        import cv2
        m = np.zeros((400, 400), np.uint8)
        cv2.rectangle(m, (100, 100), (300, 300), 255, -1)      # corpo macro
        cv2.rectangle(m, (196, 60), (204, 100), 255, -1)       # espigão 8×40 px = 1×5 mm
        return m

    def test_warn_when_smoothing_removes_protrusion(self):
        # O isotrópico REMOVE o espigão (proeminência ≥ PROTRUSION_DEV_MM, área ≥ 1 mm²)
        # → o CLI tem de AVISAR (a remoção é silenciosa p/ o gate `contém`).
        import contextlib
        import io
        mask = self._body_with_spike()
        with diag.collect() as notes:
            out = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM)
        self.assertEqual(int(out[70, 200]), 0)                 # espigão de fato removido
        self.assertEqual([n.code for n in notes], ["mask_smooth_removed_bump"])

    def test_no_warn_on_subthreshold_waviness(self):
        # Serrilha de ruído (amplitude 0.5 mm < PROTRUSION_DEV_MM): remover é o TRABALHO
        # do --mask-smooth-mm — nenhum aviso.
        import contextlib
        import io
        mask = self._mask_from_poly(self._sawtooth_circle(teeth_amp=4.0))
        with diag.collect() as notes:
            M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM)
        self.assertEqual(notes, [])

    def test_no_warn_when_keep_bumps_preserves(self):
        # Com --mask-smooth-keep-bumps o espigão sobrevive → nada removido, nada avisado.
        import contextlib
        import io
        mask = self._body_with_spike()
        with diag.collect() as notes:
            out = M.regularize_silhouette(mask, 2.0, ppmm=R.PX_PER_MM, preserve_convex=True)
        self.assertGreater(int(out[70, 200]), 0)               # keep-bumps preservou
        self.assertEqual(notes, [])


class TestHumbleRewrite(unittest.TestCase):
    """v0.12 — `humble_rewrite(mask, gray, ppmm)`: classifica a borda em firme/incerto
    pelo gradiente da foto e troca os vãos incertos por CORDAS quando o descarte é liso
    (halo/sombra), com subdivisão sob textura e FLAG p/ o que ficou sem resposta."""

    PPMM = 8.0

    def test_humble_noop_quando_firme(self):
        # Borda 100% apoiada num degrau real → no-op: máscara IDÊNTICA (mesmo objeto),
        # 0 cordas, 0 flags; e o gatilho `auto` não dispara (fração firme ~1).
        mask, gray, _ = _humble_canvas()
        m2, rep = M.humble_rewrite(mask, gray, self.PPMM, mode="auto")
        self.assertIs(m2, mask)
        self.assertFalse(rep["active"])
        self.assertGreaterEqual(rep["firm_frac"], 0.9)
        self.assertEqual(rep["chords"], [])
        self.assertEqual(rep["flags"], [])
        # Forçado (`on`) também é no-op: sem vão incerto não há o que reescrever.
        m3, rep3 = M.humble_rewrite(mask, gray, self.PPMM, mode="on")
        self.assertIs(m3, mask)
        self.assertEqual(rep3["chords"], [])

    def test_humble_corda_no_halo(self):
        # Bojo LISO colado à aresta de baixo (halo sintético sem degrau sob a borda) →
        # vira corda; o resultado fica a ≤ ~1 mm da aresta verdadeira (a janela de
        # firmeza de 0.5 mm + o blur do Sobel ancoram a corda um fio abaixo do degrau —
        # mesmo teto do protótipo do plano, halo residual ~+1 mm).
        mask, gray, (x0, y0, x1, y1) = _humble_canvas()
        ref = mask.copy()                          # a peça verdadeira é só o retângulo
        _add_halo_bulge(mask, cx=250, hw=100, d=40, y=y1)
        m2, rep = M.humble_rewrite(mask, gray, self.PPMM, mode="on")
        self.assertTrue(rep["active"])
        self.assertGreaterEqual(len(rep["chords"]), 1)
        self.assertEqual(rep["flags"], [])
        out, inn = _dev_mm(m2, ref, self.PPMM)
        self.assertLessEqual(out, 1.0, f"corda deixou halo de {out:.2f} mm p/ fora")
        self.assertLessEqual(inn, 0.3, f"corda cortou a peça em {inn:.2f} mm")

    def test_humble_auto_dispara_quando_incerto(self):
        # Fração firme < HUMBLE_MIN_FIRM_FRAC (3 halos grandes ⇒ maioria da borda sem
        # apoio) → o gatilho `auto` ATIVA sozinho e as cordas removem os halos.
        mask, gray, (x0, y0, x1, y1) = _humble_canvas()
        ref = mask.copy()
        _add_halo_bulge(mask, cx=250, hw=100, d=40, y=y1)                # baixo
        # halos laterais: meia-elipses p/ fora das arestas esq./dir.
        import cv2
        cv2.ellipse(mask, (x0, 180), (48, 90), 0, 90, 270, 255, -1)      # esquerda
        cv2.ellipse(mask, (x1, 180), (48, 90), 0, -90, 90, 255, -1)      # direita
        m2, rep = M.humble_rewrite(mask, gray, self.PPMM, mode="auto")
        self.assertTrue(rep["active"])
        self.assertLess(rep["firm_frac"], M.HUMBLE_MIN_FIRM_FRAC)
        self.assertGreaterEqual(len(rep["chords"]), 3)
        out, inn = _dev_mm(m2, ref, self.PPMM)
        self.assertLessEqual(out, 1.0)
        self.assertLessEqual(inn, 0.3)

    def test_humble_guarda_de_textura(self):
        # Bojo com TEXTURA de peça real no miolo (a peça continua ali; só a borda foi
        # lavada): a corda cheia é rejeitada, a subdivisão confina o problema e o resto
        # vira corda — NENHUM ponto do resultado entra > 1.5 mm na peça verdadeira.
        mask, gray, (x0, y0, x1, y1) = _humble_canvas()
        _add_halo_bulge(mask, cx=250, hw=100, d=40, y=y1)
        _add_checkerboard(gray, 200, y1 + 1, 300, y1 + 32)   # peça real dentro do bojo
        true_piece = np.zeros_like(mask)
        true_piece[y0:y1, x0:x1] = 255
        true_piece[y1:y1 + 32, 200:300] = 255
        m2, rep = M.humble_rewrite(mask, gray, self.PPMM, mode="on")
        self.assertTrue(rep["active"])
        self.assertGreaterEqual(len(rep["chords"]), 1)        # o lado liso virou corda
        _, inn = _dev_mm(m2, true_piece, self.PPMM)
        self.assertLessEqual(inn, 1.5,
                             f"resultado entrou {inn:.2f} mm na peça verdadeira")

    def test_humble_flag_reportado(self):
        # Vão PEQUENO (< HUMBLE_MIN_GAP_MM) e ainda texturizado → regra 3: mantém a
        # borda original e FLAGRA com posição/extensão corretas no relatório.
        mask, gray, (x0, y0, x1, y1) = _humble_canvas()
        _add_halo_bulge(mask, cx=250, hw=28, d=18, y=y1)      # arco ~9 mm < 10 mm
        _add_checkerboard(gray, 238, y1 + 2, 262, y1 + 8)     # textura no miolo do bojo
        m2, rep = M.humble_rewrite(mask, gray, self.PPMM, mode="on")
        self.assertTrue(rep["active"])
        self.assertIs(m2, mask)                               # nada reescrito = original
        self.assertEqual(len(rep["flags"]), 1)
        (fx, fy), ext = rep["flags"][0]
        self.assertAlmostEqual(fx, 250 / self.PPMM, delta=2.5)   # centro ≈ meio do bojo
        self.assertAlmostEqual(fy, (y1 + 18) / self.PPMM, delta=2.5)
        self.assertTrue(4.0 <= ext <= 14.0, f"extensão {ext:.1f} mm fora do plausível")
        self.assertEqual(len(rep["flag_runs_px"]), 1)         # p/ o overlay pintar

    def test_humble_merge_tenda(self):
        # Textura só perto de UMA ponta do bojo → a subdivisão deixa um vértice de
        # emenda ("tenda") no ápice do halo; a passada 2b (merge) o derruba: menos
        # cordas e MENOS área falsa p/ fora do que sem o merge.
        mask, gray, (x0, y0, x1, y1) = _humble_canvas()
        ref = mask.copy()
        _add_halo_bulge(mask, cx=250, hw=100, d=40, y=y1)
        _add_checkerboard(gray, 165, y1 + 1, 205, y1 + 17)    # textura na ponta esquerda
        m_no, rep_no = M.humble_rewrite(mask, gray, self.PPMM, mode="on", merge=False)
        m_yes, rep_yes = M.humble_rewrite(mask, gray, self.PPMM, mode="on", merge=True)
        self.assertLess(len(rep_yes["chords"]), len(rep_no["chords"]))
        extra_no = int(np.count_nonzero((m_no > 0) & (ref == 0)))
        extra_yes = int(np.count_nonzero((m_yes > 0) & (ref == 0)))
        self.assertLess(extra_yes, extra_no)                  # a tenda caiu

    def test_humble_sem_apoio_mantem_original(self):
        # Foto sem NENHUM degrau (borda 0% firme): sem âncora p/ corda — mantém o
        # contorno original e reporta que o humilde não se aplica (§9 do plano).
        mask, _, _ = _humble_canvas()
        gray = np.full(mask.shape, 230, np.uint8)             # foto uniforme, sem degrau
        m2, rep = M.humble_rewrite(mask, gray, self.PPMM, mode="auto")
        self.assertIs(m2, mask)
        self.assertTrue(rep["active"])                        # firme 0% < gatilho
        self.assertEqual(rep["chords"], [])
        self.assertTrue(rep["note"])                          # aviso: não se aplica


class TestAutoLevel(unittest.TestCase):
    """F3 (plano 011): --level auto — snap90 + estimador minAreaRect (desvio ao
    múltiplo de 90° mais próximo) + correção fina de rect+mask, com salvaguardas
    (faixa LEVEL_MIN/MAX e guarda de peça ~quadrada/redonda)."""

    @staticmethod
    def _rect_mask(angle_deg, w=400, h=240, canvas=800):
        import cv2
        m = np.zeros((canvas, canvas), np.uint8)
        box = cv2.boxPoints(((canvas / 2, canvas / 2), (w, h), angle_deg))
        cv2.fillPoly(m, [np.int32(np.round(box))], 255)
        return m

    def test_snap90_table(self):
        for a, want in ((0.0, 0.0), (90.0, 0.0), (180.0, 0.0), (93.0, 3.0),
                        (87.0, -3.0), (-2.0, -2.0), (178.0, -2.0),
                        (44.0, 44.0), (46.0, -44.0), (45.0, -45.0)):
            self.assertAlmostEqual(M.snap90(a), want, places=9, msg=f"snap90({a})")

    def test_estimator_recovers_injected_angles(self):
        # tabela do experimento do plano 011: o minAreaRect recupera o ângulo injetado
        for inj in (0.0, 0.5, 1.5, 3.0, -2.0, -4.0):
            dev, _center, reason = M.estimate_level_angle(self._rect_mask(inj), ppmm=8.0)
            self.assertIsNotNone(dev, f"inj={inj}: {reason}")
            self.assertAlmostEqual(abs(dev), abs(inj), delta=0.15)

    def test_round_piece_refused(self):
        # peça REDONDA (aspecto ~1, nenhuma reta): minAreaRect instável → não corrige
        import cv2
        m = np.zeros((600, 600), np.uint8)
        cv2.circle(m, (300, 300), 200, 255, -1)
        dev, _center, reason = M.estimate_level_angle(m, ppmm=8.0)
        self.assertIsNone(dev)
        self.assertTrue(reason)

    def test_square_with_straight_edges_allowed(self):
        # QUADRADA (aspecto ~1) mas com RETAS longas alinháveis: a guarda deixa passar
        # (a instabilidade do minAreaRect é das formas SEM aresta, tipo disco)
        dev, _center, _r = M.estimate_level_angle(self._rect_mask(2.0, w=300, h=300),
                                                  ppmm=8.0)
        self.assertIsNotNone(dev)
        self.assertAlmostEqual(abs(dev), 2.0, delta=0.2)

    def test_level_correction_residual(self):
        # nível B (ponta-a-ponta sintético): máscara girada X° → correção → resíduo <0.3°
        for inj in (3.0, -2.0, 1.5):
            m = self._rect_mask(inj)
            rect = np.dstack([m, m, m])
            rect2, m2, applied = M.level_rect_and_mask(rect, m, ppmm=8.0)
            self.assertIsNotNone(applied, f"inj={inj}: correção não aplicada")
            dev, _center, _r = M.estimate_level_angle(m2, ppmm=8.0)
            self.assertIsNotNone(dev)
            self.assertLess(abs(dev), 0.3, f"resíduo {dev}° p/ inj={inj}")
            self.assertEqual(rect2.shape, rect.shape)

    def test_level_range_guards(self):
        import io
        from contextlib import redirect_stderr
        # abaixo de LEVEL_MIN_DEG: já nivelado — NÃO mexe (rect/mask passam intactos)
        m0 = self._rect_mask(0.0)
        r0 = np.dstack([m0, m0, m0])
        rect_out, mask_out, applied = M.level_rect_and_mask(r0, m0, ppmm=8.0)
        self.assertIsNone(applied)
        self.assertIs(mask_out, m0)
        self.assertIs(rect_out, r0)
        # acima de LEVEL_MAX_DEG: foto torta demais p/ correção FINA — warn, sem girar
        m12 = self._rect_mask(12.0)
        with diag.collect() as notes:
            _rect, mask_out, applied = M.level_rect_and_mask(np.dstack([m12] * 3), m12,
                                                             ppmm=8.0)
        self.assertIsNone(applied)
        self.assertIs(mask_out, m12)
        self.assertEqual([n.code for n in notes], ["level_out_of_range"])


if __name__ == "__main__":
    unittest.main()
