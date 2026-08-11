#!/usr/bin/env python3
# =============================================================================
# test_photo_to_outline.py — suíte TDD do tooling foto → contorno
# -----------------------------------------------------------------------------
# Três níveis (ver docs/design.md):
#   A. Unidade  — funções puras de polígono/escala/homografia (sem imagem).
#   B. Sintético — cena ArUco gerada por numpy; rectify() retifica em mm/aborta.
#   C. Ponta-a-ponta — contorno tirado DIRETAMENTE de thermpro.jpg (foto na base
#      ArUco, sem referência à mão): escala via marcadores, encaixe/limpeza/curvas.
#
# Rodar: .venv/Scripts/python tests/run_image_tests.py
# =============================================================================

import contextlib
import io
import math
import os
import sys
import unittest

import numpy as np

# Importa o módulo sob teste (photo_to_outline.py).
THIS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(THIS)   # raiz do projeto (pai de tests/)
sys.path.insert(0, ROOT)

import photo_to_outline as P  # noqa: E402
import calibration_target as CT  # noqa: E402

THERMPRO_JPG = os.path.join(ROOT, "thermpro.jpg")
# Entrada do --traced (v0.19/v0.22): a MESMA peça de thermpro.jpg, contornada a caneta
# sobre a base e escaneada — não é um par a registrar, é a outra FONTE de geometria.
THERMPRO_TRACED_JPG = os.path.join(ROOT, "thermpro_traced.jpg")


# -----------------------------------------------------------------------------
# Helpers de teste
# -----------------------------------------------------------------------------
def regular_polygon(n, r, cx=0.0, cy=0.0):
    return [(cx + r * math.cos(2 * math.pi * k / n),
             cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def rectangle(w, h, cx=0.0, cy=0.0):
    return [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
            (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]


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


# =============================================================================
# A. UNIDADE — funções puras
# =============================================================================
class TestPolygonBasics(unittest.TestCase):
    def test_signed_area_ccw_positive(self):
        # Retângulo CCW → área com sinal positiva = +w*h.
        a = P.signed_area(rectangle(4, 2))
        self.assertAlmostEqual(a, 8.0, places=6)

    def test_signed_area_cw_negative(self):
        a = P.signed_area(list(reversed(rectangle(4, 2))))
        self.assertAlmostEqual(a, -8.0, places=6)

    def test_polygon_area_absolute(self):
        self.assertAlmostEqual(P.polygon_area(list(reversed(rectangle(4, 2)))), 8.0, places=6)

    def test_ensure_ccw(self):
        cw = list(reversed(rectangle(4, 2)))
        self.assertGreater(P.signed_area(P.ensure_ccw(cw)), 0)
        ccw = rectangle(4, 2)
        self.assertGreater(P.signed_area(P.ensure_ccw(ccw)), 0)

    def test_bbox_and_size(self):
        pts = rectangle(10, 4, cx=5, cy=-3)
        self.assertEqual(P.bbox(pts), (0.0, -5.0, 10.0, -1.0))
        w, h = P.size(pts)
        self.assertAlmostEqual(w, 10.0)
        self.assertAlmostEqual(h, 4.0)

    def test_is_closed_and_dedup(self):
        pts = rectangle(4, 2)
        self.assertFalse(P.is_closed(pts))
        closed = pts + [pts[0]]
        self.assertTrue(P.is_closed(closed))
        self.assertEqual(len(P.dedup_closing_point(closed)), len(pts))


class TestSimplifyAndSmooth(unittest.TestCase):
    def test_douglas_peucker_removes_colinear(self):
        # Pontos colineares extra devem sumir, preservando os cantos.
        pts = [(0, 0), (1, 0), (2, 0), (3, 0), (3, 3), (0, 3)]
        out = P.douglas_peucker(pts, eps=0.01)
        self.assertLess(len(out), len(pts))
        # bbox preservada
        self.assertEqual(P.bbox(out), P.bbox(pts))

    def test_chaikin_reduces_max_corner_sharpness(self):
        # Quadrado tem cantos de 90°; Chaikin deve abrir o ângulo mínimo.
        sq = rectangle(10, 10)
        before = min(P.corner_angles(sq, closed=True))
        after = min(P.corner_angles(P.chaikin(sq, iterations=3, closed=True), closed=True))
        self.assertGreater(after, before)

    def test_chaikin_keeps_polygon_closed_and_ccw(self):
        sq = P.ensure_ccw(rectangle(10, 10))
        out = P.chaikin(sq, iterations=2, closed=True)
        self.assertGreater(P.signed_area(out), 0)

    def test_corner_radii_small_at_sharp_corner(self):
        # Num quadrado os 4 cantos têm raio osculador pequeno; lados ~infinito.
        sq = P.resample_uniform(rectangle(20, 20), step=2.0, closed=True)
        self.assertLess(P.min_corner_radius(sq), 2.0)

    def test_enforce_min_radius(self):
        sq = P.resample_uniform(rectangle(40, 40), step=1.0, closed=True)
        r_min = 3.0
        out = P.enforce_min_radius(sq, r_min=r_min, closed=True)
        # tolerância: a discretização do arco deixa o raio osculador ~r_min
        self.assertGreaterEqual(P.min_corner_radius(out), r_min * 0.8)

    def test_resample_uniform_spacing(self):
        out = P.resample_uniform(rectangle(10, 10), step=1.0, closed=True)
        d = []
        for i in range(len(out)):
            x0, y0 = out[i]
            x1, y1 = out[(i + 1) % len(out)]
            d.append(math.hypot(x1 - x0, y1 - y0))
        self.assertLess(max(d), 1.5)


class TestFitAndSmoothness(unittest.TestCase):
    def test_coverage_full_when_contained(self):
        outer = rectangle(20, 20)
        inner = rectangle(10, 10)
        self.assertAlmostEqual(P.coverage(outer, inner), 1.0, places=2)

    def test_coverage_partial_when_poking_out(self):
        outer = rectangle(20, 20)
        inner = rectangle(30, 4)  # transborda nas laterais
        self.assertLess(P.coverage(outer, inner), 0.8)

    def test_roughness_zero_for_smooth_circle(self):
        circ = regular_polygon(360, 20)
        self.assertLess(P.boundary_roughness(circ, win_mm=2.0), 0.05)

    def test_roughness_high_for_jagged(self):
        # Dente-de-serra sobre um círculo: aspereza deve ser claramente alta.
        jag = []
        for k in range(360):
            r = 20 + (0.8 if k % 2 else -0.8)
            ang = 2 * math.pi * k / 360
            jag.append((r * math.cos(ang), r * math.sin(ang)))
        self.assertGreater(P.boundary_roughness(jag, win_mm=2.0), 0.3)


class TestBezierFit(unittest.TestCase):
    def test_fits_circle_with_few_curves(self):
        # Um círculo cabe em poucas cúbicas e o ajuste é fiel.
        circ = regular_polygon(120, 20)
        cub = P.fit_closed_beziers(circ, tol=0.1)
        self.assertLessEqual(len(cub), 12)
        flat = P.flatten_beziers(cub, seg=16)
        # erro radial pequeno
        errs = [abs(math.hypot(x, y) - 20) for (x, y) in flat]
        self.assertLess(max(errs), 0.3)

    def test_bezier_point_endpoints(self):
        bez = ((0, 0), (1, 2), (2, 2), (3, 0))
        self.assertEqual(P.bezier_point(bez, 0.0), (0, 0))
        self.assertEqual(P.bezier_point(bez, 1.0), (3, 0))

    def test_corner_detected_on_square(self):
        rp = P.resample_uniform(rectangle(40, 40), 0.5, closed=True)
        corners = P._corner_indices(rp, angle_thresh=40, win=3)
        self.assertEqual(len(corners), 4)


class TestAnchoredFit(unittest.TestCase):
    """Ajuste ANCORADO NAS EXTREMIDADES (ideia: fixar os pontos mais distantes do
    objeto garante que ele cabe; traçar o resto suave evita viradas bruscas)."""

    def test_douglas_peucker_idx_keeps_corners(self):
        # Quadrado com pontos colineares: RDP-idx mantém só os 4 cantos.
        pts = [(0, 0), (1, 0), (2, 0), (3, 0), (3, 1), (3, 2), (3, 3),
               (2, 3), (1, 3), (0, 3), (0, 2), (0, 1)]
        keep = P.douglas_peucker_idx(pts, eps=0.01)
        corners = {(0, 0), (3, 0), (3, 3), (0, 3)}
        self.assertTrue(corners.issubset({pts[i] for i in keep}))
        self.assertLessEqual(len(keep), 6)

    def test_hull_anchors_are_dominant_extremities(self):
        # Retângulo amostrado: as âncoras (extremidades dominantes) ≈ 4 cantos.
        rp = P.resample_uniform(rectangle(60, 30), 0.5, closed=True)
        idx = P.hull_anchor_indices(rp, simplify_mm=2.0)
        self.assertGreaterEqual(len(idx), 4)
        self.assertLessEqual(len(idx), 8)

    def test_anchored_contains_with_few_smooth_nodes(self):
        # Forma convexa (círculo): o ajuste ancorado a contém com poucas cúbicas
        # suaves e nunca corta para dentro (a peça cabe).
        circ = regular_polygon(120, 20)
        cub = P.fit_closed_beziers_anchored(circ, smooth_mm=2.0, simplify_mm=2.0)
        self.assertGreater(len(cub), 0)
        self.assertLess(len(cub), 20)                      # poucos nós
        flat = P.flatten_beziers(cub, seg=24)
        self.assertGreaterEqual(P.coverage(flat, circ), 0.985)   # cabe
        self.assertLess(P.boundary_roughness(flat, 2.0), 0.1)    # suave

    def test_anchored_fewer_nodes_when_simplified_more(self):
        # Mais simplificação do fecho → menos âncoras → menos (ou igual) nós.
        circ = regular_polygon(160, 25)
        few = P.fit_closed_beziers_anchored(circ, smooth_mm=2.0, simplify_mm=4.0)
        many = P.fit_closed_beziers_anchored(circ, smooth_mm=2.0, simplify_mm=1.0)
        self.assertLessEqual(len(few), len(many))

    def test_anchored_all_nodes_smooth(self):
        # TODO nó (junção entre cúbicas consecutivas, incl. o fechamento) é SUAVE:
        # a tangente que chega e a que sai são colineares (sem bico/cusp).
        cub = P.fit_closed_beziers_anchored(regular_polygon(160, 25),
                                            smooth_mm=2.0, simplify_mm=2.0)
        self.assertGreater(len(cub), 2)
        m = len(cub)
        for k in range(m):
            a, b = cub[k], cub[(k + 1) % m]          # 'a' termina onde 'b' começa
            din = P._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))   # chega (p3 - c2)
            dout = P._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))  # sai  (c1 - p0)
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
        dense = P.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=2.0,
                                              line_tol_mm=0)
        sparse = P.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=20.0,
                                               line_tol_mm=0)
        self.assertGreater(len(dense), len(sparse))    # menos distância ⇒ mais nós
        # mesmo denso, TODO nó continua suave (G1).
        m = len(dense)
        for k in range(m):
            a, b = dense[k], dense[(k + 1) % m]
            din = P._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))
            dout = P._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))
            self.assertLess(abs(din[0] * dout[1] - din[1] * dout[0]), 1e-3)

    def test_min_dist_default_is_ten(self):
        # A densidade do pocket é controlada só por --min-dist (default 10 mm); o teto de
        # nós (MAX_NODES) foi removido.
        self.assertEqual(P.ANCHOR_MIN_DIST_MM, 10.0)
        self.assertFalse(hasattr(P, "MAX_NODES"))

    def test_quadrant_anchors_one_per_quadrant_when_far(self):
        # Sem teto: a densidade vem só do min_dist. Com min_dist grande (≥ o tamanho de um
        # quadrante) cada setor cabe 1 âncora — a extremidade mais externa.
        shape = rounded_rect(50, 34, 8, n=80)
        rp = P.resample_uniform(shape, 0.4, closed=True)
        idx = P._quadrant_anchors(rp, min_dist_mm=40.0)
        self.assertEqual(len(idx), 4)
        xs = [p[0] for p in rp]; ys = [p[1] for p in rp]
        cx = 0.5 * (min(xs) + max(xs)); cy = 0.5 * (min(ys) + max(ys))
        quads = {(rp[i][0] >= cx, rp[i][1] >= cy) for i in idx}
        self.assertEqual(len(quads), 4)            # uma âncora em cada quadrante

    def test_quadrant_anchors_min_distance(self):
        # RESTRIÇÃO: âncoras do MESMO quadrante ficam a ≥ min_dist_mm (parametrizável,
        # default 10). min_dist maior → menos (ou igual) âncoras.
        self.assertEqual(P.ANCHOR_MIN_DIST_MM, 10.0)
        shape = rounded_rect(60, 40, 8, n=120)
        rp = P.resample_uniform(shape, 0.4, closed=True)
        xs = [p[0] for p in rp]; ys = [p[1] for p in rp]
        cx = 0.5 * (min(xs) + max(xs)); cy = 0.5 * (min(ys) + max(ys))
        for md in (5.0, 10.0, 20.0):
            idx = P._quadrant_anchors(rp, min_dist_mm=md)
            by_q = {}
            for i in idx:
                by_q.setdefault((rp[i][0] >= cx, rp[i][1] >= cy), []).append(rp[i])
            for q, ps in by_q.items():
                for a in range(len(ps)):
                    for b in range(a + 1, len(ps)):
                        d = math.hypot(ps[a][0] - ps[b][0], ps[a][1] - ps[b][1])
                        self.assertGreaterEqual(d, md - 1e-6, f"quad {q}: {d:.2f} < {md}")
        self.assertLessEqual(len(P._quadrant_anchors(rp, min_dist_mm=20.0)),
                             len(P._quadrant_anchors(rp, min_dist_mm=5.0)))

    def test_pocket_contains_piece(self):
        # OBJETIVO do modo encaixe: o pocket CONTÉM a peça (coverage ~1), em várias
        # densidades de min_dist. Vale p/ formas convexas e côncavas (a estrela é côncava —
        # o pocket faz a ponte sobre os vales, contendo tudo).
        for shape in (regular_polygon(120, 20), star_polygon(5, 30, 14), rounded_rect(50, 34, 8)):
            for md in (12.0, 6.0, 2.0):
                cub = P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=md)
                self.assertGreaterEqual(P.coverage(P.flatten_beziers(cub, seg=40), shape), 0.99)

    def test_pocket_near_object_size(self):
        # O pocket FICA JUSTO: nunca encolhe além da tolerância de penetração
        # (`POCKET_EPS_MM` — pode TOCAR/cortar de leve, não some p/ dentro). Garante o
        # "firme": não vira um contorno muito menor que a peça. Formas arredondadas.
        margin = P.POCKET_EPS_MM + 0.15
        for shape in (regular_polygon(120, 20), rounded_rect(50, 34, 8)):
            tw, th = P.size(shape)
            for md in (12.0, 6.0, 2.0):
                flat = P.flatten_beziers(
                    P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=md), seg=40)
                pw, ph = P.size(flat)
                self.assertGreaterEqual(pw, tw - margin)     # não encolhe além da tolerância
                self.assertGreaterEqual(ph, th - margin)

    def test_pocket_eps_param_default_and_tighter(self):
        # `pocket_eps` é a penetração tolerada (mm) do modo POCKET, exposta como parâmetro
        # (e flag --pocket-eps). Default = POCKET_EPS_MM; menor eps corta MENOS a peça →
        # cobertura nunca menor (contém ≥). Segue contendo a peça.
        self.assertEqual(P.POCKET_EPS_MM, 0.5)
        shape = rounded_rect(50, 34, 8)
        cov = {}
        for eps in (0.0, 0.5):
            cub = P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=6.0, pocket_eps=eps)
            cov[eps] = P.coverage(P.flatten_beziers(cub, seg=40), shape)
            self.assertGreaterEqual(cov[eps], 0.99)           # ainda contém a peça
        self.assertGreaterEqual(cov[0.0], cov[0.5] - 1e-9)    # eps menor não contém menos


class TestProtrusionAnchors(unittest.TestCase):
    """Saliência no MEIO de uma aresta (ressalto lateral): o seletor radial por
    quadrante a ignora (não é 'externa ao centro' como os cantos). Uma âncora de
    CONVEXIDADE local tem de fixá-la, senão a cúbica suave arredonda por cima dela."""

    def test_protrusion_anchor_lands_on_bump_tip(self):
        # Há ≥1 âncora de saliência e a mais próxima cai na ponta do ressalto (x≈34, y≈0).
        rp = P.resample_uniform(rect_with_right_bump(bump=4.0), 0.4, closed=True)
        idx = P._protrusion_anchors(rp, P.PROTRUSION_DEV_MM)
        self.assertGreaterEqual(len(idx), 1)
        nearest = min(math.hypot(rp[i][0] - 34.0, rp[i][1] - 0.0) for i in idx)
        self.assertLess(nearest, 2.0)

    def test_no_protrusion_on_smooth_shape(self):
        # Curvatura suave/uniforme (círculo) não gera saliências espúrias — só PICOS
        # locais (proeminência acima da vizinhança) contam, não a curvatura de fundo.
        rp = P.resample_uniform(regular_polygon(240, 25), 0.4, closed=True)
        self.assertEqual(P._protrusion_anchors(rp, P.PROTRUSION_DEV_MM), [])

    def test_pocket_captures_side_bump(self):
        # O pocket ALCANÇA o ressalto: cobertura alta e a borda direita chega à ponta
        # (x≈34), contendo a peça.
        shape = rect_with_right_bump(bump=4.0)
        cub = P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=4.0)
        flat = P.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(P.coverage(flat, shape), 0.99)
        self.assertGreater(max(x for x, _ in flat), 34.0 - 1.0)

    def test_bump_pocket_all_nodes_smooth(self):
        # Mesmo com a âncora de saliência, todo nó continua G1 (sem bico/cusp).
        cub = P.fit_closed_beziers_anchored(rect_with_right_bump(bump=4.0),
                                            smooth_mm=1.0, min_dist_mm=4.0)
        m = len(cub)
        self.assertGreater(m, 2)
        for k in range(m):
            a, b = cub[k], cub[(k + 1) % m]
            din = P._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))
            dout = P._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))
            self.assertLess(abs(din[0] * dout[1] - din[1] * dout[0]), 1e-3,
                            f"nó {k} com bico")


class TestPrimitiveFit(unittest.TestCase):
    """v0.10: detecção de PRIMITIVAS (retas e arcos) no contorno reamostrado, antes das
    âncoras. Aresta reta vira UMA reta (corda deslocada p/ fora pela contenção), canto
    vira arco tangente; âncoras internas às primitivas são suprimidas — compressão
    'CAD-like' do pocket. `--line-tol 0` desliga tudo (caminho legado)."""

    W, H, R = 80.0, 50.0, 5.0

    def _rp(self, shape, step=0.4):
        return P.resample_uniform(shape, step, closed=True)

    def test_default_constants(self):
        # Flags nascem com default (CLI: --line-tol / --arc-tol); 0 desliga.
        self.assertEqual(P.LINE_TOL_MM, 0.3)
        self.assertEqual(P.ARC_TOL_MM, 0.3)
        self.assertEqual(P.LINE_MIN_MM, 5.0)

    def test_detect_lines_on_rounded_rect(self):
        # Retângulo arredondado: exatamente 4 retas (uma por lado, colineares fundidas),
        # cada uma cobrindo ~o trecho reto do lado (lado − 2r − recuo das pontas).
        rp = self._rp(rounded_rect(self.W, self.H, self.R, n=40))
        runs = P._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        self.assertEqual(len(runs), 4)
        n = len(rp)
        for (i0, i1) in runs:
            a, b = rp[i0 % n], rp[i1 % n]
            u = P._unit((b[0] - a[0], b[1] - a[1]))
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
        self.assertEqual(P._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0), [])

    def test_detect_arcs_on_corners(self):
        # Os vãos entre as retas do retângulo arredondado viram ARCOS de raio ≈ r.
        rp = self._rp(rounded_rect(self.W, self.H, self.R, n=40))
        lines = P._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        arcs = P._detect_arc_runs(rp, 0.4, lines, tol_mm=0.3)
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            self.assertGreater(a[4], self.R - 1.5)                 # raio ≈ r do canto
            self.assertLess(a[4], self.R + 3.0)

    def test_arcs_cover_circle_without_lines(self):
        # Sem retas, o contorno inteiro é um vão único: círculo → arcos com raio ≈ r.
        rp = self._rp(regular_polygon(240, 20.0))
        arcs = P._detect_arc_runs(rp, 0.4, [], tol_mm=0.3)
        self.assertGreaterEqual(len(arcs), 1)
        for a in arcs:
            self.assertAlmostEqual(a[4], 20.0, delta=1.0)

    def test_straight_edge_is_straight_and_contained(self):
        # O fit completo emite a aresta reta como cúbica DEGENERADA (na corda): os
        # pontos do miolo da aresta inferior ficam numa reta (spread ≤ 0.05 mm) que
        # NUNCA corta a peça p/ dentro. E o pocket segue contendo a peça.
        shape = rounded_rect(self.W, self.H, self.R, n=40)
        cub = P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=6.0)
        flat = P.flatten_beziers(cub, seg=40)
        mid = [pt for pt in flat if abs(pt[0]) <= 20.0 and pt[1] < -self.H / 2 + 2.0]
        self.assertGreater(len(mid), 4)
        ys = [pt[1] for pt in mid]
        self.assertLess(max(ys) - min(ys), 0.08)                   # reto de verdade
        self.assertGreaterEqual(min(ys), -self.H / 2 - 0.5)        # perto da aresta
        self.assertLessEqual(max(ys), -self.H / 2 + 1e-6)          # nunca DENTRO da peça
        self.assertGreaterEqual(P.coverage(flat, shape), 0.99)

    def test_primitives_reduce_nodes(self):
        # A compressão entrega: com primitivas, MENOS nós que o caminho legado na mesma
        # densidade (as âncoras internas às retas/arcos somem).
        shape = rounded_rect(self.W, self.H, self.R, n=40)
        prim = P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=4.0)
        legacy = P.fit_closed_beziers_anchored(shape, smooth_mm=1.0, min_dist_mm=4.0,
                                               line_tol_mm=0)
        self.assertLess(len(prim), len(legacy))

    def test_primitive_fit_all_nodes_smooth(self):
        # O recuo das pontas das retas deixa um vão curvo em cada canto → a junção
        # reta↔arco continua G1 (tangente = direção da primitiva) em TODO nó.
        cub = P.fit_closed_beziers_anchored(rounded_rect(self.W, self.H, self.R, n=40),
                                            smooth_mm=1.0, min_dist_mm=6.0)
        m = len(cub)
        self.assertGreater(m, 2)
        for k in range(m):
            a, b = cub[k], cub[(k + 1) % m]
            din = P._unit((a[3][0] - a[2][0], a[3][1] - a[2][1]))
            dout = P._unit((b[1][0] - b[0][0], b[1][1] - b[0][1]))
            self.assertLess(abs(din[0] * dout[1] - din[1] * dout[0]), 1e-3,
                            f"nó {k} com bico")

    def test_line_tol_zero_matches_legacy_path(self):
        # `line_tol_mm=0` reproduz o caminho legado: mesmíssimas cúbicas que a
        # seleção por quadrante+saliência sem primitivas.
        star = star_polygon(5, 30, 14, samples_per_edge=12)
        a = P.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=6.0,
                                          line_tol_mm=0, arc_tol_mm=0)
        b = P.fit_closed_beziers_anchored(star, smooth_mm=1.0, min_dist_mm=6.0,
                                          line_tol_mm=0, arc_tol_mm=0.3)
        self.assertEqual(a, b)                     # arc_tol é inerte com line_tol=0

    def test_generate_outline_accepts_primitive_kwargs(self):
        # Plumbing: generate_outline e polygon_to_svg expõem os parâmetros com default.
        import inspect
        for fn in (P.generate_outline, P.polygon_to_svg, P.fit_closed_beziers_anchored,
                   P.fit_anchored_cached):
            sig = inspect.signature(fn)
            self.assertIn("line_tol_mm", sig.parameters, fn.__name__)
            self.assertIn("arc_tol_mm", sig.parameters, fn.__name__)
            self.assertEqual(sig.parameters["line_tol_mm"].default, P.LINE_TOL_MM)
            self.assertEqual(sig.parameters["arc_tol_mm"].default, P.ARC_TOL_MM)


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
        return P.resample_uniform(pts, step, closed=True)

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
        self.assertEqual(P.CORNER_RADIUS_MM, 0.0)
        self.assertGreater(P.SHAPE_GAP_MM, 0.0)
        self.assertGreater(P.SHAPE_INFL_MAX_MM, 0.0)

    def test_corner_radius_snaps_detected_arcs(self):
        # Cantos segmentados com r=4.6 (a máscara come ~0.4), usuário MEDIU 5.0 → os
        # 4 arcos saem com raio EXATAMENTE 5.0 (refit de centro com raio fixo).
        rp = self._rp(rounded_rect(self.W, self.H, 4.6, n=40))
        lines = P._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        arcs = P._detect_arc_runs(rp, 0.4, lines, tol_mm=0.3, r_prior_mm=5.0)
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            self.assertEqual(a[4], 5.0)

    def test_corner_radius_outside_window_not_snapped(self):
        # Raio real 8 vs prior 5: fora da janela (max(1 mm, 20%)) → NÃO cola — o prior
        # não deforma cantos que claramente não são o descrito.
        rp = self._rp(rounded_rect(self.W, self.H, 8.0, n=40))
        lines = P._detect_line_runs(rp, 0.4, tol_mm=0.3, min_len_mm=5.0)
        arcs = P._detect_arc_runs(rp, 0.4, lines, tol_mm=0.3, r_prior_mm=5.0)
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            self.assertGreater(a[4], 6.5)

    def test_corner_radius_full_fit_radius_and_containment(self):
        # Fit completo com o prior: o canto emitido tem raio ≈ 5 (não os 4.6 da
        # silhueta) e o pocket segue contendo a peça.
        piece = rounded_rect(self.W, self.H, 4.6, n=40)
        cub = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, min_dist_mm=6.0,
                                            corner_radius_mm=5.0)
        flat = P.flatten_beziers(cub, seg=40)
        corner = self._corner_pts(flat)
        self.assertGreater(len(corner), 5)
        fitc = P._circle_fit(corner)
        self.assertIsNotNone(fitc)
        self.assertAlmostEqual(fitc[2], 5.0, delta=0.35)
        self.assertGreaterEqual(P.coverage(flat, piece, tol_mm=P.CONTAIN_TOL_MM), 0.995)

    def test_shape_rect_exact_construction(self):
        # Forma totalmente descrita: 8 cúbicas exatas (4 retas + 4 arcos de 90°),
        # tamanho colado no objeto (sem inflação) e raio de canto EXATO.
        piece = rounded_rect(self.W, self.H, 5.0, n=60)
        cub = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                            corner_radius_mm=5.0)
        self.assertEqual(len(cub), 8)
        flat = P.flatten_beziers(cub, seg=40)
        pw, ph = P.size(flat)
        self.assertAlmostEqual(pw, self.W, delta=0.4)
        self.assertAlmostEqual(ph, self.H, delta=0.4)
        self.assertGreaterEqual(P.coverage(flat, piece, tol_mm=P.CONTAIN_TOL_MM), 0.999)
        fitc = P._circle_fit(self._corner_pts(flat))
        self.assertIsNotNone(fitc)
        self.assertAlmostEqual(fitc[2], 5.0, delta=0.15)

    def test_shape_rect_recovers_rotation_and_noise(self):
        # Peça torta (3°) e borda ruidosa: o minAreaRect recupera a pose e o modelo
        # continua exato — 8 cúbicas, contém a peça, área ≈ retângulo arredondado ideal.
        piece = self._rot(self._noisy(rounded_rect(self.W, self.H, 5.0, n=60)), 3.0)
        cub = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                            corner_radius_mm=5.0)
        self.assertEqual(len(cub), 8)
        flat = P.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(P.coverage(flat, piece, tol_mm=P.CONTAIN_TOL_MM), 0.995)
        ideal = self.W * self.H - (4.0 - math.pi) * 5.0 ** 2
        self.assertAlmostEqual(P.polygon_area(flat), ideal, delta=0.03 * ideal)

    def test_shape_rect_sharp_corners_get_min_radius(self):
        # `--corner-radius 0` (canto vivo declarado): o modelo usa MIN_RADIUS_MM —
        # imprimível (sem cantos de 90°), inflando o mínimo p/ conter o canto vivo.
        piece = self._rp(rectangle(self.W, self.H), step=0.4)
        cub = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                            corner_radius_mm=0.0)
        self.assertEqual(len(cub), 8)
        flat = P.flatten_beziers(cub, seg=40)
        fitc = P._circle_fit(self._corner_pts(flat, keep_mm=P.MIN_RADIUS_MM - 0.2))
        self.assertIsNotNone(fitc)
        self.assertAlmostEqual(fitc[2], P.MIN_RADIUS_MM, delta=0.3)
        self.assertGreaterEqual(P.coverage(flat, piece, tol_mm=P.CONTAIN_TOL_MM), 0.995)

    def test_shape_rect_falls_back_when_piece_is_not_rect(self):
        # Círculo ⌀50 "descrito" como retângulo: o vão modelo→peça estoura o teto →
        # AVISO no stderr e caminho genérico (que segue contendo a peça).
        piece = regular_polygon(240, 25.0)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cub = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                                corner_radius_mm=5.0)
        self.assertIn("shape", err.getvalue())
        self.assertNotEqual(len(cub), 8)
        flat = P.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(P.coverage(flat, piece, tol_mm=P.CONTAIN_TOL_MM), 0.99)

    def test_shape_ignored_with_faithful(self):
        # Modelo é coisa do POCKET: no modo fiel o shape é ignorado (mesmas cúbicas).
        piece = rounded_rect(self.W, self.H, 5.0, n=40)
        a = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, faithful=True)
        b = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, faithful=True,
                                          shape="rect", corner_radius_mm=5.0)
        self.assertEqual(a, b)

    def test_shape_report_comes_back_through_the_api(self):
        # O relato do modelo (raio usado + inflação) que o CLI imprime volta PELO RETORNO
        # (`return_report=True`), não por estado global do módulo: quem ajusta descreve o
        # próprio ajuste. Cobre também a passagem pelo cache (2ª chamada = cache hit).
        piece = rounded_rect(self.W, self.H, 5.0, n=60)
        cub, rep = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                                 corner_radius_mm=5.0, return_report=True)
        self.assertEqual(len(cub), 8)
        self.assertEqual(rep["shape"]["shape"], "rect")
        self.assertAlmostEqual(rep["shape"]["r"], 5.0, delta=0.15)
        self.assertGreaterEqual(rep["shape"]["infl"], 0.0)
        for _ in range(2):                           # 1ª = miss, 2ª = hit: mesmo relato
            cached, crep = P._fit_for_output(piece, smooth_mm=1.0, shape="rect",
                                             corner_radius_mm=5.0, return_report=True)
            self.assertEqual(cached, cub)
            self.assertEqual(crep["shape"], rep["shape"])

    def test_shape_report_is_none_on_fallback(self):
        # Peça que não bate com a forma declarada: cai no genérico e o relato diz isso
        # (None) — o CLI imprime "shape FALLBACK" a partir DAQUI, não de um global.
        piece = regular_polygon(240, 25.0)
        with contextlib.redirect_stderr(io.StringIO()):
            _cub, rep = P.fit_closed_beziers_anchored(piece, smooth_mm=1.0, shape="rect",
                                                      corner_radius_mm=5.0,
                                                      return_report=True)
        self.assertIsNone(rep["shape"])

    def test_plumbing_kwargs_defaults(self):
        # Plumbing: os priors chegam com default a todas as camadas (testes legados
        # chamam sem os args novos — TDD do repo).
        import inspect
        for fn in (P.generate_outline, P.polygon_to_svg, P.fit_closed_beziers_anchored,
                   P.fit_anchored_cached):
            sig = inspect.signature(fn)
            self.assertIn("shape", sig.parameters, fn.__name__)
            self.assertIn("corner_radius_mm", sig.parameters, fn.__name__)
            self.assertEqual(sig.parameters["shape"].default, "off", fn.__name__)
            self.assertEqual(sig.parameters["corner_radius_mm"].default,
                             P.CORNER_RADIUS_MM, fn.__name__)


class TestCoverageTolerance(unittest.TestCase):
    """v0.6: `coverage(..., tol_mm=)` mede o contém com tolerância de PROFUNDIDADE —
    penetração rasa (≤ tol, a serrilha de ruído da referência CRUA) não conta; um corte
    profundo (feature real perdida, ex.: o gancho da trena) continua furando o gate."""

    def test_shallow_sliver_forgiven(self):
        inner = rectangle(20, 20)
        outer = rectangle(19.75, 20, cx=-0.125)     # corta 0.25 mm na borda direita
        self.assertLess(P.coverage(outer, inner, ppm=16.0), 0.995)
        self.assertGreaterEqual(P.coverage(outer, inner, ppm=16.0, tol_mm=0.3), 0.9999)

    def test_deep_cut_still_flagged(self):
        inner = rectangle(20, 20)
        outer = rectangle(16, 20, cx=-2.0)          # corta 2 mm — feature perdida
        self.assertLess(P.coverage(outer, inner, ppm=16.0, tol_mm=0.3), 0.99)

    def test_default_tol_zero_unchanged(self):
        inner = rectangle(20, 20)
        outer = rectangle(19.75, 20, cx=-0.125)
        self.assertAlmostEqual(P.coverage(outer, inner, ppm=16.0),
                               P.coverage(outer, inner, ppm=16.0, tol_mm=0.0), places=9)


class TestPreserveSpikes(unittest.TestCase):
    """Espigão convexo FINO e real (caso 'gancho da trena', v0.6): o low-pass do
    `smooth_mm` RECUA a ponta antes da seleção de âncoras — o piso de contenção nasce
    sem ela e o pocket corta o topo do espigão SEM nenhum aviso (o `contém` mal se move).
    `_preserve_spikes` reinjeta na curva suavizada os trechos crus em torno de picos com
    proeminência ≥ PROTRUSION_DEV_MM (ruído sub-mm não tem proeminência → intacto)."""

    def test_preserve_spikes_restores_thin_spike_tip(self):
        # Pino de 1 mm de largura × 5 mm (ponta em x=35): o low-pass 2.5 mm recua a
        # ponta ≥ 0.3 mm; o preserve devolve a extremidade CRUA.
        raw = P.resample_uniform(rect_with_right_bump(bump=5.0, half=0.5), 0.15, closed=True)
        sm = P.lowpass_closed(raw, win_mm=2.5, step=0.15)
        raw_tip = max(x for x, _ in raw)
        self.assertLess(max(x for x, _ in sm), raw_tip - 0.3)      # premissa: recuou
        kept = P._preserve_spikes(raw, sm, span_mm=1.5)
        self.assertGreaterEqual(max(x for x, _ in kept), raw_tip - 0.05)

    def test_preserve_spikes_noop_on_smooth_shape(self):
        # Curvatura macro uniforme (cantos arredondados): proeminência ~0 → NENHUM ponto
        # restaurado, o suavizado volta intacto (o preserve não desfaz o smooth-mm).
        raw = P.resample_uniform(rounded_rect(60, 44, 8), 0.15, closed=True)
        sm = P.lowpass_closed(raw, win_mm=8.0, step=0.15)
        self.assertEqual(P._preserve_spikes(raw, sm, span_mm=10.0), sm)

    def test_pocket_wraps_thin_spike(self):
        # Ponta-a-ponta do ajuste: o POCKET alcança a ponta CRUA do pino (x=20) em vez
        # de cortá-la pela versão recuada do low-pass — e contém a peça.
        shape = rect_with_right_bump(w=30.0, h=24.0, bump=5.0, half=0.5)
        cub = P.fit_closed_beziers_anchored(shape, smooth_mm=2.5, min_dist_mm=1.5)
        flat = P.flatten_beziers(cub, seg=40)
        self.assertGreater(max(x for x, _ in flat), 19.7)          # ponta em x=20
        self.assertGreaterEqual(P.coverage(flat, shape), 0.999)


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
        ideal = 2 * math.pi * (80.0 / P.PX_PER_MM)             # círculo liso de raio 10 mm
        raw = self._perimeter(P.extract_outline(mask, 1.0 / P.PX_PER_MM))
        reg = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM)
        smo = self._perimeter(P.extract_outline(reg, 1.0 / P.PX_PER_MM))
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
        after = int(np.count_nonzero(P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM)))
        self.assertLess(abs(after - before) / before, 0.03)

    def test_regularize_noop_when_zero(self):
        mask = self._mask_from_poly([(10, 10), (120, 14), (118, 122), (14, 118)])
        out = P.regularize_silhouette(mask, 0.0, ppmm=P.PX_PER_MM)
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
        iso = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM, preserve_convex=False)
        keep = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM, preserve_convex=True)
        # ponta do ressalto convexo: sobrevive SÓ no modo enviesado p/ fechamento
        self.assertGreater(int(keep[88, 195]), 0)
        self.assertEqual(int(iso[88, 195]), 0)

    def test_regularize_fills_concave_notch_either_way(self):
        mask = self._bump_and_notch()
        iso = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM, preserve_convex=False)
        keep = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM, preserve_convex=True)
        # topo (extremo FECHADO) do entalhe côncavo: preenchido nos DOIS modos — o closing
        # tampa a reentrância de amplitude < raio (a "boca" na borda fica aberta, por isso
        # amostro perto do fundo do entalhe, não na boca).
        self.assertGreater(int(iso[287, 155]), 0)
        self.assertGreater(int(keep[287, 155]), 0)

    def test_regularize_preserve_convex_default_off(self):
        # default preserve_convex=False = comportamento atual inalterado (byte-a-byte).
        mask = self._bump_and_notch()
        a = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM)
        b = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM, preserve_convex=False)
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
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            out = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM)
        self.assertEqual(int(out[70, 200]), 0)                 # espigão de fato removido
        self.assertIn("saliência", err.getvalue())

    def test_no_warn_on_subthreshold_waviness(self):
        # Serrilha de ruído (amplitude 0.5 mm < PROTRUSION_DEV_MM): remover é o TRABALHO
        # do --mask-smooth-mm — nenhum aviso.
        import contextlib
        import io
        mask = self._mask_from_poly(self._sawtooth_circle(teeth_amp=4.0))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM)
        self.assertEqual(err.getvalue(), "")

    def test_no_warn_when_keep_bumps_preserves(self):
        # Com --mask-smooth-keep-bumps o espigão sobrevive → nada removido, nada avisado.
        import contextlib
        import io
        mask = self._body_with_spike()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            out = P.regularize_silhouette(mask, 2.0, ppmm=P.PX_PER_MM, preserve_convex=True)
        self.assertGreater(int(out[70, 200]), 0)               # keep-bumps preservou
        self.assertEqual(err.getvalue(), "")


# =============================================================================
# B6. CONTORNO HUMILDE (v0.12) — cordas entre trechos firmes quando a borda
# não tem apoio visual (humble_rewrite + gatilho --humble)
# =============================================================================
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


class TestHumbleRewrite(unittest.TestCase):
    """v0.12 — `humble_rewrite(mask, gray, ppmm)`: classifica a borda em firme/incerto
    pelo gradiente da foto e troca os vãos incertos por CORDAS quando o descarte é liso
    (halo/sombra), com subdivisão sob textura e FLAG p/ o que ficou sem resposta."""

    PPMM = 8.0

    def test_humble_noop_quando_firme(self):
        # Borda 100% apoiada num degrau real → no-op: máscara IDÊNTICA (mesmo objeto),
        # 0 cordas, 0 flags; e o gatilho `auto` não dispara (fração firme ~1).
        mask, gray, _ = _humble_canvas()
        m2, rep = P.humble_rewrite(mask, gray, self.PPMM, mode="auto")
        self.assertIs(m2, mask)
        self.assertFalse(rep["active"])
        self.assertGreaterEqual(rep["firm_frac"], 0.9)
        self.assertEqual(rep["chords"], [])
        self.assertEqual(rep["flags"], [])
        # Forçado (`on`) também é no-op: sem vão incerto não há o que reescrever.
        m3, rep3 = P.humble_rewrite(mask, gray, self.PPMM, mode="on")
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
        m2, rep = P.humble_rewrite(mask, gray, self.PPMM, mode="on")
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
        m2, rep = P.humble_rewrite(mask, gray, self.PPMM, mode="auto")
        self.assertTrue(rep["active"])
        self.assertLess(rep["firm_frac"], P.HUMBLE_MIN_FIRM_FRAC)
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
        m2, rep = P.humble_rewrite(mask, gray, self.PPMM, mode="on")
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
        m2, rep = P.humble_rewrite(mask, gray, self.PPMM, mode="on")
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
        m_no, rep_no = P.humble_rewrite(mask, gray, self.PPMM, mode="on", merge=False)
        m_yes, rep_yes = P.humble_rewrite(mask, gray, self.PPMM, mode="on", merge=True)
        self.assertLess(len(rep_yes["chords"]), len(rep_no["chords"]))
        extra_no = int(np.count_nonzero((m_no > 0) & (ref == 0)))
        extra_yes = int(np.count_nonzero((m_yes > 0) & (ref == 0)))
        self.assertLess(extra_yes, extra_no)                  # a tenda caiu

    def test_humble_sem_apoio_mantem_original(self):
        # Foto sem NENHUM degrau (borda 0% firme): sem âncora p/ corda — mantém o
        # contorno original e reporta que o humilde não se aplica (§9 do plano).
        mask, _, _ = _humble_canvas()
        gray = np.full(mask.shape, 230, np.uint8)             # foto uniforme, sem degrau
        m2, rep = P.humble_rewrite(mask, gray, self.PPMM, mode="auto")
        self.assertIs(m2, mask)
        self.assertTrue(rep["active"])                        # firme 0% < gatilho
        self.assertEqual(rep["chords"], [])
        self.assertTrue(rep["note"])                          # aviso: não se aplica

    def test_humble_kwargs_com_default(self):
        # Parâmetros novos nascem com default em toda a cadeia (os testes antigos
        # chamam sem os args novos) — mesmo espírito do teste das primitivas v0.10.
        import inspect
        sig = inspect.signature(P.generate_outline)
        self.assertEqual(sig.parameters["humble"].default, "auto")
        self.assertEqual(sig.parameters["return_humble_report"].default, False)
        sig2 = inspect.signature(P.humble_rewrite)
        self.assertEqual(sig2.parameters["mode"].default, "auto")
        self.assertEqual(sig2.parameters["merge"].default, True)
        for c in ("HUMBLE_MIN_FIRM_FRAC", "HUMBLE_GRAD_WIN_MM", "HUMBLE_SLIVER_TEX_FRAC",
                  "HUMBLE_SLIVER_MIN_MM2", "HUMBLE_MIN_GAP_MM"):
            self.assertTrue(hasattr(P, c), f"constante {c} ausente")

    @unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
    def test_humble_regressao_thermpro_dormente(self):
        # Foto BOA (borda majoritariamente firme): `--humble auto` fica DORMENTE e a
        # saída é IDÊNTICA à de `--humble off` — regressão garantida do §3 do plano.
        r_auto = P.generate_outline(THERMPRO_JPG, humble="auto", return_silhouette=True,
                                    return_humble_report=True)
        r_off = P.generate_outline(THERMPRO_JPG, humble="off", return_silhouette=True)
        (out_a, sil_a, rep), (out_o, sil_o) = r_auto, r_off
        self.assertFalse(rep["active"])
        self.assertGreaterEqual(rep["firm_frac"], P.HUMBLE_MIN_FIRM_FRAC)
        self.assertEqual(sil_a, sil_o)                        # byte-idêntico a jusante
        self.assertEqual(out_a, out_o)

    @unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
    def test_humble_on_com_faithful_avisa_e_ignora(self):
        # `--humble on` + `--faithful` se contradizem: AVISA e ignora o humilde
        # (report None = nem classificou); com `auto` + faithful, ignora em silêncio.
        from unittest import mock
        with mock.patch.object(P, "warn") as w:
            out, rep = P.generate_outline(THERMPRO_JPG, humble="on", faithful=True,
                                          return_humble_report=True)
        self.assertIsNone(rep)
        self.assertTrue(any("humble" in str(c.args[0]) for c in w.call_args_list))
        with mock.patch.object(P, "warn") as w2:
            _, rep2 = P.generate_outline(THERMPRO_JPG, humble="auto", faithful=True,
                                         return_humble_report=True)
        self.assertIsNone(rep2)
        self.assertFalse(any("humble" in str(c.args[0]) for c in w2.call_args_list))


class TestScaleAndHomography(unittest.TestCase):
    def test_px_per_mm(self):
        self.assertAlmostEqual(P.px_per_mm(45.0, 10.0), 4.5, places=6)
        self.assertAlmostEqual(P.mm_per_px(45.0, 10.0), 10.0 / 45.0, places=6)

    def test_homography_recovers_corners(self):
        src = [(0, 0), (100, 0), (100, 50), (0, 50)]
        dst = [(10, 5), (210, 8), (205, 110), (8, 95)]
        H = P.homography_from_corners(src, dst)
        got = P.apply_homography(H, src)
        for (gx, gy), (dx, dy) in zip(got, dst):
            self.assertAlmostEqual(gx, dx, places=3)
            self.assertAlmostEqual(gy, dy, places=3)


# =============================================================================
# B. SINTÉTICO — cena ArUco gerada por numpy; rectify retifica em mm / aborta
# -----------------------------------------------------------------------------
# Renderiza uma "foto" da base (marcadores ArUco nas posições nominais) com um
# objeto escuro de tamanho CONHECIDO no centro, opcionalmente sob perspectiva. O
# rectify deve devolver o miolo branco num canvas métrico de escala uniforme, e o
# pipeline deve recuperar o tamanho real do objeto, mesmo com keystone.
# =============================================================================
def _aruco_scene(layout, ppmm_img=6.0, warp=0.0, obj_mm=(40.0, 30.0)):
    import cv2
    W, H = layout["page"]
    iw, ih = int(round(W * ppmm_img)), int(round(H * ppmm_img))
    img = np.full((ih, iw, 3), 255, np.uint8)
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, layout["dict"]))
    mods = layout["modules"]
    for mk in layout["markers"]:
        side = int(round(mk.size * ppmm_img))
        tile = cv2.aruco.generateImageMarker(dic, mk.id, side)
        tile = cv2.cvtColor(tile, cv2.COLOR_GRAY2BGR)
        x = int(round(mk.x * ppmm_img))
        y = int(round(mk.y * ppmm_img))
        img[y:y + side, x:x + side] = tile[:ih - y, :iw - x]
    # Objeto escuro centrado no miolo (cor saturada p/ exercitar a segmentação).
    x0, y0, x1, y1 = layout["inner_rect"]
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    ow, oh = obj_mm
    p0 = (int(round((cx - ow / 2) * ppmm_img)), int(round((cy - oh / 2) * ppmm_img)))
    p1 = (int(round((cx + ow / 2) * ppmm_img)), int(round((cy + oh / 2) * ppmm_img)))
    cv2.rectangle(img, p0, p1, (30, 60, 200), -1)   # BGR: laranja/vermelho saturado
    if warp:
        d = warp * iw
        src = np.float32([[0, 0], [iw, 0], [iw, ih], [0, ih]])
        dst = np.float32([[d, 1.4 * d], [iw - 0.5 * d, 0.3 * d],
                          [iw - 0.2 * d, ih - 1.1 * d], [0.6 * d, ih - 0.2 * d]])
        Hm = cv2.getPerspectiveTransform(src, dst)
        img = cv2.warpPerspective(img, Hm, (iw, ih), borderValue=(255, 255, 255))
    return img


class TestRectifyAruco(unittest.TestCase):
    def test_canvas_is_metric_and_uniform(self):
        layout = CT.default_layout()
        img = _aruco_scene(layout)
        rect, mmpp_x, mmpp_y, conf = P.rectify(img)
        self.assertAlmostEqual(conf, 1.0, places=6)          # todos os marcadores
        self.assertAlmostEqual(mmpp_x, mmpp_y, places=9)     # escala uniforme
        self.assertAlmostEqual(mmpp_x, 1.0 / P.PX_PER_MM, places=9)
        x0, y0, x1, y1 = layout["inner_rect"]
        self.assertEqual(rect.shape[1], int(round((x1 - x0) * P.PX_PER_MM)))
        self.assertEqual(rect.shape[0], int(round((y1 - y0) * P.PX_PER_MM)))

    def test_object_size_recovered_flat(self):
        layout = CT.default_layout()
        img = _aruco_scene(layout, obj_mm=(40.0, 30.0))
        rect, mx, my, _ = P.rectify(img)
        sil = P.extract_outline(P.segment_tool(rect), mx, my)
        w, h = P.size(sil)
        self.assertAlmostEqual(w, 40.0, delta=1.0)
        self.assertAlmostEqual(h, 30.0, delta=1.0)

    def test_object_size_recovered_under_perspective(self):
        # Mesmo com keystone, a homografia ArUco devolve o tamanho real (≤ ~1 mm).
        layout = CT.default_layout()
        img = _aruco_scene(layout, warp=0.05, obj_mm=(40.0, 30.0))
        rect, mx, my, _ = P.rectify(img)
        sil = P.extract_outline(P.segment_tool(rect), mx, my)
        w, h = P.size(sil)
        self.assertAlmostEqual(w, 40.0, delta=1.5)
        self.assertAlmostEqual(h, 30.0, delta=1.5)

    def test_aborts_without_markers(self):
        blank = np.full((400, 600, 3), 255, np.uint8)
        with self.assertRaises(P.GridDetectionError):
            P.rectify(blank)

    def test_tilt_zero_when_flat_positive_when_warped(self):
        import cv2
        layout = CT.default_layout()

        def tilt(warp):
            gray = cv2.cvtColor(_aruco_scene(layout, warp=warp), cv2.COLOR_BGR2GRAY)
            c, ids = P.detect_markers(gray, layout["dict"])
            ip, mp = P.aruco_correspondences(c, ids, layout)
            # Mesmo contrato do rectify: a homografia imagem→mm já resolvida é
            # INVERTIDA e passada (sem um segundo RANSAC dentro da estimativa).
            Hmat, _ = cv2.findHomography(ip, mp, cv2.RANSAC, 3.0)
            return P.estimate_tilt_deg(np.linalg.inv(Hmat), gray.shape)

        flat, warped = tilt(0.0), tilt(0.06)
        self.assertLess(flat, 3.0)                 # cena frontal ≈ nadir
        self.assertGreater(warped, flat + 3.0)     # keystone → inclinação aparente


# =============================================================================
# B2. HISTERESE DE SOMBRA (--shadow remove): recupera o TOPO PRETO, rejeita a
#     SOMBRA DE CONTATO cinza. O separador é a SATURAÇÃO (SEG_WEAK_SAT_MIN):
#     bisel preto do topo tem croma → entra; sombra de contato é cinza → barrada.
# =============================================================================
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


class TestDeshadowHysteresis(unittest.TestCase):
    def setUp(self):
        self.scene, self.b = _shadow_scene()
        self.off = P.segment_tool(self.scene, deshadow=False)
        self.on = P.segment_tool(self.scene, deshadow=True)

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
        self.assertEqual(P.SEG_WEAK_SAT_MIN, 35)
        orig = P.SEG_WEAK_SAT_MIN
        try:
            P.SEG_WEAK_SAT_MIN = 0                             # sem piso → cinza S=20 entra
            no_floor = P.segment_tool(self.scene, deshadow=True)
        finally:
            P.SEG_WEAK_SAT_MIN = orig
        _, bot_no_floor = self._top_bot(no_floor)
        _, bot_on = self._top_bot(self.on)
        self.assertGreater(bot_no_floor, bot_on + 4)          # sem piso a base inflaria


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


class TestRimToeHysteresis(unittest.TestCase):
    """Recuperação da BORDA COLORIDA (toe) no fundo — simétrica ao bisel preto do topo.
    A mesma histerese, semeada também pelo núcleo `colored`, cresce pelo toe laranja
    dessaturado e para na sombra cinza (mesmo piso de croma SEG_WEAK_SAT_MIN)."""
    def setUp(self):
        self.scene, self.b = _rim_scene()
        self.off = P.segment_tool(self.scene, deshadow=False)
        self.on = P.segment_tool(self.scene, deshadow=True)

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


# =============================================================================
# B3. SUBTRATOR DE SOMBRA POR TEXTURA (--shadow texture, v0.5): corpo CINZA-NEUTRO
#     sem croma. VALOR pega o corpo (inclusive liso); a TEXTURA (limiar Otsu
#     adaptativo) RECORTA as regiões LISAS-E-mais-CLARAS = sombra PROJETADA, que o
#     corte de valor sozinho englobaria. Discriminador = textura (std local de V),
#     não croma nem valor. Doc: docs/historico.md (v0.5).
# =============================================================================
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


class TestTextureShadowSubtractor(unittest.TestCase):
    """`--shadow texture`: valor pega o corpo cinza, textura recorta a sombra lisa."""
    BODY = (200, 170)      # (linha, coluna) no meio do corpo texturado
    SHADOW = (200, 270)    # no meio da sombra projetada lisa

    def setUp(self):
        self.scene = _texture_shadow_scene()

    def test_texture_keeps_body(self):
        tex = P.segment_tool(self.scene, deshadow="texture")
        self.assertGreater(int(tex[self.BODY]), 0)        # corpo cinza é segmentado

    def test_texture_subtracts_smooth_light_shadow(self):
        # O corte de VALOR sozinho (sem textura) engloba a sombra lisa mais clara;
        # o modo textura a RECORTA. É o ganho central da v0.5.
        val = P.segment_tool(self.scene, deshadow=False, val_frac=0.80)
        tex = P.segment_tool(self.scene, deshadow="texture")
        self.assertGreater(int(val[self.SHADOW]), 0)      # valor sozinho VAZA a sombra
        self.assertEqual(int(tex[self.SHADOW]), 0)        # textura REJEITA a sombra

    def test_texture_is_opt_in(self):
        # default (deshadow=False) não roda o caminho de textura: a sombra lisa
        # continua vazando — prova que 'texture' é opcional e não regride os modos atuais.
        off = P.segment_tool(self.scene, deshadow=False, val_frac=0.80)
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
        val = P.segment_tool(scene, deshadow=False, val_frac=0.80)  # corte de valor puro
        tex = P.segment_tool(scene, deshadow="texture")             # + refino watershed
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
        out = P._refine_edge_watershed(img, mask, Vd, smooth, 200.0)
        self.assertTrue(bool((out == mask).all()))


# -----------------------------------------------------------------------------
# B7. Traço soberano (--traced): scan da base com a peça contornada a caneta
# -----------------------------------------------------------------------------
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
        out = P.segment_trace(self._scan(), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, self._piece()), 0.99)
        self.assertAlmostEqual(self._area_mm2(out), 1169.0, delta=25.0)

    def test_seals_small_gap_without_shrinking(self):
        # Falha sub-milimétrica no traço é selada (closing) e a selagem é DESFEITA
        # por dilatação geodésica — a área tem de bater com a do traço íntegro.
        ref = P.segment_trace(self._scan(), ppmm=self.PPMM)
        out = P.segment_trace(self._scan(gap_mm=0.8), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)

    def test_open_trace_raises(self):
        # Falha grande = traço aberto: o miolo vaza p/ fora e não há o que entregar.
        with self.assertRaises(P.GridDetectionError):
            P.segment_trace(self._scan(gap_mm=8.0), ppmm=self.PPMM)

    def test_blank_scan_raises(self):
        with self.assertRaises(P.GridDetectionError):
            P.segment_trace(self._scan(blank=True), ppmm=self.PPMM)

    def test_stray_closed_loop_is_ignored(self):
        # Laço de impureza fechado (≈113 mm², acima do piso) perde p/ o miolo real.
        ref = P.segment_trace(self._scan(), ppmm=self.PPMM)
        out = P.segment_trace(self._scan(stray_r_mm=6.0), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)

    def test_fills_holes_inside_the_piece(self):
        # Marca impressa da base (ou respingo) que caiu DENTRO do miolo vira buraco
        # na máscara. O contorno externo a ignoraria, mas --symmetry/--mask-smooth-mm
        # trabalham no campo de distância, onde um furo afunda o sinal.
        ref = P.segment_trace(self._scan(), ppmm=self.PPMM)
        out = P.segment_trace(self._scan(speck=True), ppmm=self.PPMM)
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
        raw = P.segment_trace(self._scan(bite_mm=1.2), ppmm=self.PPMM, smooth_mm=0.0)
        clean = P.segment_trace(self._scan(bite_mm=1.2), ppmm=self.PPMM)
        self.assertGreater(self._dev_from_piece(raw)[1], 0.8)      # cru: mordido
        self.assertLess(self._dev_from_piece(clean)[1], 0.4)       # limpo: recomposto

    def test_narrow_gap_in_the_inner_rim_is_trimmed(self):
        # E o erro oposto: um ponto onde nenhum risco encostou na peça, e o miolo vaza
        # p/ fora. Some junto — a limpeza é isotrópica, corrige os dois sentidos.
        raw = P.segment_trace(self._scan(notch_mm=1.2), ppmm=self.PPMM, smooth_mm=0.0)
        clean = P.segment_trace(self._scan(notch_mm=1.2), ppmm=self.PPMM)
        self.assertGreater(self._dev_from_piece(raw)[0], 0.5)      # cru: vazado
        self.assertLess(self._dev_from_piece(clean)[0], 0.35)

    def test_wide_gap_survives_the_cleanup(self):
        # LIMITE declarado: a limpeza tira ruído da ESCALA DA CANETA, não conserta um
        # trecho LARGO sem traço — ali não há evidência nenhuma, e inventá-la seria
        # pior que mostrar o buraco. Fica visível no overlay p/ o --edit ou p/ retraçar.
        clean = P.segment_trace(self._scan(notch_mm=1.2, notch_w_mm=6.0), ppmm=self.PPMM)
        self.assertGreater(self._dev_from_piece(clean)[0], 0.8)

    def test_smooth_zero_returns_the_raw_boundary(self):
        # Escotilha de escape: `--trace-smooth-mm 0` entrega o que a tinta disse, sem
        # nenhum juízo — para quem quer inspecionar a fonte.
        m0 = P.segment_trace(self._scan(bite_mm=1.2), ppmm=self.PPMM, smooth_mm=0.0)
        self.assertEqual(m0[int((self.CY - 15.0 + 0.6) * self.PPMM),
                            int(self.CX * self.PPMM)], 0)

    def test_clean_boundary_does_not_move_the_dimensions(self):
        # A limpeza tira TREMIDA, não milímetros: o envelope da peça fica de pé.
        clean = P.segment_trace(self._scan(), ppmm=self.PPMM)
        extra, missing = self._dev_from_piece(clean)
        self.assertLess(extra, 0.5)
        self.assertLess(missing, 0.5)

    def test_printed_guide_ring_is_not_ink(self):
        # O anel-guia do base.svg (#cccccc ≈ 0,80×fundo) fecha uma região MAIOR que a
        # peça; se contasse como tinta, a saída seria o anel inteiro.
        ref = P.segment_trace(self._scan(), ppmm=self.PPMM)
        out = P.segment_trace(self._scan(guide_ring=True), ppmm=self.PPMM)
        self.assertGreater(self._iou(out, ref), 0.99)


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
            self.assertAlmostEqual(P.snap90(a), want, places=9, msg=f"snap90({a})")

    def test_estimator_recovers_injected_angles(self):
        # tabela do experimento do plano 011: o minAreaRect recupera o ângulo injetado
        for inj in (0.0, 0.5, 1.5, 3.0, -2.0, -4.0):
            dev, _center, reason = P.estimate_level_angle(self._rect_mask(inj), ppmm=8.0)
            self.assertIsNotNone(dev, f"inj={inj}: {reason}")
            self.assertAlmostEqual(abs(dev), abs(inj), delta=0.15)

    def test_round_piece_refused(self):
        # peça REDONDA (aspecto ~1, nenhuma reta): minAreaRect instável → não corrige
        import cv2
        m = np.zeros((600, 600), np.uint8)
        cv2.circle(m, (300, 300), 200, 255, -1)
        dev, _center, reason = P.estimate_level_angle(m, ppmm=8.0)
        self.assertIsNone(dev)
        self.assertTrue(reason)

    def test_square_with_straight_edges_allowed(self):
        # QUADRADA (aspecto ~1) mas com RETAS longas alinháveis: a guarda deixa passar
        # (a instabilidade do minAreaRect é das formas SEM aresta, tipo disco)
        dev, _center, _r = P.estimate_level_angle(self._rect_mask(2.0, w=300, h=300),
                                                  ppmm=8.0)
        self.assertIsNotNone(dev)
        self.assertAlmostEqual(abs(dev), 2.0, delta=0.2)

    def test_level_correction_residual(self):
        # nível B (ponta-a-ponta sintético): máscara girada X° → correção → resíduo <0.3°
        for inj in (3.0, -2.0, 1.5):
            m = self._rect_mask(inj)
            rect = np.dstack([m, m, m])
            rect2, m2, applied = P.level_rect_and_mask(rect, m, ppmm=8.0)
            self.assertIsNotNone(applied, f"inj={inj}: correção não aplicada")
            dev, _center, _r = P.estimate_level_angle(m2, ppmm=8.0)
            self.assertIsNotNone(dev)
            self.assertLess(abs(dev), 0.3, f"resíduo {dev}° p/ inj={inj}")
            self.assertEqual(rect2.shape, rect.shape)

    def test_level_range_guards(self):
        import io
        from contextlib import redirect_stderr
        # abaixo de LEVEL_MIN_DEG: já nivelado — NÃO mexe (rect/mask passam intactos)
        m0 = self._rect_mask(0.0)
        r0 = np.dstack([m0, m0, m0])
        rect_out, mask_out, applied = P.level_rect_and_mask(r0, m0, ppmm=8.0)
        self.assertIsNone(applied)
        self.assertIs(mask_out, m0)
        self.assertIs(rect_out, r0)
        # acima de LEVEL_MAX_DEG: foto torta demais p/ correção FINA — warn, sem girar
        m12 = self._rect_mask(12.0)
        with redirect_stderr(io.StringIO()) as err:
            _rect, mask_out, applied = P.level_rect_and_mask(np.dstack([m12] * 3), m12,
                                                             ppmm=8.0)
        self.assertIsNone(applied)
        self.assertIs(mask_out, m12)
        self.assertIn("--level", err.getvalue())


# =============================================================================
# C. PONTA-A-PONTA — contorno direto de thermpro.jpg (foto na base ArUco)
# =============================================================================
@unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
class TestEndToEndThermpro(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Etapa 1 SEM GANHO: clearance=0 → o contorno sai no tamanho REAL da peça
        # (a folga é aplicada depois, a jusante no OpenSCAD ou à mão).
        cls.out, cls.sil = P.generate_outline(THERMPRO_JPG, min_radius=1.5,
                                              smooth_mm=8.0, clearance=0.0,
                                              return_silhouette=True)
        # Contorno EMITIDO de fato: Béziers ancoradas nas extremidades, bbox fixada
        # na dimensão real medida pelos marcadores (silhueta crua). A INVARIANTE de
        # contenção (a peça cabe, ≥0.99) é verificada no modo FIEL (faithful=True): é a
        # qualidade do algoritmo quando ancora em todas as extremidades do fecho convexo.
        # O pocket por --min-dist é testado à parte (TestAnchoredFit/test_pocket_*).
        cls.cubics = P.fit_closed_beziers_anchored(cls.sil, smooth_mm=8.0, faithful=True)
        tw, th = P.size(cls.sil)
        cls.cubics = P._scale_cubics_to_bbox(cls.cubics, tw, th)
        cls.flat = P.flatten_beziers(cls.cubics, seg=24)

    def test_all_markers_detected(self):
        # A base inteira é reconhecida na foto real (32/32 → confiança máxima).
        import cv2
        img = P.load_image(THERMPRO_JPG)
        _, _, _, conf = P.rectify(img)
        self.assertAlmostEqual(conf, 1.0, places=6)

    def test_scale_plausible(self):
        # Escala vem dos MARCADORES (mm verdadeiros): o ThermoPro é um disco de
        # ~70 mm → dimensões em faixa física plausível.
        w, h = P.size(self.sil)
        self.assertTrue(55.0 <= w <= 90.0, f"largura {w:.1f} mm fora do plausível")
        self.assertTrue(55.0 <= h <= 90.0, f"altura {h:.1f} mm fora do plausível")

    def test_fit_contains_tool(self):
        # REQUISITO-CHAVE: a peça cabe — a silhueta está contida no contorno EMITIDO
        # (pocket ⊇ ferramenta). Extremidades ancoradas no fecho convexo; ruído sub-mm
        # de borda (sombra denoisada) é coberto pela folga aplicada depois.
        self.assertGreaterEqual(P.coverage(self.flat, self.sil), 0.99)

    def test_clean_line_no_serrilhado(self):
        # REQUISITO-CHAVE: linha limpa p/ impressão — sem serrilhado de alta freq.
        self.assertLess(P.boundary_roughness(self.flat, win_mm=2.0), 0.15)

    def test_print_rule_min_radius(self):
        # Sem cantos afiados: o low-pass arredonda os cantos (raio ≳ 1 mm).
        self.assertGreaterEqual(P.min_corner_radius(self.flat), 1.0)

    def test_single_closed_contour(self):
        self.assertGreater(len(self.out), 8)
        self.assertGreater(P.signed_area(self.out), 0)

    def test_few_nodes(self):
        # MENOS NÓS POSSÍVEIS: o ajuste ancorado economiza nós vs o polyline cru.
        self.assertLess(len(self.cubics), len(self.out) // 2)
        self.assertLessEqual(len(self.cubics), 45)

    def test_svg_bbox_equals_measured_object(self):
        # REQUISITO-CHAVE: a dimensão do SVG (Béziers) = dimensão REAL medida pelos
        # marcadores (silhueta). O "snap" fixa a bbox por eixo no objeto.
        ow, oh = P.size(self.flat)
        tw, th = P.size(self.sil)
        self.assertAlmostEqual(ow, tw, delta=0.05)           # largura = objeto
        self.assertAlmostEqual(oh, th, delta=0.05)           # altura = objeto

    def test_default_pocket_contains(self):
        # DEFAULT na foto real = POCKET de encaixe (âncoras por quadrante a ≥ --min-dist,
        # default 10 mm): o pocket CONTÉM a peça (coverage ~1) e fica ≥ objeto (SEM snap →
        # a peça cabe no case). A quantidade de nós emerge do espaçamento, sem teto.
        cub = P.fit_closed_beziers_anchored(self.sil, smooth_mm=8.0)   # default = pocket
        self.assertGreater(len(cub), 0)
        flat = P.flatten_beziers(cub, seg=40)
        self.assertGreaterEqual(P.coverage(flat, self.sil), 0.99)      # a peça cabe (encaixe)
        pw, ph = P.size(flat)
        tw, th = P.size(self.sil)
        # pocket ≈ tamanho do objeto: com --min-dist folgado (default 10) + smooth 8 a bbox
        # pode ficar levemente sob a crua (Béziers curtas estufam pouco) — a contenção real
        # é o coverage acima; aqui só garantimos que não colapsou nem inflou muito.
        self.assertLess(abs(pw - tw), 2.0)
        self.assertLess(abs(ph - th), 2.0)

    def test_level_auto_is_noop_on_leveled_photo(self):
        # F3 (plano 011): o thermpro JÁ está nivelado (estimador deu 0.00° no
        # experimento) → `--level auto` fica abaixo de LEVEL_MIN_DEG e NÃO gira nada —
        # saída idêntica ao baseline (regressão de "não mexer no que está nivelado").
        out2, sil2 = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                        clearance=0.0, return_silhouette=True,
                                        level="auto")
        self.assertEqual(len(sil2), len(self.sil))
        for a, b in zip(sil2, self.sil):
            self.assertAlmostEqual(a[0], b[0], places=9)
            self.assertAlmostEqual(a[1], b[1], places=9)

    def test_dense_pocket_contour_is_simple(self):
        # REGRESSÃO v0.4 (de-loop): com âncoras DENSAS (--min-dist pequeno) os handles
        # estufados se ultrapassavam → o contorno emitido cruzava a si mesmo (8 cruzamentos
        # medidos). O contorno fechado tem de ser SIMPLES (dentro/fora bem definido p/ o
        # boolean a jusante). Aqui a foto real, antes quebrada, sai sem auto-interseção.
        # line_tol_mm=0: exercita o caminho denso LEGADO (o alvo da guarda); com
        # primitivas (v0.10) a densidade cai e o caso deixaria de ser denso.
        cub = P.fit_closed_beziers_anchored(self.sil, smooth_mm=2.0, min_dist_mm=0.6,
                                            line_tol_mm=0)
        self.assertGreater(len(cub), 50)                       # de fato densa
        self.assertEqual(P._self_intersecting_indices(cub), set())
        # E a peça continua contida (de-loop só encurta handles → não expõe a peça).
        self.assertGreaterEqual(P.coverage(P.flatten_beziers(cub, seg=40), self.sil), 0.99)


class TestSilhouetteRef(unittest.TestCase):
    """v0.6 (P1): `return_silhouettes=True` devolve, além da silhueta REGULARIZADA (a que
    gera o SVG), a silhueta de REFERÊNCIA pré `--mask-smooth-mm` — é contra ela que o CLI
    mede o `contém` (senão o gate valida uma silhueta já mutilada pela regularização)."""

    @unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
    def test_returns_raw_reference_silhouette(self):
        out, sil, ref = P.generate_outline(THERMPRO_JPG, mask_smooth_mm=2.0,
                                           return_silhouettes=True)
        self.assertGreater(len(out), 8)
        self.assertGreater(len(ref), 8)
        # A referência é a silhueta CRUA: mais serrilhada (perímetro ≥ o da regularizada)
        # e com ~a mesma área (a regularização alisa, não rói).
        self.assertGreaterEqual(P._perimeter(ref), P._perimeter(sil) - 1e-6)
        self.assertLess(abs(abs(P.signed_area(ref)) - abs(P.signed_area(sil)))
                        / abs(P.signed_area(sil)), 0.05)


@unittest.skipUnless(os.path.exists(THERMPRO_JPG) and os.path.exists(THERMPRO_TRACED_JPG),
                     "par thermpro.jpg + thermpro_traced.jpg ausente")
class TestEndToEndTraced(unittest.TestCase):
    """v0.22 ponta-a-ponta no scan real: com `--traced` o SCAN é a entrada ÚNICA do
    pipeline — não existe foto do objeto no fluxo, e portanto nada a registrar. A
    foto da mesma peça entra aqui só como termo de COMPARAÇÃO (o traço tem de sair
    maior e mais limpo que a silhueta segmentada dela)."""

    @classmethod
    def setUpClass(cls):
        cls.err = io.StringIO()
        with contextlib.redirect_stderr(cls.err):
            _out, cls.sil, cls.ref = P.generate_outline(
                THERMPRO_TRACED_JPG, traced=True, return_silhouettes=True)
            _o2, cls.sil_photo = P.generate_outline(THERMPRO_JPG, return_silhouette=True)

    def test_dimensions_come_from_the_trace(self):
        w, h = P.size(self.sil)
        self.assertAlmostEqual(w, 70.25, delta=1.5)
        self.assertAlmostEqual(h, 73.38, delta=1.5)

    def test_trace_is_wider_than_the_photo_silhouette(self):
        # A caneta risca POR FORA da peça: o traço é sempre um pouco maior que a
        # silhueta segmentada da foto (medido ~1,3 mm por lado). É a prova de que a
        # geometria vem mesmo do scan, e não de uma releitura da foto.
        pw, ph = P.size(self.sil_photo)
        tw, th = P.size(self.sil)
        self.assertGreater(tw - pw, 1.0)
        self.assertGreater(th - ph, 1.0)
        self.assertLess(tw - pw, 6.0)                  # e não é outra peça
        self.assertLess(th - ph, 6.0)

    def test_gate_reference_is_the_trace_itself(self):
        # Sem regularização a referência do `contém` É a silhueta entregue — e ela
        # vem do traço, a única evidência que o modo aceita.
        self.assertIs(self.ref, self.sil)

    def test_no_registration_runs(self):
        # v0.22: entrada única = nada a alinhar. O silêncio aqui é o ganho estrutural
        # da versão — era o registro rígido que virava a foto de cabeça p/ baixo.
        self.assertNotIn("alinhada", self.err.getvalue())

    def test_auto_level_straightens_the_contour(self):
        # A peça foi apoiada ~1,9° torta e o --level auto (implícito com --traced no
        # CLI) endireita: o envelope do contorno entregue sai alinhado aos eixos.
        import cv2

        def residual(sil):
            (_c, _wh, ang) = cv2.minAreaRect(np.array(sil, np.float32))
            return abs(P.snap90(ang))

        self.assertGreater(residual(self.sil), 1.0)            # cru: torto
        with contextlib.redirect_stderr(io.StringIO()):
            _o, sil = P.generate_outline(THERMPRO_TRACED_JPG, traced=True,
                                         level="auto", return_silhouette=True)
        self.assertLess(residual(sil), P.LEVEL_MIN_DEG)        # nivelado

    @staticmethod
    def _chatter(sil, win=3.0):
        """Tremida = perímetro excedente (%) sobre o próprio low-pass. Ao contrário do
        `boundary_roughness`, não é confundida pela CURVATURA (um canto de raio 6 mm
        infla o desvio ao low-pass sem que a borda esteja suja) — é a métrica que
        responde "o contorno saiu limpo?"."""
        rp = P.resample_uniform(sil, 0.2, closed=True)
        return 100.0 * (P._perimeter(rp) / P._perimeter(P.lowpass_closed(rp, win, 0.2)) - 1.0)

    def test_traced_boundary_is_cleaner_than_the_photo(self):
        # A queixa que motivou a limpeza: a união CRUA da tinta treme mais que a
        # segmentação da foto (4,0% contra 2,3%) — hachura e repasse viram serrilha.
        # Com a limpeza da borda o traço passa a ser o MAIS limpo dos dois.
        with contextlib.redirect_stderr(io.StringIO()):
            _o, raw = P.generate_outline(THERMPRO_TRACED_JPG, traced=True,
                                         trace_smooth_mm=0.0, return_silhouette=True)
        self.assertGreater(self._chatter(raw), self._chatter(self.sil_photo))
        self.assertLess(self._chatter(self.sil), self._chatter(self.sil_photo))

    def test_cleanup_does_not_move_the_dimensions(self):
        # A limpeza tira tremida, não milímetros: a bbox anda menos de meio mm.
        with contextlib.redirect_stderr(io.StringIO()):
            _o, raw = P.generate_outline(THERMPRO_TRACED_JPG, traced=True,
                                         trace_smooth_mm=0.0, return_silhouette=True)
        rw, rh = P.size(raw)
        cw, ch = P.size(self.sil)
        self.assertLess(abs(rw - cw), 0.5)
        self.assertLess(abs(rh - ch), 0.5)

    def test_humble_is_vetoed_by_the_trace(self):
        # O humilde procura apoio visual no gray da FOTO — que no modo traço não
        # existe. E no traço não há "vão sem evidência": a caneta É a evidência.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = P.generate_outline(THERMPRO_TRACED_JPG, traced=True,
                                     humble="on", return_humble_report=True)
        self.assertIsNone(res[-1])                     # o humilde nem rodou
        self.assertIn("--humble on ignorado com --traced", err.getvalue())

    def test_photo_only_flags_do_not_change_the_geometry(self):
        # --shadow/--val-frac agem no segment_tool, que o modo traço nem chama: a
        # saída tem de ser IDÊNTICA (a CLI avisa; a geometria não se mexe).
        with contextlib.redirect_stderr(io.StringIO()):
            _o, sil = P.generate_outline(THERMPRO_TRACED_JPG, traced=True,
                                         deshadow="remove", val_frac=0.8,
                                         return_silhouette=True)
        self.assertEqual(sil, self.sil)


class TestSelfIntersectionGuard(unittest.TestCase):
    """v0.4 Etapa 0 — contorno SIMPLES (sem auto-sobreposição). Um caminho fechado que se
    cruza tem dentro/fora ambíguo → pocket inválido p/ o boolean a jusante."""
    LOOP = ((0.0, 0.0), (6.0, 2.0), (-4.0, 2.0), (2.0, 0.0))   # handles cruzados → laço
    ARC = ((0.0, 0.0), (1.0, 2.0), (3.0, 2.0), (4.0, 0.0))     # arco simples

    def test_cubic_is_simple_detects_loop(self):
        self.assertFalse(P._cubic_is_simple(self.LOOP))
        self.assertTrue(P._cubic_is_simple(self.ARC))

    def test_cap_handles_removes_loop(self):
        # Limitar o handle a 0.40·corda já desfaz o laço do ajuste base.
        self.assertTrue(P._cubic_is_simple(P._cap_handles(self.LOOP)))

    def test_shrink_keeps_endpoints_and_tangent_direction(self):
        # Encurtar handles preserva pontas (p0,p3) e a DIREÇÃO da tangente (mantém G1).
        b = P._shrink_handles(self.ARC, 0.5)
        self.assertEqual((b[0], b[3]), (self.ARC[0], self.ARC[3]))
        v0 = (self.ARC[1][0] - self.ARC[0][0], self.ARC[1][1] - self.ARC[0][1])
        v1 = (b[1][0] - b[0][0], b[1][1] - b[0][1])
        self.assertAlmostEqual(v0[0] * v1[1] - v0[1] * v1[0], 0.0, places=9)  # colineares
        self.assertLess(math.hypot(*v1), math.hypot(*v0))                     # mais curto

    def test_repair_removes_crossings(self):
        # Contorno fechado CONECTADO (pontas encadeadas) com um trecho laçado fica SIMPLES
        # após o reparo global — os demais lados são retas e não se cruzam.
        def lin(p0, p3):
            return (p0, (p0[0] + (p3[0] - p0[0]) / 3, p0[1] + (p3[1] - p0[1]) / 3),
                    (p0[0] + 2 * (p3[0] - p0[0]) / 3, p0[1] + 2 * (p3[1] - p0[1]) / 3), p3)
        cubics = [self.LOOP, lin((2, 0), (2, -4)), lin((2, -4), (0, -4)), lin((0, -4), (0, 0))]
        self.assertIn(0, P._self_intersecting_indices(cubics))   # laço presente antes
        fixed = P._repair_self_intersections(cubics)
        self.assertEqual(P._self_intersecting_indices(fixed), set())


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
        lo = int((P.segment_tool(scene, val_frac=0.30) > 0).sum())   # só o núcleo
        hi = int((P.segment_tool(scene, val_frac=0.75) > 0).sum())   # corpo inteiro
        self.assertGreater(hi, 5 * lo)

    def test_default_param_is_seg_val_frac(self):
        # Default inalterado → zero regressão nas peças cromáticas (thermpro).
        scene = self._gray_body_scene()
        a = P.segment_tool(scene)
        b = P.segment_tool(scene, val_frac=P.SEG_VAL_FRAC)
        self.assertTrue(bool((a == b).all()))


class TestOutputFitSourceOfTruth(unittest.TestCase):
    """Fonte ÚNICA do ajuste emitido (`_fit_for_output`): .svg final, overlay Inkscape e
    métricas do CLI usam os MESMOS Béziers — inclusive a simetria (--symmetry).
    Regressão: o overlay omitia `symmetry` e mostrava uma curva diferente do .svg."""

    @staticmethod
    def _synthetic_rect_scene():
        # "Foto retificada" sintética: retângulo escuro sobre miolo branco (50×50 mm a 8 px/mm).
        import cv2
        img = np.full((400, 400, 3), 255, np.uint8)
        cv2.rectangle(img, (120, 80), (280, 320), (30, 30, 30), -1)
        return img

    def test_fit_for_output_snaps_bbox_only_when_faithful(self):
        # Modo FIEL: bbox das cúbicas = bbox do objeto (snap). Modo POCKET: sem snap,
        # o contorno fica ≥ objeto (menos a tolerância de penetração).
        shape = rounded_rect(50, 34, 8)
        tw, th = P.size(shape)
        fiel = P._fit_for_output(shape, smooth_mm=1.0, min_dist_mm=6.0, faithful=True)
        fw, fh = P.size(P.flatten_beziers(fiel))
        self.assertAlmostEqual(fw, tw, places=6)
        self.assertAlmostEqual(fh, th, places=6)
        pocket = P._fit_for_output(shape, smooth_mm=1.0, min_dist_mm=6.0)
        pw, ph = P.size(P.flatten_beziers(pocket))
        self.assertGreaterEqual(pw, tw - P.POCKET_EPS_MM - 0.15)
        self.assertGreaterEqual(ph, th - P.POCKET_EPS_MM - 0.15)

    def test_polygon_to_svg_returns_the_curve_it_emitted(self):
        # `return_fit=True` devolve as cúbicas REALMENTE emitidas (pós snap de bbox):
        # a bbox delas é, por construção, o width/height declarado no SVG. É o que
        # permite ao CLI medir a métrica na MESMA curva que grava.
        import re
        shape = rounded_rect(50, 34, 8)
        guide = P.process_for_print(shape, min_radius=1.5, smooth_mm=8.0, clearance=0.5)
        svg, cub, rep = P.polygon_to_svg(guide, silhouette=shape, anchored=False,
                                         c_fit=0.0, return_fit=True)
        w = float(re.search(r'width="([\d.]+)mm"', svg).group(1))
        h = float(re.search(r'height="([\d.]+)mm"', svg).group(1))
        cw, ch = P.size(P.flatten_beziers(cub))
        self.assertAlmostEqual(cw, w, places=3)
        self.assertAlmostEqual(ch, h, places=3)
        self.assertIsNone(rep["shape"])              # sem --shape: nada a relatar

    def test_cli_metric_measures_the_curve_it_wrote(self):
        """O `contém` impresso descreve a curva que FOI PARA o .svg: o CLI recebe as
        cúbicas emitidas de volta (`return_fit`) em vez de re-derivá-las. Enquanto eram
        duas derivações, só o cache as mantinha iguais — qualquer divergência de
        parâmetro entre as duas chamadas passaria calada."""
        import re
        import tempfile
        from unittest import mock
        rect = self._synthetic_rect_scene()
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "dummy.jpg")      # main checa os.path.exists antes
            with open(src, "wb") as fh:
                fh.write(b"")
            out = os.path.join(td, "x.svg")
            with mock.patch.object(P, "load_image", return_value=rect), \
                 mock.patch.object(P, "rectify", return_value=(rect, 0.125, 0.125, 1.0)):
                _pts, sil, sil_ref = P.generate_outline(src, return_silhouettes=True)
                so = io.StringIO()
                with contextlib.redirect_stdout(so):
                    rc = P.main(["--in", src, "--out", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                svg_txt = fh.read()
        out_txt = so.getvalue()
        printed = float(re.search(r"contém ([\d.]+)", out_txt).group(1))
        pw, ph = (float(v) for v in
                  re.search(r"pocket ([\d.]+)x([\d.]+)", out_txt).groups())

        _svg, emitted, _rep = P.polygon_to_svg(sil, silhouette=sil, anchored=True,
                                               return_fit=True)
        want = P.coverage(P.flatten_beziers(emitted), sil_ref, tol_mm=P.CONTAIN_TOL_MM)
        self.assertAlmostEqual(printed, want, places=4)
        # ... e a curva medida é a MESMA que o arquivo declara (bbox do SVG = pocket).
        ew, eh = P.size(P.flatten_beziers(emitted))
        self.assertAlmostEqual(pw, ew, places=2)
        self.assertAlmostEqual(ph, eh, places=2)
        self.assertIn(f'width="{P.CT.fmt_mm(ew)}mm"', svg_txt)

    def test_overlay_svg_fit_receives_symmetry(self):
        # generate_outline(..., symmetry=..., overlay_svg_path=...) tem de ajustar o overlay
        # com a MESMA symmetry que o .svg final usa (mesma chave de cache → mesma curva).
        import tempfile
        from unittest import mock
        rect = self._synthetic_rect_scene()
        seen = []
        real = P.fit_anchored_cached

        def spy(sil, **kw):
            seen.append(kw.get("symmetry", "none"))
            return real(sil, **kw)

        with tempfile.TemporaryDirectory() as td:
            ov = os.path.join(td, "_overlay_x.svg")
            with mock.patch.object(P, "load_image", return_value=rect), \
                 mock.patch.object(P, "rectify", return_value=(rect, 0.125, 0.125, 1.0)), \
                 mock.patch.object(P, "fit_anchored_cached", side_effect=spy):
                P.generate_outline("dummy.jpg", symmetry="vertical", overlay_svg_path=ov)
            self.assertTrue(os.path.exists(ov))
        self.assertEqual(seen, ["vertical"])


class TestSvgNameEscaping(unittest.TestCase):
    """`name` (derivado do arquivo de entrada ou de --name) entra no SVG ESCAPADO: um nome
    hostil não pode injetar markup (um SVG aberto no navegador executa <script>) nem
    quebrar o XML ('--' é proibido dentro de comentário)."""
    EVIL = 'peca--><script>alert(1)</script><g a="'

    def test_final_svg_stays_well_formed(self):
        import xml.etree.ElementTree as ET
        svg = P.polygon_to_svg(rectangle(10, 6), name=self.EVIL, curves=False)
        self.assertNotIn("<script>", svg)
        ET.fromstring(svg)                       # parse OK = XML bem-formado

    def test_overlay_svg_label_stays_well_formed(self):
        import tempfile
        import xml.etree.ElementTree as ET
        rect = np.full((16, 16, 3), 255, np.uint8)
        cub = [((0.0, 0.0), (0.5, -0.2), (1.0, -0.2), (1.5, 0.0)),
               ((1.5, 0.0), (1.0, -0.8), (0.5, -0.8), (0.0, 0.0))]
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "ov.svg")
            P.write_overlay_svg(rect, cub, 0.125, 0.125, path, name=self.EVIL)
            with open(path, encoding="utf-8") as fh:
                svg = fh.read()
        self.assertNotIn("<script>", svg)
        ET.fromstring(svg)


def _line_cubic(p0, p3):
    """Cúbica RETA (controles colineares a 1/3 e 2/3) — p/ montar anéis de teste."""
    return (p0, (p0[0] + (p3[0] - p0[0]) / 3, p0[1] + (p3[1] - p0[1]) / 3),
            (p0[0] + 2 * (p3[0] - p0[0]) / 3, p0[1] + 2 * (p3[1] - p0[1]) / 3), p3)


def _ring_from_polygon(pts):
    """Anel fechado de cúbicas retas ligando os vértices consecutivos de `pts`."""
    n = len(pts)
    return [_line_cubic(pts[i], pts[(i + 1) % n]) for i in range(n)]


class TestSymmetrizeBeziers(unittest.TestCase):
    """Espelhamento de Béziers no eixo de simetria. Com >2 cruzamentos do eixo o lado
    mantido tem 2+ arcos e cada arco+espelho fecharia um LAÇO separado (multi-contorno:
    furo/componentes) — não existe caminho único fiel. O correto é RECUSAR (devolver o
    contorno original intacto, com aviso), não descartar arcos silenciosamente."""

    def test_two_crossings_still_mirrored_and_closed(self):
        # Regressão do caminho feliz: quadrado (2 cruzamentos) → resultado fechado,
        # simétrico e com a área preservada.
        ring = _ring_from_polygon([(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)])
        out = P.symmetrize_beziers(ring, "vertical", 0.0)
        self.assertGreater(len(out), 0)
        m = len(out)
        for k in range(m):                       # encadeado e fechado (p3 == próximo p0)
            a, b = out[k], out[(k + 1) % m]
            self.assertAlmostEqual(a[3][0], b[0][0], places=6)
            self.assertAlmostEqual(a[3][1], b[0][1], places=6)
        flat = P.flatten_beziers(out, seg=8)
        mirror = [(-x, y) for (x, y) in flat]
        self.assertGreaterEqual(P.coverage(flat, mirror, ppm=16.0), 0.99)   # simétrico
        self.assertAlmostEqual(P.polygon_area(flat), 100.0, delta=2.0)      # área mantida

    def test_four_crossings_falls_back_to_original(self):
        # Retângulo com FENDA pela esquerda atravessando o eixo (x=0 cruzado 4 vezes:
        # y=±10 e y=±2): o lado direito tem 2 arcos (externo + fenda). Antes, só o 1º
        # arco sobrevivia e o resto era DESCARTADO (contorno mutilado); agora devolve o
        # contorno ORIGINAL intacto (fallback com aviso).
        slot = [(-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0),
                (-10.0, 2.0), (4.0, 2.0), (4.0, -2.0), (-10.0, -2.0)]
        ring = _ring_from_polygon(slot)
        out = P.symmetrize_beziers(ring, "vertical", 0.0)
        self.assertEqual(out, ring)              # intacto — nada descartado


class TestEditFlowGuards(unittest.TestCase):
    """--edit com detecção/edição degenerada: aborta com erro amigável em vez de
    crashar em `_svg_from_cubics([])` (min() de lista vazia) na hora de gravar."""

    @staticmethod
    def _cli_args():
        import argparse
        return argparse.Namespace(
            in_path="dummy.jpg", dict_name=P.DICT_NAME, min_radius=P.MIN_RADIUS_MM,
            smooth_mm=P.SMOOTH_MM, clearance=P.CLEARANCE_MM, symmetry="none",
            shadow="off", simplify=P.ANCHOR_SIMPLIFY_MM, faithful=False,
            min_dist=P.ANCHOR_MIN_DIST_MM, pocket_eps=P.POCKET_EPS_MM,
            mask_smooth_mm=P.MASK_SMOOTH_MM, mask_smooth_keep_bumps=False,
            val_frac=P.SEG_VAL_FRAC, debug_dir=None)

    def _run(self, fit_result, editor_cubics):
        """Roda `_edit_flow` com o pipeline e o editor MOCKADOS (sem foto nem GUI):
        `fit_result` = cúbicas detectadas (cub0); `editor_cubics` = cúbicas devolvidas
        pelo editor (None = cancelar; o editor devolve `(cúbicas, foto, ajuste)` desde
        o sidecar de pan/rotate). Devolve (código de saída, out_path foi escrito?,
        editor foi aberto?)."""
        import io
        import tempfile
        from contextlib import redirect_stderr
        from unittest import mock
        import outline_editor as OE
        rect = np.full((16, 16, 3), 255, np.uint8)
        sil = [(0.0, 0.0), (2.0, 0.0), (2.0, -2.0), (0.0, -2.0)]
        # return_edit_data devolve (out, sil, sil_ref, rect, mmpp_x, mmpp_y)
        gen = (sil, sil, sil, rect, 0.125, 0.125)
        zero_adj = {"rot_deg": 0.0, "pan_mm": 0.0, "center": None}
        editor_result = None if editor_cubics is None else (editor_cubics, rect, zero_adj)
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "x.svg")
            with mock.patch.object(P, "generate_outline", return_value=gen), \
                 mock.patch.object(P, "_fit_for_output", return_value=fit_result), \
                 mock.patch.object(OE, "run_editor", return_value=editor_result) as run_ed, \
                 redirect_stderr(io.StringIO()):
                code = P._edit_flow(self._cli_args(), out, "x",
                                    os.path.join(td, "_overlay_x.png"), None)
            return code, os.path.exists(out), run_ed.called

    def test_empty_detection_aborts_before_editor(self):
        # cub0 vazio (silhueta degenerada): erro ANTES de abrir o editor — um editor
        # sem nós é beco sem saída (não dá nem p/ inserir: nearest_segment exige ≥ 2).
        code, wrote, editor_opened = self._run([], None)
        self.assertNotEqual(code, 0)
        self.assertFalse(wrote)
        self.assertFalse(editor_opened)

    def test_editor_returning_empty_writes_nothing(self):
        # Editor devolvendo lista vazia (≠ None de cancelar): nada é gravado e o código
        # de saída acusa o erro — antes crashava em min() de bbox vazia.
        tri = [((0.0, 0.0), (0.5, 0.5), (1.5, 0.5), (2.0, 0.0)),
               ((2.0, 0.0), (1.5, -1.5), (1.0, -2.0), (0.0, -2.0)),
               ((0.0, -2.0), (0.0, -1.0), (0.0, -0.5), (0.0, 0.0))]
        code, wrote, _ = self._run(tri, [])
        self.assertNotEqual(code, 0)
        self.assertFalse(wrote)

    def test_containment_measured_against_ref_with_tolerance(self):
        # O `contém` que o --edit imprime deve usar o MESMO gate honesto (v0.7) do fluxo
        # padrão: medido contra a silhueta de REFERÊNCIA (pré --mask-smooth-mm, o 3º item
        # de return_edit_data) e com tolerância CONTAIN_TOL_MM — senão os números do editor
        # não são comparáveis aos da calibração.
        import io
        import tempfile
        from contextlib import redirect_stdout, redirect_stderr
        from unittest import mock
        import outline_editor as OE
        rect = np.full((16, 16, 3), 255, np.uint8)
        sil = [(0.0, 0.0), (2.0, 0.0), (2.0, -2.0), (0.0, -2.0)]
        sil_ref = [(0.0, 0.0), (2.1, 0.0), (2.1, -2.1), (0.0, -2.1)]   # distinta da `sil`
        gen = (sil, sil, sil_ref, rect, 0.125, 0.125)
        tri = [((0.0, 0.0), (0.5, 0.5), (1.5, 0.5), (2.0, 0.0)),
               ((2.0, 0.0), (1.5, -1.5), (1.0, -2.0), (0.0, -2.0)),
               ((0.0, -2.0), (0.0, -1.0), (0.0, -0.5), (0.0, 0.0))]
        seen = {}

        def fake_cov(_outer, inner, **kw):
            seen["inner"] = inner
            seen["tol"] = kw.get("tol_mm", 0.0)
            return 1.0

        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "x.svg")
            with mock.patch.object(P, "generate_outline", return_value=gen), \
                 mock.patch.object(P, "_fit_for_output", return_value=tri), \
                 mock.patch.object(OE, "run_editor",
                                   return_value=(tri, rect, {"rot_deg": 0.0,
                                                             "pan_mm": 0.0,
                                                             "center": None})), \
                 mock.patch.object(P, "coverage", side_effect=fake_cov), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                P._edit_flow(self._cli_args(), out, "x",
                             os.path.join(td, "_overlay_x.png"), None)
        self.assertIs(seen["inner"], sil_ref)
        self.assertEqual(seen["tol"], P.CONTAIN_TOL_MM)


class TestManualAdjust(unittest.TestCase):
    """Ajuste manual PERSISTENTE (sidecar `<foto>.adjust.json`): o pan/rotate feito no
    editor (--edit) é salvo ao Finalize e REAPLICADO em toda execução da CLI sobre a
    mesma foto — roundtrip do sidecar, remoção quando zerado, a matriz de giro
    (fonte única com a view do editor) e o replay do pan no pipeline real."""

    def test_sidecar_roundtrip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            path = P.save_adjust(img, 0.3, -0.25, (40.0, -30.0))
            self.assertEqual(path, os.path.join(td, "foo.adjust.json"))
            self.assertEqual(path, P.adjust_path(img))
            adj = P.load_adjust(img)
            self.assertAlmostEqual(adj["rot_deg"], 0.3, places=6)
            self.assertAlmostEqual(adj["pan_mm"], -0.25, places=6)
            self.assertAlmostEqual(adj["center"][0], 40.0, places=6)
            self.assertAlmostEqual(adj["center"][1], -30.0, places=6)

    def test_zeroed_adjust_removes_sidecar(self):
        # Usuário desfez a calibração (rot e pan de volta a 0): o sidecar SOME —
        # execução seguinte não reaplica nada.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            P.save_adjust(img, 0.5, 0.2, (10.0, -10.0))
            self.assertIsNotNone(P.load_adjust(img))
            self.assertIsNone(P.save_adjust(img, 0.0, 0.0, None))
            self.assertFalse(os.path.exists(P.adjust_path(img)))
            self.assertIsNone(P.load_adjust(img))

    def test_missing_or_corrupt_sidecar_is_none(self):
        # Sem sidecar → None; sidecar ilegível → None com AVISO (não derruba a CLI).
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            self.assertIsNone(P.load_adjust(img))
            with open(P.adjust_path(img), "w", encoding="utf-8") as fh:
                fh.write("{nao é json")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(P.load_adjust(img))
            self.assertIn("ajuste", err.getvalue().lower())

    def test_pan_only_sidecar_needs_no_center(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            P.save_adjust(img, 0.0, 0.4, None)
            adj = P.load_adjust(img)
            self.assertEqual(adj["rot_deg"], 0.0)
            self.assertAlmostEqual(adj["pan_mm"], 0.4, places=6)
            self.assertIsNone(adj["center"])

    def test_rot_affine_matches_node_rotation(self):
        # A matriz pixel→pixel do giro tem de reproduzir EXATAMENTE a rotação dos nós
        # em mm (Y p/ cima) que o editor aplica: mm→px → M → px→mm == R(φ) em torno do
        # centro, com anisotropia mmpp_x ≠ mmpp_y incluída.
        mmpp_x, mmpp_y = 0.2, 0.25
        center, phi, pt = (10.0, -8.0), 12.0, (14.0, -3.0)
        M = P.adjust_rot_affine(phi, center, mmpp_x, mmpp_y)
        px = np.array([pt[0] / mmpp_x, -pt[1] / mmpp_y, 1.0])
        ox, oy = M @ px
        got = (ox * mmpp_x, -oy * mmpp_y)
        a = math.radians(phi)
        ca, sa = math.cos(a), math.sin(a)
        want = (center[0] + (pt[0] - center[0]) * ca - (pt[1] - center[1]) * sa,
                center[1] + (pt[0] - center[0]) * sa + (pt[1] - center[1]) * ca)
        self.assertAlmostEqual(got[0], want[0], places=9)
        self.assertAlmostEqual(got[1], want[1], places=9)

    def test_rot_affine_zero_is_identity(self):
        M = P.adjust_rot_affine(0.0, (5.0, -5.0), 0.2, 0.2)
        want = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        self.assertTrue(np.allclose(M, want, atol=1e-12))

    def test_pipeline_replays_pan_exactly(self):
        # E2E na foto real: `adjust` com SÓ pan translada a silhueta EXATAMENTE em x
        # (sub-pixel, aplicado nos pontos em mm — a foto fica parada).
        base = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                  clearance=0.0, return_silhouette=True)[1]
        pan = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                 clearance=0.0, return_silhouette=True,
                                 adjust={"rot_deg": 0.0, "pan_mm": 0.5,
                                         "center": None})[1]
        self.assertEqual(len(pan), len(base))
        for (xa, ya), (xb, yb) in zip(pan, base):
            self.assertAlmostEqual(xa, xb + 0.5, places=9)
            self.assertAlmostEqual(ya, yb, places=9)


class TestPins(unittest.TestCase):
    """Pontos FIXOS do contorno (pins, v0.15): nós que o usuário reposicionou no
    --edit são salvos no sidecar e REAPLICADOS em toda execução — apply_pins deforma
    a silhueta extraída p/ passar EXATAMENTE por cada pin, com decaimento cos² ao
    longo do arco (PIN_FALLOFF_MM). É o canal p/ o usuário corrigir a segmentação
    (ex.: sombra que inflou a borda) de forma persistente."""

    @staticmethod
    def _square(step=0.1, side=10.0):
        # perímetro CCW denso do quadrado (0,0)-(side,-side) — Y p/ cima, quadrante
        # y ≤ 0, como a silhueta real (extract_outline: y = -py·mmpp)
        pts = []
        n = int(round(side / step))
        for i in range(n):                       # base: (0,-side) → (side,-side)
            pts.append((i * step, -side))
        for i in range(n):                       # direita: sobe
            pts.append((side, -side + i * step))
        for i in range(n):                       # topo: volta
            pts.append((side - i * step, 0.0))
        for i in range(n):                       # esquerda: desce
            pts.append((0.0, -i * step))
        return pts

    def test_empty_pins_is_noop_copy(self):
        sil = self._square()
        out = P.apply_pins(sil, [])
        self.assertEqual(out, sil)
        self.assertIsNot(out, sil)

    def test_pin_hits_exactly_and_decays_along_arc(self):
        sil = self._square()
        # pin: meio da base (5,−10) puxado 1 mm p/ DENTRO (sombra corrigida)
        j = min(range(len(sil)), key=lambda i: (sil[i][0] - 5.0) ** 2
                + (sil[i][1] + 10.0) ** 2)
        pin = (sil[j][0], sil[j][1] + 1.0)
        out = P.apply_pins(sil, [pin], falloff_mm=6.0)
        self.assertEqual(len(out), len(sil))
        # o vértice mais próximo vai EXATAMENTE ao pin (w=1 no centro da janela)
        self.assertAlmostEqual(out[j][0], pin[0], places=9)
        self.assertAlmostEqual(out[j][1], pin[1], places=9)
        # a 3 mm de arco (metade da janela) o peso cos² vale 0.5
        k = j + 30                               # 30 passos de 0.1 mm pela base
        d = math.hypot(out[k][0] - sil[k][0], out[k][1] - sil[k][1])
        self.assertAlmostEqual(d, 0.5, places=6)
        # além da janela (≥ 6 mm de arco) nada se move
        far = (j + len(sil) // 2) % len(sil)
        self.assertEqual(out[far], sil[far])

    def test_two_pins_apply_both(self):
        sil = self._square()
        j0 = min(range(len(sil)), key=lambda i: (sil[i][0] - 5.0) ** 2
                 + (sil[i][1] + 10.0) ** 2)      # meio da base
        j1 = min(range(len(sil)), key=lambda i: (sil[i][0] - 5.0) ** 2
                 + sil[i][1] ** 2)               # meio do topo (lado oposto)
        pins = [(sil[j0][0], sil[j0][1] + 0.8), (sil[j1][0], sil[j1][1] - 0.6)]
        out = P.apply_pins(sil, pins, falloff_mm=4.0)
        self.assertAlmostEqual(out[j0][1], pins[0][1], places=9)
        self.assertAlmostEqual(out[j1][1], pins[1][1], places=9)

    def test_sidecar_roundtrip_with_pins(self):
        # Sidecar SÓ com pins (rot/pan zerados) é EFETIVO: mantém o arquivo e volta
        # na leitura; save sem nada remove.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            P.save_adjust(img, 0.0, 0.0, None, pins=[(12.5, -3.25), (0.5, -9.0)])
            adj = P.load_adjust(img)
            self.assertIsNotNone(adj)
            self.assertEqual(adj["rot_deg"], 0.0)
            self.assertEqual(len(adj["pins"]), 2)
            self.assertAlmostEqual(adj["pins"][0][0], 12.5, places=6)
            self.assertAlmostEqual(adj["pins"][1][1], -9.0, places=6)
            self.assertIsNone(P.save_adjust(img, 0.0, 0.0, None))
            self.assertFalse(os.path.exists(P.adjust_path(img)))

    def test_legacy_sidecar_has_empty_pins(self):
        # Sidecar da v0.14 (sem a chave "pins") continua válido: pins = [].
        import tempfile
        import json as _json
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            with open(P.adjust_path(img), "w", encoding="utf-8") as fh:
                _json.dump({"rot_deg": 0.0, "pan_mm": 0.4, "center": None}, fh)
            adj = P.load_adjust(img)
            self.assertEqual(adj["pins"], [])

    def test_pipeline_replays_pins(self):
        # E2E na foto real: um pin desloca a silhueta localmente (passa exato por
        # ele) e o lado oposto do contorno fica INTACTO.
        base = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                  clearance=0.0, return_silhouette=True)[1]
        j = min(range(len(base)), key=lambda i: base[i][1])   # ponto mais baixo
        pin = (base[j][0], base[j][1] + 0.7)
        out = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                 clearance=0.0, return_silhouette=True,
                                 adjust={"rot_deg": 0.0, "pan_mm": 0.0,
                                         "center": None, "pins": [pin]})[1]
        self.assertEqual(len(out), len(base))
        dmin = min(math.hypot(x - pin[0], y - pin[1]) for (x, y) in out)
        self.assertLess(dmin, 1e-6)
        far = (j + len(base) // 2) % len(base)   # lado oposto: fora da janela
        self.assertEqual(out[far], base[far])


def _line_cubic(a, b):
    """Cúbica DEGENERADA na corda a→b (mesmo formato que o editor exporta p/ um
    trecho marcado como reta)."""
    return ((float(a[0]), float(a[1])),
            (a[0] + (b[0] - a[0]) / 3.0, a[1] + (b[1] - a[1]) / 3.0),
            (a[0] + 2.0 * (b[0] - a[0]) / 3.0, a[1] + 2.0 * (b[1] - a[1]) / 3.0),
            (float(b[0]), float(b[1])))


class TestFixedSegments(unittest.TestCase):
    """Segmentos FIXOS (v0.18): trecho do contorno com as DUAS pontas pinned é salvo
    no sidecar (geometria exata + flag de reta) e REAPLICADO em toda execução —
    apply_segments costura a geometria salva na silhueta e splice_fixed_cubics
    emite as cúbicas salvas LITERALMENTE na saída (o algoritmo não adiciona nós
    nem deforma o trecho protegido)."""

    @staticmethod
    def _bumped_square(step=0.1, side=10.0, x0=4.0, x1=6.0, depth=2.0):
        # quadrado CCW denso (Y p/ cima, y ≤ 0) com um CALOMBO p/ fora na base
        # entre x0 e x1 (sombra que inflou a borda) — o alvo do segmento fixo.
        pts = []
        n = int(round(side / step))
        for i in range(n):                       # base: (0,-side) → (side,-side)
            x = i * step
            y = -side - (depth if x0 < x < x1 else 0.0)
            pts.append((x, y))
        for i in range(n):                       # direita: sobe
            pts.append((side, -side + i * step))
        for i in range(n):                       # topo: volta
            pts.append((side - i * step, 0.0))
        for i in range(n):                       # esquerda: desce
            pts.append((0.0, -i * step))
        return pts

    def test_sidecar_roundtrip_with_segments(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            a, b = (2.0, -10.0), (8.0, -10.0)
            seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
            P.save_adjust(img, 0.0, 0.0, None, pins=[a, b], segments=[seg])
            adj = P.load_adjust(img)
            self.assertIsNotNone(adj)
            self.assertEqual(len(adj["segments"]), 1)
            got = adj["segments"][0]
            self.assertAlmostEqual(got["a"][0], 2.0, places=6)
            self.assertAlmostEqual(got["b"][1], -10.0, places=6)
            self.assertTrue(got["line"])
            for (px, py), (qx, qy) in zip(got["cubic"], seg["cubic"]):
                self.assertAlmostEqual(px, qx, places=6)
                self.assertAlmostEqual(py, qy, places=6)
            # zerar tudo (rot, pan, pins E segments) remove o sidecar
            self.assertIsNone(P.save_adjust(img, 0.0, 0.0, None))
            self.assertFalse(os.path.exists(P.adjust_path(img)))

    def test_segments_only_sidecar_is_effective(self):
        # Sidecar SÓ com segments (rot/pan/pins zerados) mantém o arquivo.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            a, b = (0.0, 0.0), (5.0, 0.0)
            seg = {"a": a, "b": b, "line": False, "cubic": _line_cubic(a, b)}
            path = P.save_adjust(img, 0.0, 0.0, None, segments=[seg])
            self.assertIsNotNone(path)
            self.assertTrue(os.path.exists(path))
            adj = P.load_adjust(img)
            self.assertEqual(len(adj["segments"]), 1)
            self.assertFalse(adj["segments"][0]["line"])

    def test_legacy_sidecar_has_empty_segments(self):
        # Sidecar ≤ v0.17 (sem a chave "segments") continua válido: segments = [].
        import tempfile
        import json as _json
        with tempfile.TemporaryDirectory() as td:
            img = os.path.join(td, "foo.jpg")
            with open(P.adjust_path(img), "w", encoding="utf-8") as fh:
                _json.dump({"rot_deg": 0.0, "pan_mm": 0.4, "center": None,
                            "pins": [[1.0, -1.0]]}, fh)
            adj = P.load_adjust(img)
            self.assertEqual(adj["segments"], [])

    def test_apply_segments_replaces_bumped_arc(self):
        sil = self._bumped_square()
        a, b = (2.0, -10.0), (8.0, -10.0)        # pontas FORA do calombo (já na sil)
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = P.apply_segments(sil, [seg])
        self.assertIn(a, out)                    # pontas EXATAS na silhueta nova
        self.assertIn(b, out)
        # o arco entre a e b virou a corda salva (calombo removido)…
        ia, ib = out.index(a), out.index(b)
        n = len(out)
        def arc(i0, i1):
            pts, k = [out[i0]], i0
            while k != i1:
                k = (k + 1) % n
                pts.append(out[k])
            return pts
        devs = [max(P._dist_point_seg(p, a, b) for p in cand)
                for cand in (arc(ia, ib), arc(ib, ia))]
        self.assertLess(min(devs), 1e-6)
        # …e o lado oposto (topo) ficou INTACTO
        self.assertIn((5.0, 0.0), out)

    def test_apply_segments_handles_cw_silhouette(self):
        # A escolha do arco é por MENOR DESVIO à geometria salva — funciona com a
        # silhueta em qualquer orientação (CW inclusive).
        sil = list(reversed(self._bumped_square()))
        a, b = (2.0, -10.0), (8.0, -10.0)
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = P.apply_segments(sil, [seg])
        self.assertIn(a, out)
        self.assertIn(b, out)
        base_pts = [p for p in out if abs(p[1] + 10.0) < 1e-9 and 2.0 <= p[0] <= 8.0]
        self.assertGreater(len(base_pts), 2)     # a corda está lá…
        self.assertFalse(any(p[1] < -10.0 - 1e-9 for p in out))   # …e o calombo saiu

    def test_apply_segments_far_segment_is_skipped(self):
        # Costura recusada (desvio > SEG_SPLICE_DEV_MM): avisa e devolve a silhueta
        # intacta (fallback = comportamento v0.17, só pins).
        sil = self._bumped_square()
        a, b = (200.0, -200.0), (260.0, -200.0)  # longe de tudo
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            out = P.apply_segments(sil, [seg])
        self.assertEqual(out, sil)
        self.assertIn("segmento fixo", err.getvalue().lower())

    def test_splice_fixed_cubics_emits_literally(self):
        import outline_editor as OE
        nodes = [(20.0 * math.cos(2 * math.pi * k / 12),
                  20.0 * math.sin(2 * math.pi * k / 12)) for k in range(12)]
        cub = OE.cubics_through_nodes(nodes)
        a, b = nodes[0], nodes[2]
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = P.splice_fixed_cubics(cub, [seg])
        # a cúbica salva sai LITERAL (bit a bit)…
        self.assertTrue(any(
            all(abs(p[0] - q[0]) < 1e-9 and abs(p[1] - q[1]) < 1e-9
                for p, q in zip(bez, seg["cubic"])) for bez in out))
        # …o nó intermediário do arco substituído SUMIU…
        self.assertFalse(any(math.hypot(bez[0][0] - nodes[1][0],
                                        bez[0][1] - nodes[1][1]) < 1e-6 for bez in out))
        # …e o caminho segue FECHADO e encadeado
        for k in range(len(out)):
            p3 = out[k][3]
            p0n = out[(k + 1) % len(out)][0]
            self.assertAlmostEqual(p3[0], p0n[0], places=6)
            self.assertAlmostEqual(p3[1], p0n[1], places=6)

    def test_fit_for_output_protects_fixed_arc(self):
        # Com um segmento fixo salvo, o ajuste NÃO adiciona nó no arco protegido e a
        # saída contém a cúbica salva literalmente — teste 4 do plano v0.18.
        sil = self._bumped_square(step=0.1, side=40.0, x0=15.0, x1=25.0, depth=3.0)
        a, b = (10.0, -40.0), (30.0, -40.0)
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        sil2 = P.apply_segments(sil, [seg])
        cub = P._fit_for_output(sil2, smooth_mm=2.0, min_dist_mm=6.0, segments=[seg])
        self.assertTrue(any(
            all(abs(p[0] - q[0]) < 1e-9 and abs(p[1] - q[1]) < 1e-9
                for p, q in zip(bez, seg["cubic"])) for bez in cub))
        # nenhum nó DENTRO do trecho protegido (a menos das pontas a e b)
        inner = [bez[0] for bez in cub
                 if a[0] + 0.5 < bez[0][0] < b[0] - 0.5 and abs(bez[0][1] + 40.0) < 0.5]
        self.assertEqual(inner, [])
        for k in range(len(cub)):                # fechado e encadeado
            p3 = cub[k][3]
            p0n = cub[(k + 1) % len(cub)][0]
            self.assertAlmostEqual(p3[0], p0n[0], places=6)
            self.assertAlmostEqual(p3[1], p0n[1], places=6)

    def test_pipeline_replays_segments(self):
        # E2E na foto real: um segmento fixo RETO entre dois pontos do contorno sai
        # como corda exata na silhueta; o lado oposto fica intacto.
        base = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                  clearance=0.0, return_silhouette=True)[1]
        n = len(base)
        j = min(range(n), key=lambda i: base[i][1])   # ponto mais baixo
        k, s = j, 0.0
        while s < 15.0:                          # anda ~15 mm de arco adiante
            k2 = (k + 1) % n
            s += math.hypot(base[k2][0] - base[k][0], base[k2][1] - base[k][1])
            k = k2
        a, b = base[j], base[k]
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = P.generate_outline(THERMPRO_JPG, min_radius=1.5, smooth_mm=8.0,
                                 clearance=0.0, return_silhouette=True,
                                 adjust={"rot_deg": 0.0, "pan_mm": 0.0, "center": None,
                                         "pins": [a, b], "segments": [seg]})[1]
        self.assertIn(a, out)
        self.assertIn(b, out)
        ia, ib = out.index(a), out.index(b)
        m = len(out)
        def arc(i0, i1):
            pts, kk = [out[i0]], i0
            while kk != i1:
                kk = (kk + 1) % m
                pts.append(out[kk])
            return pts
        devs = [max(P._dist_point_seg(p, a, b) for p in cand)
                for cand in (arc(ia, ib), arc(ib, ia))]
        self.assertLess(min(devs), 1e-6)         # um dos arcos é a corda salva
        far = base[(j + n // 2) % n]             # lado oposto: intacto
        self.assertIn(far, out)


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
        roots = P.cubic_roots(1.0, B, C, D)
        self.assertTrue(any(abs(t - r_dbl) < 1e-6 for t in roots), f"raiz dupla ausente: {roots}")
        self.assertTrue(any(abs(t - r_simple) < 1e-6 for t in roots), f"raiz simples ausente: {roots}")

    def test_three_distinct_roots_unchanged(self):
        # Regressão do ramo trigonométrico: 3 raízes reais distintas em [0,1].
        rr = (0.2, 0.5, 0.9)
        B = -(rr[0] + rr[1] + rr[2])
        C = rr[0] * rr[1] + rr[0] * rr[2] + rr[1] * rr[2]
        D = -rr[0] * rr[1] * rr[2]
        roots = sorted(P.cubic_roots(1.0, B, C, D))
        self.assertEqual(len(roots), 3)
        for got, want in zip(roots, rr):
            self.assertAlmostEqual(got, want, places=9)


class TestRemovedTolFitFlags(unittest.TestCase):
    """`--tol-fit`/`--fit-tol`/`--c-fit`/`--guide` saíram do CLI: o ramo por contenção era
    INALCANÇÁVEL desde o commit inicial (`anchored` ⟺ `floor is not None`, e os dois vinham
    de `args.tol_fit`), então `--tol-fit` emitia um Schneider puro sem garantia de conter a
    peça e `--c-fit`/`--guide` não tinham efeito NENHUM — o SVG saía idêntico com qualquer
    valor. O ajuste por contenção segue vivo na API (`fit_closed_beziers_contained`,
    `polygon_to_svg(anchored=False)`), que é onde ele sempre funcionou."""

    def test_flags_are_rejected_at_parse(self):
        for flag in ("--tol-fit", "--fit-tol", "--c-fit", "--guide"):
            with self.subTest(flag=flag):
                argv = ["--in", THERMPRO_JPG, flag]
                if flag != "--tol-fit":
                    argv.append("1")
                with self.assertRaises(SystemExit) as cm, \
                        contextlib.redirect_stderr(io.StringIO()):
                    P.main(argv)
                self.assertEqual(cm.exception.code, 2)

    def test_contained_fit_still_reachable_from_the_api(self):
        # A remoção é do CLI, não do algoritmo: quem quiser o mínimo por contenção
        # (com c_fit) continua chamando a API — e ela continua contendo a peça.
        shape = rounded_rect(50, 34, 8)
        guide = P.process_for_print(shape, min_radius=1.5, smooth_mm=8.0, clearance=0.5)
        _svg, cub, _rep = P.polygon_to_svg(guide, silhouette=shape, anchored=False,
                                           c_fit=0.0, return_fit=True)
        self.assertTrue(cub)
        self.assertAlmostEqual(P.size(P.flatten_beziers(cub))[0], P.size(shape)[0], places=6)


class TestCliDictValidation(unittest.TestCase):
    def test_unknown_dict_rejected_at_parse(self):
        # --dict inválido é rejeitado pelo argparse (choices da tabela DICT_CAPACITY) com
        # mensagem amigável — antes o getattr(cv2.aruco, ...) estourava AttributeError cru.
        import io
        from contextlib import redirect_stderr
        with self.assertRaises(SystemExit) as cm, redirect_stderr(io.StringIO()):
            P.main(["--in", THERMPRO_JPG, "--dict", "DICT_INEXISTENTE"])
        self.assertEqual(cm.exception.code, 2)


# =============================================================================
# I/O DE ARQUIVO — caminho com ACENTO e gravação que falha (nunca em silêncio)
# (nível F/Saída-CLI em docs/design.md §Testes)
# =============================================================================
class TestUnicodeImageIO(unittest.TestCase):
    """`cv2.imread`/`cv2.imwrite` usam a locale ANSI no Windows: num caminho com ACENTO
    o read devolve None (parece "arquivo não existe") e o write devolve False — SEM
    exceção. `load_image`/`write_image` passam os bytes pelo Python (unicode OK) e
    ERRAM ALTO quando a gravação falha. O nome de item acentuado é o caso normal aqui
    (`images/peça.jpg`), não a exceção."""

    def test_roundtrip_on_accented_path(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "acentuação")
            os.makedirs(d)
            img = np.full((8, 12, 3), 200, np.uint8)
            img[2:5, 3:9] = (10, 20, 30)
            path = os.path.join(d, "peça.png")
            P.write_image(path, img)
            self.assertTrue(os.path.exists(path))
            np.testing.assert_array_equal(P.load_image(path), img)

    def test_write_image_raises_when_unwritable(self):
        # cv2.imwrite devolvia False em SILÊNCIO (pasta inexistente, permissão, acento)
        # e o CLI seguia anunciando "overlay <path>" p/ um arquivo que não existia.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(OSError):
                P.write_image(os.path.join(td, "sem_esta_pasta", "x.png"),
                              np.zeros((4, 4, 3), np.uint8))

    def test_exif_orientation_matches_imread(self):
        """`load_image` decodifica em MEMÓRIA (imdecode) em vez de cv2.imread — e imread
        aplica a ORIENTAÇÃO EXIF, que toda foto de celular carrega. Se um bump de OpenCV
        parar de aplicar EXIF no imdecode, TODA foto retratada sairia girada em silêncio:
        este teste prende a equivalência com o imread no mesmo arquivo."""
        import struct
        import tempfile
        import cv2
        img = np.zeros((40, 80, 3), np.uint8)
        img[:, :20] = (0, 0, 255)                       # faixa assimétrica: giro é visível
        ok, buf = cv2.imencode(".jpg", img)
        self.assertTrue(ok)
        jpg = buf.tobytes()
        # APP1/Exif mínimo (little-endian) com Orientation(0x0112) = 6 → girar 90°.
        tiff = (b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", 1)
                + struct.pack("<HHII", 0x0112, 3, 1, 6) + struct.pack("<I", 0))
        exif = b"Exif\x00\x00" + tiff
        app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "exif6.jpg")
            with open(path, "wb") as fh:
                fh.write(jpg[:2] + app1 + jpg[2:])      # APP1 logo após o SOI
            ref = cv2.imread(path, cv2.IMREAD_COLOR)    # o comportamento de referência
            got = P.load_image(path)
            self.assertEqual(got.shape, (80, 40, 3))    # girado: 80x40, não 40x80
            self.assertEqual(got.shape, ref.shape)
            np.testing.assert_array_equal(got, ref)

    def test_load_image_raises_on_corrupt_file(self):
        # Arquivo EXISTE mas não é imagem decodificável → mesmo erro de sempre
        # (FileNotFoundError), não um None silencioso rio abaixo.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "não_é_imagem.jpg")
            with open(path, "wb") as fh:
                fh.write(b"isto nao e um JPEG")
            with self.assertRaises(FileNotFoundError):
                P.load_image(path)


@unittest.skipUnless(os.path.exists(THERMPRO_JPG), "thermpro.jpg ausente")
class TestCliFileErrors(unittest.TestCase):
    """O CLI nunca anuncia OK por uma saída que não foi gravada, e falha de arquivo
    sai como ERRO de CLI (exit 2) em vez de traceback cru na cara do usuário."""

    def test_overlay_really_written_on_accented_path(self):
        # REGRESSÃO: o CLI imprimia "OK ... overlay <path>" mesmo sem ter gravado o PNG
        # (imwrite falha em caminho com acento e o retorno nunca era checado) — e o
        # overlay é o GATE VISUAL do processo ("olhe o PNG antes de aceitar o SVG").
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "acentuação")
            os.makedirs(d)
            out = os.path.join(d, "peça.svg")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = P.main(["--in", THERMPRO_JPG, "--out", out])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(out))
            self.assertTrue(os.path.exists(os.path.join(d, "_overlay_peça.png")))

    def test_unreadable_input_exits_clean(self):
        # A foto EXISTE (passa o os.path.exists do main) mas não decodifica: antes subia
        # FileNotFoundError cru até o traceback; agora é erro de CLI com a causa no stderr.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            bad = os.path.join(td, "quebrada.jpg")
            with open(bad, "wb") as fh:
                fh.write(b"nao sou um JPEG")
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = P.main(["--in", bad, "--out", os.path.join(td, "o.svg")])
            self.assertEqual(rc, 2)
            self.assertIn("quebrada.jpg", err.getvalue())

    def test_unwritable_output_exits_clean(self):
        # --out apontando p/ uma PASTA (erro de digitação comum: `--out images/`): a
        # gravação do .svg estoura OSError → erro de CLI, não traceback. Pasta que só
        # não existe AINDA não é erro: write_overlay já faz os.makedirs do destino.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "uma_pasta")
            os.makedirs(d)
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = P.main(["--in", THERMPRO_JPG, "--out", d])
            self.assertEqual(rc, 2)
            self.assertTrue(err.getvalue().startswith("ERRO"))


class TestTracedCli(unittest.TestCase):
    """v0.22 — contrato do `--traced` no CLI: o SCAN é a entrada (não há segunda
    imagem a passar), o `--level auto` é implícito e as flags que só fazem sentido
    sobre uma FOTO avisam que não valem ali."""

    @staticmethod
    def _args(**kw):
        import argparse
        base = dict(in_path="scan.jpg", traced=False, level=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_level_is_auto_with_traced_and_off_without(self):
        self.assertEqual(P._resolve_level(self._args()), "off")
        self.assertEqual(P._resolve_level(self._args(traced=True)), "auto")

    def test_explicit_level_off_still_wins(self):
        self.assertEqual(P._resolve_level(self._args(traced=True, level="off")), "off")

    def test_synthetic_namespace_without_level_defaults_to_off(self):
        # Namespaces sintéticos dos testes antecedem flags novas (convenção do repo).
        import argparse
        self.assertEqual(P._resolve_level(argparse.Namespace(in_path="f.jpg")), "off")

    def test_two_photo_flags_are_gone(self):
        # A fusão 2-fotos saiu inteira (v0.22): o argparse tem de RECUSAR os flags
        # antigos com exit 2, não aceitá-los calado nem estourar um traceback. O
        # `--trace <scan>` antigo cai como PREFIXO ambíguo (--traced/--trace-smooth-mm),
        # e a própria mensagem do argparse aponta o substituto.
        for flag in ("--in2", "--fuse-grow", "--trace", "--trace-align"):
            with self.subTest(flag=flag):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), \
                     contextlib.redirect_stdout(io.StringIO()), \
                     self.assertRaises(SystemExit) as cm:
                    P.main(["--in", THERMPRO_JPG, flag, "x"])
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("--trace" if flag == "--trace" else flag, err.getvalue())

    def test_traced_takes_the_scan_as_the_only_input(self):
        # O scan entra por --in; não há mais um segundo caminho de imagem no CLI.
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = P.main(["--in", "nao_existe_traçado.jpg", "--traced"])
        self.assertEqual(rc, 2)
        self.assertIn("nao_existe_traçado.jpg", err.getvalue())

    def test_photo_only_flags_warn_under_traced(self):
        # O modo traço não chama o segment_tool: passar --shadow/--val-frac ali é
        # engano do usuário e tem de ser dito (senão ele calibra uma flag inerte).
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            P.main(["--in", "nao_existe.jpg", "--traced", "--shadow", "remove",
                    "--val-frac", "0.8"])
        self.assertIn("--shadow", err.getvalue())
        self.assertIn("--val-frac", err.getvalue())

    def test_trace_smooth_alone_warns(self):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            P.main(["--in", "nao_existe.jpg", "--trace-smooth-mm", "1.0"])
        self.assertIn("--trace-smooth-mm sem --traced", err.getvalue())

    def test_trace_smooth_default_reaches_the_pipeline(self):
        # Namespace sintético sem a flag nova continua caindo no default (convenção).
        import argparse
        kw = P._pipeline_kwargs(argparse.Namespace(
            **{k: v for k, v in vars(TestEditFlowGuards._cli_args()).items()}), None, None)
        self.assertEqual(kw["trace_smooth_mm"], P.TRACE_SMOOTH_MM)
        self.assertFalse(kw["traced"])

    def test_edit_flow_saves_the_sidecar_next_to_the_input(self):
        # Ponta-a-ponta do --edit (pipeline e GUI mockados). Com entrada única a
        # fonte da geometria É o --in nos dois modos, então o sidecar mora sempre ao
        # lado dele — no modo traço, ao lado do SCAN (que é o que entra).
        import tempfile
        from unittest import mock
        import outline_editor as OE
        rect = np.full((16, 16, 3), 255, np.uint8)
        sil = [(0.0, 0.0), (2.0, 0.0), (2.0, -2.0), (0.0, -2.0)]
        cub = [((0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (2.0, -2.0)),
               ((2.0, -2.0), (1.0, -2.0), (0.0, -2.0), (0.0, 0.0))]
        adj_out = {"rot_deg": 1.5, "pan_mm": 0.0, "center": [1.0, -1.0],
                   "pins": [[0.5, -0.5]], "segments": []}
        with tempfile.TemporaryDirectory() as td:
            args = TestEditFlowGuards._cli_args()
            args.in_path = os.path.join(td, "peça_traced.jpg")
            args.traced = True
            args.level = None
            out = os.path.join(td, "peça_traced.svg")
            with mock.patch.object(P, "generate_outline",
                                   return_value=(sil, sil, sil, rect, 0.125, 0.125)), \
                 mock.patch.object(P, "_fit_for_output", return_value=cub), \
                 mock.patch.object(OE, "run_editor", return_value=(cub, rect, adj_out)), \
                 contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                code = P._edit_flow(args, out, "peça_traced", os.path.join(td, "_o.png"), None)
            self.assertEqual(code, 0)
            self.assertTrue(os.path.exists(os.path.join(td, "peça_traced.adjust.json")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
