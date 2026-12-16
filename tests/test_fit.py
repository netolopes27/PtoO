#!/usr/bin/env python3
# =============================================================================
# test_fit.py — ajuste do pocket: âncoras, primitivas, formas, contenção, simetria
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
import unittest.mock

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


def star_polygon(points, r_out, r_in, samples_per_edge=12):
    """Estrela de `points` pontas (forma CÔNCAVA), arestas amostradas densamente —
    o ajuste livre precisa de MUITAS cúbicas; serve p/ provar o teto rígido de curvas."""
    pts = []
    for k in range(points):
        a0 = 2 * math.pi * k / points
        a1 = 2 * math.pi * (k + 0.5) / points
        a2 = 2 * math.pi * (k + 1) / points
        for s in range(samples_per_edge):              # ponta → vale
            t = s / samples_per_edge
            a, r = a0 + (a1 - a0) * t, r_out + (r_in - r_out) * t
            pts.append((r * math.cos(a), r * math.sin(a)))
        for s in range(samples_per_edge):              # vale → ponta
            t = s / samples_per_edge
            a, r = a1 + (a2 - a1) * t, r_in + (r_out - r_in) * t
            pts.append((r * math.cos(a), r * math.sin(a)))
    return pts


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


def rect_with_right_bump(w=60.0, h=44.0, bump=4.0, half=5.0, step=0.4):
    """Retângulo CCW com um RESSALTO triangular no MEIO da aresta direita, projetando
    `bump` mm além de x=w/2 (largura 2*`half` em y). Modela a saliência lateral real
    (pega de borracha) que o seletor radial por quadrante ignora — a ponta em
    (w/2+bump, 0) NÃO é 'externa ao centro' como os cantos, então nunca vira âncora."""
    def seg(p, q):
        d = math.hypot(q[0] - p[0], q[1] - p[1])
        m = max(1, int(round(d / step)))
        return [(p[0] + (q[0] - p[0]) * t / m, p[1] + (q[1] - p[1]) * t / m) for t in range(m)]
    xr, yt = w / 2, h / 2
    path = []
    path += seg((-xr, -yt), (xr, -yt))        # base: esq→dir (CCW)
    path += seg((xr, -yt), (xr, -half))       # direita: sobe até a base do ressalto
    path += seg((xr, -half), (xr + bump, 0))  # sobe p/ a ponta do ressalto
    path += seg((xr + bump, 0), (xr, half))   # desce da ponta
    path += seg((xr, half), (xr, yt))         # direita: até o canto
    path += seg((xr, yt), (-xr, yt))          # topo: dir→esq
    path += seg((-xr, yt), (-xr, -yt))        # esquerda: topo→base
    return path


def _ring_from_polygon(pts):
    """Anel fechado de cúbicas retas ligando os vértices consecutivos de `pts`."""
    n = len(pts)
    return [_line_cubic(pts[i], pts[(i + 1) % n]) for i in range(n)]


def _line_cubic(a, b):
    """Cúbica DEGENERADA na corda a→b (mesmo formato que o editor exporta p/ um
    trecho marcado como reta)."""
    return ((float(a[0]), float(a[1])),
            (a[0] + (b[0] - a[0]) / 3.0, a[1] + (b[1] - a[1]) / 3.0),
            (a[0] + 2.0 * (b[0] - a[0]) / 3.0, a[1] + 2.0 * (b[1] - a[1]) / 3.0),
            (float(b[0]), float(b[1])))


class TestAnchoredFit(unittest.TestCase):
    """Ajuste ANCORADO NAS EXTREMIDADES (ideia: fixar os pontos mais distantes do
    objeto garante que ele cabe; traçar o resto suave evita viradas bruscas)."""


    def test_anchored_contains_with_few_smooth_nodes(self):
        # Forma convexa (círculo): o ajuste ancorado a contém com poucas cúbicas
        # suaves e nunca corta para dentro (a peça cabe).
        circ = regular_polygon(120, 20)
        cub = F.fit_closed_beziers_anchored(circ, smooth_mm=2.0)
        self.assertGreater(len(cub), 0)
        self.assertLess(len(cub), 20)                      # poucos nós
        flat = G.flatten_beziers(cub, seg=24)
        self.assertGreaterEqual(C.coverage(flat, circ), 0.985)   # cabe
        self.assertLess(C.boundary_roughness(flat, 2.0), 0.1)    # suave

    def test_anchored_fewer_nodes_with_larger_min_dist(self):
        # Âncoras mais espaçadas → menos (ou igual) nós.
        circ = regular_polygon(160, 25)
        few = F.fit_closed_beziers_anchored(circ, smooth_mm=2.0, min_dist_mm=15.0)
        many = F.fit_closed_beziers_anchored(circ, smooth_mm=2.0, min_dist_mm=3.0)
        self.assertLessEqual(len(few), len(many))

    def test_anchored_all_nodes_smooth(self):
        # TODO nó (junção entre cúbicas consecutivas, incl. o fechamento) é SUAVE:
        # a tangente que chega e a que sai são colineares (sem bico/cusp).
        cub = F.fit_closed_beziers_anchored(regular_polygon(160, 25),
                                            smooth_mm=2.0)
        self.assertGreater(len(cub), 2)
        m = len(cub)
        for k in range(m):
            a, b = cub[k], cub[(k + 1) % m]          # 'a' termina onde 'b' começa
            din = G._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))   # chega (p3 - c2)
            dout = G._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))  # sai  (c1 - p0)
            cross = abs(din[0] * dout[1] - din[1] * dout[0])
            dot = din[0] * dout[0] + din[1] * dout[1]
            self.assertLess(cross, 1e-3, f"nó {k} com bico (cross={cross:.4f})")
            self.assertGreater(dot, 0.0, f"nó {k} com tangente invertida")

    def test_min_dist_controls_density(self):
        # --min-dist é a alavanca de densidade dos trechos LIVRES do pocket: menor
        # distância mínima entre âncoras ⇒ MAIS cúbicas (contorno mais justo); maior ⇒
        # menos. Não há teto de nós. Medido com line_tol_mm=0 p/ isolar a maquinaria de
        # quadrante: com primitivas ligadas (v0.10) as arestas retas da estrela viram
        # RETAS e a densidade delas deixa de depender do min-dist (ver TestPrimitiveFit).
        star = star_polygon(5, 30, 14, samples_per_edge=12)
        dense = F.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=2.0,
                                              line_tol_mm=0)
        sparse = F.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=20.0,
                                               line_tol_mm=0)
        self.assertGreater(len(dense), len(sparse))    # menos distância ⇒ mais nós
        # mesmo denso, TODO nó continua suave (G1).
        m = len(dense)
        for k in range(m):
            a, b = dense[k], dense[(k + 1) % m]
            din = G._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))
            dout = G._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))
            self.assertLess(abs(din[0] * dout[1] - din[1] * dout[0]), 1e-3)

    def test_min_dist_default_is_ten(self):
        # A densidade do pocket é controlada só por --min-dist (default 10 mm); o teto de
        # nós (MAX_NODES) foi removido.
        self.assertEqual(FA.ANCHOR_MIN_DIST_MM, 10.0)
        self.assertFalse(any(hasattr(m, "MAX_NODES") for m in (F, FA, FC, FP)))

    def test_quadrant_anchors_one_per_quadrant_when_far(self):
        # Sem teto: a densidade vem só do min_dist. Com min_dist grande (≥ o tamanho de um
        # quadrante) cada setor cabe 1 âncora — a extremidade mais externa.
        shape = rounded_rect(50, 34, 8, n=80)
        rp = G.resample_uniform(shape, 0.4, closed=True)
        idx = FA._quadrant_anchors(rp, min_dist_mm=40.0)
        self.assertEqual(len(idx), 4)
        xs = [p[0] for p in rp]; ys = [p[1] for p in rp]
        cx = 0.5 * (min(xs) + max(xs)); cy = 0.5 * (min(ys) + max(ys))
        quads = {(rp[i][0] >= cx, rp[i][1] >= cy) for i in idx}
        self.assertEqual(len(quads), 4)            # uma âncora em cada quadrante

    def test_quadrant_anchors_min_distance(self):
        # RESTRIÇÃO: âncoras do MESMO quadrante ficam a ≥ min_dist_mm (parametrizável,
        # default 10). min_dist maior → menos (ou igual) âncoras.
        self.assertEqual(FA.ANCHOR_MIN_DIST_MM, 10.0)
        shape = rounded_rect(60, 40, 8, n=120)
        rp = G.resample_uniform(shape, 0.4, closed=True)
        xs = [p[0] for p in rp]; ys = [p[1] for p in rp]
        cx = 0.5 * (min(xs) + max(xs)); cy = 0.5 * (min(ys) + max(ys))
        for md in (5.0, 10.0, 20.0):
            idx = FA._quadrant_anchors(rp, min_dist_mm=md)
            by_q = {}
            for i in idx:
                by_q.setdefault((rp[i][0] >= cx, rp[i][1] >= cy), []).append(rp[i])
            for q, ps in by_q.items():
                for a in range(len(ps)):
                    for b in range(a + 1, len(ps)):
                        d = math.hypot(ps[a][0] - ps[b][0], ps[a][1] - ps[b][1])
                        self.assertGreaterEqual(d, md - 1e-6, f"quad {q}: {d:.2f} < {md}")
        self.assertLessEqual(len(FA._quadrant_anchors(rp, min_dist_mm=20.0)),
                             len(FA._quadrant_anchors(rp, min_dist_mm=5.0)))

    def test_pocket_contains_piece(self):
        # OBJETIVO do modo encaixe: o pocket CONTÉM a peça (coverage ~1), em várias
        # densidades de min_dist. Vale p/ formas convexas e côncavas (a estrela é côncava —
        # o pocket faz a ponte sobre os vales, contendo tudo).
        for shape in (regular_polygon(120, 20), star_polygon(5, 30, 14), rounded_rect(50, 34, 8)):
            for md in (12.0, 6.0, 2.0):
                cub = F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=md)
                self.assertGreaterEqual(C.coverage(G.flatten_beziers(cub, seg=40), shape), 0.99)

    def test_pocket_near_object_size(self):
        # O pocket FICA JUSTO: nunca encolhe além da tolerância de penetração
        # (`POCKET_EPS_MM` — pode TOCAR/cortar de leve, não some p/ dentro). Garante o
        # "firme": não vira um contorno muito menor que a peça. Formas arredondadas.
        margin = F.POCKET_EPS_MM + 0.15
        for shape in (regular_polygon(120, 20), rounded_rect(50, 34, 8)):
            tw, th = G.size(shape)
            for md in (12.0, 6.0, 2.0):
                flat = G.flatten_beziers(
                    F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=md), seg=40)
                pw, ph = G.size(flat)
                self.assertGreaterEqual(pw, tw - margin)     # não encolhe além da tolerância
                self.assertGreaterEqual(ph, th - margin)

    def test_pocket_eps_param_default_and_tighter(self):
        # `pocket_eps` é a penetração tolerada (mm) do modo POCKET, exposta como parâmetro
        # (e flag --pocket-eps). Default = POCKET_EPS_MM; menor eps corta MENOS a peça →
        # cobertura nunca menor (contém ≥). Segue contendo a peça.
        self.assertEqual(F.POCKET_EPS_MM, 0.5)
        shape = rounded_rect(50, 34, 8)
        cov = {}
        for eps in (0.0, 0.5):
            cub = F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=6.0, pocket_eps=eps)
            cov[eps] = C.coverage(G.flatten_beziers(cub, seg=40), shape)
            self.assertGreaterEqual(cov[eps], 0.99)           # ainda contém a peça
        self.assertGreaterEqual(cov[0.0], cov[0.5] - 1e-9)    # eps menor não contém menos


class TestProtrusionAnchors(unittest.TestCase):
    """Saliência no MEIO de uma aresta (ressalto lateral): o seletor radial por
    quadrante a ignora (não é 'externa ao centro' como os cantos). Uma âncora de
    CONVEXIDADE local tem de fixá-la, senão a cúbica suave arredonda por cima dela."""

    def test_protrusion_anchor_lands_on_bump_tip(self):
        # Há ≥1 âncora de saliência e a mais próxima cai na ponta do ressalto (x≈34, y≈0).
        rp = G.resample_uniform(rect_with_right_bump(bump=4.0), 0.4, closed=True)
        idx = FA._protrusion_anchors(rp, FA.PROTRUSION_DEV_MM)
        self.assertGreaterEqual(len(idx), 1)
        nearest = min(math.hypot(rp[i][0] - 34.0, rp[i][1] - 0.0) for i in idx)
        self.assertLess(nearest, 2.0)

    def test_no_protrusion_on_smooth_shape(self):
        # Curvatura suave/uniforme (círculo) não gera saliências espúrias — só PICOS
        # locais (proeminência acima da vizinhança) contam, não a curvatura de fundo.
        rp = G.resample_uniform(regular_polygon(240, 25), 0.4, closed=True)
        self.assertEqual(FA._protrusion_anchors(rp, FA.PROTRUSION_DEV_MM), [])

    def test_pocket_captures_side_bump(self):
        # O pocket ALCANÇA o ressalto: cobertura alta e a borda direita chega à ponta
        # (x≈34), contendo a peça.
        shape = rect_with_right_bump(bump=4.0)
        cub = F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=4.0)
        flat = G.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(C.coverage(flat, shape), 0.99)
        self.assertGreater(max(x for x, _ in flat), 34.0 - 1.0)

    def test_bump_pocket_all_nodes_smooth(self):
        # Mesmo com a âncora de saliência, todo nó continua G1 (sem bico/cusp).
        cub = F.fit_closed_beziers_anchored(rect_with_right_bump(bump=4.0),
                                            smooth_mm=1.0, min_dist_mm=4.0)
        m = len(cub)
        self.assertGreater(m, 2)
        for k in range(m):
            a, b = cub[k], cub[(k + 1) % m]
            din = G._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))
            dout = G._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))
            self.assertLess(abs(din[0] * dout[1] - din[1] * dout[0]), 1e-3,
                            f"nó {k} com bico")


class TestPrimitiveFit(unittest.TestCase):
    """v0.10: detecção de PRIMITIVAS (retas e arcos) no contorno reamostrado, antes das
    âncoras. Aresta reta vira UMA reta (corda deslocada p/ fora pela contenção), canto
    vira arco tangente; âncoras internas às primitivas são suprimidas — compressão
    'CAD-like' do pocket. `--line-tol 0` desliga tudo (caminho legado)."""

    W, H, R = 80.0, 50.0, 5.0

    def _rp(self, shape, step=0.4):
        return G.resample_uniform(shape, step, closed=True)

    def test_default_constants(self):
        # Flags nascem com default (CLI: --line-tol / --arc-tol); 0 desliga.
        self.assertEqual(FP.LINE_TOL_MM, 0.3)
        self.assertEqual(FP.ARC_TOL_MM, 0.3)
        self.assertEqual(FP.LINE_MIN_MM, 5.0)

    def test_detect_lines_on_rounded_rect(self):
        # Retângulo arredondado: exatamente 4 retas (uma por lado, colineares fundidas),
        # cada uma cobrindo ~o trecho reto do lado (lado − 2r − recuo das pontas).
        rp = self._rp(rounded_rect(self.W, self.H, self.R, n=40))
        runs = FP._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        self.assertEqual(len(runs), 4)
        n = len(rp)
        for (i0, i1) in runs:
            a, b = rp[i0 % n], rp[i1 % n]
            u = G._unit((b[0] - a[0], b[1] - a[1]))
            self.assertGreater(max(abs(u[0]), abs(u[1])), 0.999)   # eixo-alinhada
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            side = self.W if abs(u[0]) > 0.5 else self.H
            self.assertGreater(L, side - 2 * self.R - 4.5)         # cobre o trecho reto
            self.assertLess(L, side - 2 * self.R + 2.5)            # ~não invade os cantos

    def test_no_lines_on_circle(self):
        # Círculo: a corda passaria na tolerância em trechos curtos, mas o VETO por
        # círculo (um círculo de raio plausível ajusta melhor) rejeita — círculo não
        # vira polígono.
        rp = self._rp(regular_polygon(360, 25.0))
        self.assertEqual(FP._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0), [])

    def test_detect_arcs_on_corners(self):
        # Os vãos entre as retas do retângulo arredondado viram ARCOS de raio ≈ r.
        rp = self._rp(rounded_rect(self.W, self.H, self.R, n=40))
        lines = FP._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        arcs = FP._detect_arc_runs(rp, 0.4, lines, tol_mm=0.3)
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            self.assertGreater(a[4], self.R - 1.5)                 # raio ≈ r do canto
            self.assertLess(a[4], self.R + 3.0)

    def test_arcs_cover_circle_without_lines(self):
        # Sem retas, o contorno inteiro é um vão único: círculo → arcos com raio ≈ r.
        rp = self._rp(regular_polygon(240, 20.0))
        arcs = FP._detect_arc_runs(rp, 0.4, [], tol_mm=0.3)
        self.assertGreaterEqual(len(arcs), 1)
        for a in arcs:
            self.assertAlmostEqual(a[4], 20.0, delta=1.0)

    def test_straight_edge_is_straight_and_contained(self):
        # O fit completo emite a aresta reta como cúbica DEGENERADA (na corda): os
        # pontos do miolo da aresta inferior ficam numa reta (spread ≤ 0.05 mm) que
        # NUNCA corta a peça p/ dentro. E o pocket segue contendo a peça.
        shape = rounded_rect(self.W, self.H, self.R, n=40)
        cub = F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=6.0)
        flat = G.flatten_beziers(cub, seg=40)
        mid = [pt for pt in flat if abs(pt[0]) <= 20.0 and pt[1] < -self.H / 2 + 2.0]
        self.assertGreater(len(mid), 4)
        ys = [pt[1] for pt in mid]
        self.assertLess(max(ys) - min(ys), 0.08)                   # reto de verdade
        self.assertGreaterEqual(min(ys), -self.H / 2 - 0.5)        # perto da aresta
        self.assertLessEqual(max(ys), -self.H / 2 + 1e-6)          # nunca DENTRO da peça
        self.assertGreaterEqual(C.coverage(flat, shape), 0.99)

    def test_primitives_reduce_nodes(self):
        # A compressão entrega: com primitivas, MENOS nós que o caminho legado na mesma
        # densidade (as âncoras internas às retas/arcos somem).
        shape = rounded_rect(self.W, self.H, self.R, n=40)
        prim = F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=4.0)
        legacy = F.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=4.0,
                                               line_tol_mm=0)
        self.assertLess(len(prim), len(legacy))

    def test_primitive_fit_all_nodes_smooth(self):
        # O recuo das pontas das retas deixa um vão curvo em cada canto → a junção
        # reta↔arco continua G1 (tangente = direção da primitiva) em TODO nó.
        cub = F.fit_closed_beziers_anchored(rounded_rect(self.W, self.H, self.R, n=40),
                                            smooth_mm=1.0, min_dist_mm=6.0)
        m = len(cub)
        self.assertGreater(m, 2)
        for k in range(m):
            a, b = cub[k], cub[(k + 1) % m]
            din = G._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))
            dout = G._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))
            self.assertLess(abs(din[0] * dout[1] - din[1] * dout[0]), 1e-3,
                            f"nó {k} com bico")

    def test_line_tol_zero_matches_legacy_path(self):
        # `line_tol_mm=0` reproduz o caminho legado: mesmíssimas cúbicas que a
        # seleção por quadrante+saliência sem primitivas.
        star = star_polygon(5, 30, 14, samples_per_edge=12)
        a = F.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=6.0,
                                          line_tol_mm=0, arc_tol_mm=0)
        b = F.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=6.0,
                                          line_tol_mm=0, arc_tol_mm=0.3)
        self.assertEqual(a, b)                     # arc_tol é inerte com line_tol=0


class TestGeometryPriors(unittest.TestCase):
    """v0.13 (campo --describe da skill /ptoo): priors de GEOMETRIA declarados pelo
    usuário viram restrição. `--corner-radius R`: arco detectado com raio perto de R é
    REFIT com raio FIXO (o canto sai com o raio MEDIDO pelo usuário, não o estatístico).
    `--shape rect`: modelo paramétrico — retângulo verdadeiro (4 retas + 4 arcos de
    raio R tangentes, pose por minAreaRect), inflado o mínimo p/ conter a peça; se a
    silhueta não parece um retângulo (vão/inflação acima do teto), avisa e cai no
    caminho genérico."""

    W, H = 80.0, 50.0

    def _rp(self, pts, step=0.4):
        return G.resample_uniform(pts, step, closed=True)

    @staticmethod
    def _rot(pts, deg):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        return [(x * c - y * s, x * s + y * c) for (x, y) in pts]

    @staticmethod
    def _noisy(pts, amp=0.12, seed=7):
        rng = np.random.default_rng(seed)
        out = []
        for (x, y) in pts:
            d = math.hypot(x, y)
            f = 1.0 + rng.uniform(-amp, amp) / max(d, 1e-9)
            out.append((x * f, y * f))
        return out

    def _corner_pts(self, flat, keep_mm=4.4):
        # Só os pontos do ARCO do canto superior-direito (exclui as retas vizinhas).
        return [p for p in flat
                if p[0] > self.W / 2 - keep_mm and p[1] > self.H / 2 - keep_mm]

    def test_default_constants(self):
        # Priors nascem DESLIGADOS (CLI: --corner-radius / --shape) — suíte legada intacta.
        self.assertEqual(FP.CORNER_RADIUS_MM, 0.0)
        self.assertGreater(FS.SHAPE_GAP_MM, 0.0)
        self.assertGreater(FS.SHAPE_INFL_MAX_MM, 0.0)

    def test_corner_radius_snaps_detected_arcs(self):
        # Cantos segmentados com r=4.6 (a máscara come ~0.4), usuário MEDIU 5.0 → os
        # 4 arcos saem com raio EXATAMENTE 5.0 (refit de centro com raio fixo).
        rp = self._rp(rounded_rect(self.W, self.H, 4.6, n=40))
        lines = FP._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        arcs = FP._detect_arc_runs(rp, 0.4, lines, tol_mm=0.3, r_prior_mm=5.0)
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            self.assertEqual(a[4], 5.0)

    def test_corner_radius_outside_window_not_snapped(self):
        # Raio real 8 vs prior 5: fora da janela (max(1 mm, 20%)) → NÃO cola — o prior
        # não deforma cantos que claramente não são o descrito.
        rp = self._rp(rounded_rect(self.W, self.H, 8.0, n=40))
        lines = FP._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        arcs = FP._detect_arc_runs(rp, 0.4, lines, tol_mm=0.3, r_prior_mm=5.0)
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            self.assertGreater(a[4], 6.5)

    def test_corner_radius_full_fit_radius_and_containment(self):
        # Fit completo com o prior: o canto emitido tem raio ≈ 5 (não os 4.6 da
        # silhueta) e o pocket segue contendo a peça.
        piece = rounded_rect(self.W, self.H, 4.6, n=40)
        cub = F.fit_closed_beziers_anchored(piece, smooth_mm=1.0, min_dist_mm=6.0,
                                            corner_radius_mm=5.0)
        flat = G.flatten_beziers(cub, seg=40)
        corner = self._corner_pts(flat)
        self.assertGreater(len(corner), 5)
        fitc = FP._circle_fit(corner)
        self.assertIsNotNone(fitc)
        self.assertAlmostEqual(fitc[2], 5.0, delta=0.35)
        self.assertGreaterEqual(C.coverage(flat, piece, tol_mm=C.CONTAIN_TOL_MM), 0.995)

    def test_shape_rect_exact_construction(self):
        # Forma totalmente descrita: 8 cúbicas exatas (4 retas + 4 arcos de 90°),
        # tamanho colado no objeto (sem inflação) e raio de canto EXATO.
        piece = rounded_rect(self.W, self.H, 5.0, n=60)
        cub = F.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                            corner_radius_mm=5.0)
        self.assertEqual(len(cub), 8)
        flat = G.flatten_beziers(cub, seg=40)
        pw, ph = G.size(flat)
        self.assertAlmostEqual(pw, self.W, delta=0.4)
        self.assertAlmostEqual(ph, self.H, delta=0.4)
        self.assertGreaterEqual(C.coverage(flat, piece, tol_mm=C.CONTAIN_TOL_MM), 0.999)
        fitc = FP._circle_fit(self._corner_pts(flat))
        self.assertIsNotNone(fitc)
        self.assertAlmostEqual(fitc[2], 5.0, delta=0.15)

    def test_shape_rect_recovers_rotation_and_noise(self):
        # Peça torta (3°) e borda ruidosa: o minAreaRect recupera a pose e o modelo
        # continua exato — 8 cúbicas, contém a peça, área ≈ retângulo arredondado ideal.
        piece = self._rot(self._noisy(rounded_rect(self.W, self.H, 5.0, n=60)), 3.0)
        cub = F.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                            corner_radius_mm=5.0)
        self.assertEqual(len(cub), 8)
        flat = G.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(C.coverage(flat, piece, tol_mm=C.CONTAIN_TOL_MM), 0.995)
        ideal = self.W * self.H - (4.0 - math.pi) * 5.0 ** 2
        self.assertAlmostEqual(G.polygon_area(flat), ideal, delta=0.03 * ideal)

    def test_shape_rect_sharp_corners_get_min_radius(self):
        # `--corner-radius 0` (canto vivo declarado): o modelo usa MIN_RADIUS_MM —
        # imprimível (sem cantos de 90°), inflando o mínimo p/ conter o canto vivo.
        piece = self._rp(rectangle(self.W, self.H), step=0.4)
        cub = F.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                            corner_radius_mm=0.0)
        self.assertEqual(len(cub), 8)
        flat = G.flatten_beziers(cub, seg=40)
        fitc = FP._circle_fit(self._corner_pts(flat, keep_mm=C.MIN_RADIUS_MM - 0.2))
        self.assertIsNotNone(fitc)
        self.assertAlmostEqual(fitc[2], C.MIN_RADIUS_MM, delta=0.3)
        self.assertGreaterEqual(C.coverage(flat, piece, tol_mm=C.CONTAIN_TOL_MM), 0.995)

    def test_shape_rect_falls_back_when_piece_is_not_rect(self):
        # Círculo ⌀50 "descrito" como retângulo: o vão modelo→peça estoura o teto →
        # AVISO (código shape_fallback) e caminho genérico (que segue contendo a peça).
        piece = regular_polygon(240, 25.0)
        with diag.collect() as notes:
            cub = F.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                                corner_radius_mm=5.0)
        self.assertIn("shape_fallback", [n.code for n in notes])
        self.assertNotEqual(len(cub), 8)
        flat = G.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(C.coverage(flat, piece, tol_mm=C.CONTAIN_TOL_MM), 0.99)


    def test_shape_report_is_none_on_fallback(self):
        # Peça que não bate com a forma declarada: cai no genérico e o relato diz isso
        # (None) — o CLI imprime "shape FALLBACK" a partir DAQUI, não de um global.
        piece = regular_polygon(240, 25.0)
        with contextlib.redirect_stderr(io.StringIO()):
            _cub, rep = F.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                                      corner_radius_mm=5.0,
                                                      return_report=True)
        self.assertIsNone(rep["shape"])


class TestPreserveSpikes(unittest.TestCase):
    """Espigão convexo FINO e real (caso 'gancho da trena', v0.6): o low-pass do
    `smooth_mm` RECUA a ponta antes da seleção de âncoras — o piso de contenção nasce
    sem ela e o pocket corta o topo do espigão SEM nenhum aviso (o `contém` mal se move).
    `_preserve_spikes` reinjeta na curva suavizada os trechos crus em torno de picos com
    proeminência ≥ PROTRUSION_DEV_MM (ruído sub-mm não tem proeminência → intacto)."""

    def test_preserve_spikes_restores_thin_spike_tip(self):
        # Pino de 1 mm de largura × 5 mm (ponta em x=35): o low-pass 2.5 mm recua a
        # ponta ≥ 0.3 mm; o preserve devolve a extremidade CRUA.
        raw = G.resample_uniform(rect_with_right_bump(bump=5.0, half=0.5), 0.15, closed=True)
        sm = G.lowpass_closed(raw, win_mm=2.5, step=0.15)
        raw_tip = max(x for x, _ in raw)
        self.assertLess(max(x for x, _ in sm), raw_tip - 0.3)      # premissa: recuou
        kept = FA._preserve_spikes(raw, sm, span_mm=1.5)
        self.assertGreaterEqual(max(x for x, _ in kept), raw_tip - 0.05)

    def test_preserve_spikes_noop_on_smooth_shape(self):
        # Curvatura macro uniforme (cantos arredondados): proeminência ~0 → NENHUM ponto
        # restaurado, o suavizado volta intacto (o preserve não desfaz o smooth-mm).
        raw = G.resample_uniform(rounded_rect(60, 44, 8), 0.15, closed=True)
        sm = G.lowpass_closed(raw, win_mm=8.0, step=0.15)
        self.assertEqual(FA._preserve_spikes(raw, sm, span_mm=10.0), sm)

    def test_pocket_wraps_thin_spike(self):
        # Ponta-a-ponta do ajuste: o POCKET alcança a ponta CRUA do pino (x=20) em vez
        # de cortá-la pela versão recuada do low-pass — e contém a peça.
        shape = rect_with_right_bump(w=30.0, h=24.0, bump=5.0, half=0.5)
        cub = F.fit_closed_beziers_anchored(shape, smooth_mm=2.5, min_dist_mm=1.5)
        flat = G.flatten_beziers(cub, seg=40)
        self.assertGreater(max(x for x, _ in flat), 19.7)          # ponta em x=20
        self.assertGreaterEqual(C.coverage(flat, shape), 0.999)


def notched_bar(w=40.0, h=12.0, r=1.5, pitch=4.0):
    """Barra CCW com uma fileira de entalhes semicirculares de raio `r` no topo e dentes
    VIVOS de `pitch` − 2r mm entre eles: o lado pequeno do medidor de raios
    (samples/radius_finder.jpg, entalhes de 1 a 4 mm)."""
    pts = [(0.0, 0.0), (w, 0.0), (w, h)]
    for c in np.arange(w - pitch, 0.0, -pitch):          # topo, da direita p/ a esquerda
        pts.append((c + r, h))
        for k in range(1, 24):                           # desce para dentro da peça
            a = -math.pi * k / 24
            pts.append((c + r * math.cos(a), h + r * math.sin(a)))
        pts.append((c - r, h))
    pts.append((0.0, h))
    return pts


class TestSplitUntilContained(unittest.TestCase):
    """Entalhe-dente-entalhe entre duas âncoras não cabe numa cúbica: a de menor penetração
    cortava 1 mm do dente do medidor de raios. `_contained_split` divide o trecho onde a
    cúbica penetra (o nó novo na borda do piso) até ela conter a peça — e também onde ela
    estufa para longe da peça (o pocket folgado)."""

    def test_the_pocket_does_not_cut_the_teeth(self):
        # entalhes de 1 mm a cada 4 mm: uma cúbica por trecho cortava 1,6 mm dos dentes;
        # dividida, a curva contém a silhueta suavizada e sobra só o recuo do próprio low-pass
        # na ponta (~0,5 mm com smooth 2,5 — a alavanca é o `smooth_mm`), com 1 nó a mais
        shape = notched_bar(r=1.0, pitch=4.0)
        with unittest.mock.patch.multiple(FC, SPLIT_PEN_MM=1e9, SPLIT_BULGE_MM=1e9):
            one = F.fit_closed_beziers_anchored(shape, smooth_mm=2.5, min_dist_mm=10.0)
        self.assertGreater(C.max_cut(G.flatten_beziers(one, seg=40), shape)[0], 1.0)
        cub = F.fit_closed_beziers_anchored(shape, smooth_mm=2.5, min_dist_mm=10.0)
        cut, at = C.max_cut(G.flatten_beziers(cub, seg=40), shape)
        self.assertLess(cut, 0.6, f"cut {cut:.2f} mm at {at}")
        self.assertLessEqual(len(cub), len(one) + 4)          # poucos nós a mais

    def test_a_smooth_part_gains_no_node(self):
        shape = rounded_rect(60, 44, 8)
        with unittest.mock.patch.multiple(FC, SPLIT_PEN_MM=1e9, SPLIT_BULGE_MM=1e9):
            before = F.fit_closed_beziers_anchored(shape, min_dist_mm=10.0)
        self.assertEqual(len(F.fit_closed_beziers_anchored(shape, min_dist_mm=10.0)),
                         len(before))

    # o trecho de baixo do conector de áudio do Pi (F9.4, medido): a tangente da âncora final
    # vem do canto do conector e aponta para cima; a cúbica que honra as duas tangentes estufa
    # 1,09 mm para fora do contorno — não corta, mas o pocket fica 1 mm folgado ali
    PI_JACK = ([(125.25, -99.4), (125.42, -99.76), (125.68, -100.06), (126.2, -100.23),
                (126.6, -100.21), (127.0, -100.19), (127.4, -100.18), (127.8, -100.19),
                (128.2, -100.23)], (0.593, -0.805), (-0.877, -0.481))

    def test_a_cubic_that_bulges_away_from_the_part_is_split(self):
        pts, t1, t2 = self.PI_JACK
        # o piso (a silhueta sem o low-pass) tem o canto vivo do conector abaixo do contorno
        floor = [(125.25, -99.4), (125.4, -100.3), (128.2, -100.3), (128.2, -95.0), (125.25, -95.0)]
        field = FC._floor_field(floor, 0.0, 12.0)
        one = FC._one_cubic_contained(self.PI_JACK, field, 0.05)
        self.assertGreater(FC._max_bulge(one, pts)[0], 1.0)
        parts = FC._contained_split(self.PI_JACK, field, 0.05)
        self.assertGreater(len(parts), 1)
        self.assertLess(max(FC._max_bulge(b, pts)[0] for b in parts), FC.SPLIT_BULGE_MM)
        self.assertLessEqual(FC._beziers_max_penetration(parts, field),
                             max(0.05, FC.SPLIT_PEN_MM))

    def test_a_split_knot_sits_on_the_floor_edge(self):
        # o low-pass recua a ponta do dente: o nó novo é empurrado para FORA até a borda
        field = FC._floor_field(rectangle(10, 10), 0.0, 12.0)
        q = FC._to_floor_edge((4.0, 0.0), (0.0, 1.0), field)    # 1 mm dentro da borda x=5
        self.assertAlmostEqual(q[0], 5.0, delta=0.15)
        self.assertEqual(FC._depth_at(field, q), 0.0)


class TestSelfIntersectionGuard(unittest.TestCase):
    """v0.4 Etapa 0 — contorno SIMPLES (sem auto-sobreposição). Um caminho fechado que se
    cruza tem dentro/fora ambíguo → pocket inválido p/ o boolean a jusante."""

    LOOP = ((0.0, 0.0), (6.0, 2.0), (-4.0, 2.0), (2.0, 0.0))   # handles cruzados → laço

    ARC = ((0.0, 0.0), (1.0, 2.0), (3.0, 2.0), (4.0, 0.0))     # arco simples

    def test_repair_removes_crossings(self):
        # Contorno fechado CONECTADO (pontas encadeadas) com um trecho laçado fica SIMPLES
        # após o reparo global — os demais lados são retas e não se cruzam.
        def lin(p0, p3):
            return (p0, (p0[0] + (p3[0] - p0[0]) / 3, p0[1] + (p3[1] - p0[1]) / 3),
                    (p0[0] + 2 * (p3[0] - p0[0]) / 3, p0[1] + 2 * (p3[1] - p0[1]) / 3), p3)
        cubics = [self.LOOP, lin((2, 0), (2, -4)), lin((2, -4), (0, -4)), lin((0, -4), (0, 0))]
        self.assertIn(0, F._self_intersecting_indices(cubics))   # laço presente antes
        fixed = F._repair_self_intersections(cubics)
        self.assertEqual(F._self_intersecting_indices(fixed), set())


class TestSymmetrizeBeziers(unittest.TestCase):
    """Espelhamento de Béziers no eixo de simetria. Com >2 cruzamentos do eixo o lado
    mantido tem 2+ arcos e cada arco+espelho fecharia um LAÇO separado (multi-contorno:
    furo/componentes) — não existe caminho único fiel. O correto é RECUSAR (devolver o
    contorno original intacto, com aviso), não descartar arcos silenciosamente."""

    def test_two_crossings_still_mirrored_and_closed(self):
        # Regressão do caminho feliz: quadrado (2 cruzamentos) → resultado fechado,
        # simétrico e com a área preservada.
        ring = _ring_from_polygon([(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)])
        out = FY.symmetrize_beziers(ring, "vertical", 0.0)
        self.assertGreater(len(out), 0)
        m = len(out)
        for k in range(m):                       # encadeado e fechado (p3 == próximo p0)
            a, b = out[k], out[(k + 1) % m]
            self.assertAlmostEqual(a[3][0], b[0][0], places=6)
            self.assertAlmostEqual(a[3][1], b[0][1], places=6)
        flat = G.flatten_beziers(out, seg=8)
        mirror = [(-x, y) for (x, y) in flat]
        self.assertGreaterEqual(C.coverage(flat, mirror, ppm=16.0), 0.99)   # simétrico
        self.assertAlmostEqual(G.polygon_area(flat), 100.0, delta=2.0)      # área mantida

    def test_four_crossings_falls_back_to_original(self):
        # Retângulo com FENDA pela esquerda atravessando o eixo (x=0 cruzado 4 vezes:
        # y=±10 e y=±2): o lado direito tem 2 arcos (externo + fenda). Antes, só o 1º
        # arco sobrevivia e o resto era DESCARTADO (contorno mutilado); agora devolve o
        # contorno ORIGINAL intacto (fallback com aviso).
        slot = [(-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0),
                (-10.0, 2.0), (4.0, 2.0), (4.0, -2.0), (-10.0, -2.0)]
        ring = _ring_from_polygon(slot)
        out = FY.symmetrize_beziers(ring, "vertical", 0.0)
        self.assertEqual(out, ring)              # intacto — nada descartado


class TestCubicRoots(unittest.TestCase):
    def test_double_root_found_despite_float_rounding(self):
        # (t−1/3)²·(t−0.8): o det do cúbico deprimido é 0 MATEMATICAMENTE, mas o float
        # arredonda p/ ±2e-19. A comparação exata `det == 0` caía no ramo de raiz única
        # quando o erro dava positivo e PERDIA a raiz dupla (medido: só 0.8 voltava) —
        # em symmetrize_beziers isso pulava um cruzamento tangente do eixo. Com
        # tolerância relativa, as duas raízes distintas saem sempre.
        r_dbl, r_simple = 1.0 / 3.0, 0.8
        B = -(2 * r_dbl + r_simple)
        C = r_dbl * r_dbl + 2 * r_dbl * r_simple
        D = -r_dbl * r_dbl * r_simple
        roots = FY.cubic_roots(1.0, B, C, D)
        self.assertTrue(any(abs(t - r_dbl) < 1e-6 for t in roots), f"raiz dupla ausente: {roots}")
        self.assertTrue(any(abs(t - r_simple) < 1e-6 for t in roots), f"raiz simples ausente: {roots}")

    def test_three_distinct_roots_unchanged(self):
        # Regressão do ramo trigonométrico: 3 raízes reais distintas em [0,1].
        rr = (0.2, 0.5, 0.9)
        B = -(rr[0] + rr[1] + rr[2])
        C = rr[0] * rr[1] + rr[0] * rr[2] + rr[1] * rr[2]
        D = -rr[0] * rr[1] * rr[2]
        roots = sorted(FY.cubic_roots(1.0, B, C, D))
        self.assertEqual(len(roots), 3)
        for got, want in zip(roots, rr):
            self.assertAlmostEqual(got, want, places=9)


if __name__ == "__main__":
    unittest.main()
