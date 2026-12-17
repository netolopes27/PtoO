#!/usr/bin/env python3
# =============================================================================
# test_pipeline.py — Params / Edits / Result e os estágios com cache (F1.7)
# -----------------------------------------------------------------------------
# Três blocos:
#   A. Contrato: Params/Edits validam e serializam; Result é JSON.
#   B. Cache por estágio: mudar uma fatia de parâmetros refaz só dali para baixo,
#      sem estado global; avisos de estágio em cache são reemitidos.
#   C. Ponta a ponta na foto e no traço reais — portados da v1 (TestEndToEnd*,
#      TestSilhouetteRef, TestOutputFitSourceOfTruth, replays de pins/segmentos)
#      para a API nova (Pipeline.run em vez de generate_outline/polygon_to_svg).
# =============================================================================

import json
import math
import os
import re
import unittest
from unittest import mock

import cv2
import numpy as np

from ptoo import contour as C
from ptoo import geom as G
from ptoo import maskops as M
from ptoo import parallax as PX
from ptoo import pipeline as PL
from ptoo.fit import anchored as F
from ptoo.imageio import load_image
from ptoo.pipeline import Edits, Params, Pipeline
from tests.test_constraints import TestFixedSegments, _line_cubic
from tests.test_fit import rounded_rect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THERMPRO_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro.jpg")
THERMPRO_TRACED_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro_traced.jpg")

_PIPES = {}


def pipe(path):
    """Um Pipeline por imagem, compartilhado entre os testes (o cache o torna barato)."""
    if path not in _PIPES:
        _PIPES[path] = Pipeline(load_image(path))
    return _PIPES[path]


def synthetic_rect_scene():
    """'Foto retificada' sintética: retângulo escuro sobre miolo branco (50×50 mm a 8 px/mm)."""
    img = np.full((400, 400, 3), 255, np.uint8)
    cv2.rectangle(img, (120, 80), (280, 320), (30, 30, 30), -1)
    return img


def fake_rectify(rect, camera=None, base_refs=None):
    return mock.patch.object(PL, "rectify_photo", return_value={
        "rect": rect, "mmpp": 0.125, "confidence": 1.0, "camera": camera,
        "base_refs": base_refs})


# =============================================================================
# A. CONTRATO
# =============================================================================
class TestParams(unittest.TestCase):
    def test_defaults_are_the_ai_recipe(self):
        # A receita geral (IA sem cliques) é o default: abrir uma foto já dá o pocket certo.
        p = Params()
        self.assertEqual((p.method, p.shadow, p.symmetry, p.humble, p.shape),
                         ("ai", "remove", "none", "auto", "off"))
        self.assertEqual((p.smooth_mm, p.min_dist_mm, p.pocket_eps_mm, p.mask_smooth_mm,
                          p.mask_smooth_keep_bumps), (2.5, 10.0, 0.0, 2.0, True))
        self.assertEqual((p.val_frac, p.trace_smooth_mm, p.line_tol_mm, p.arc_tol_mm),
                         (0.30, 0.5, 0.3, 0.3))

    def test_defaults_come_from_the_module_constants(self):
        from ptoo.fit import primitives as FP
        p = Params()
        self.assertEqual((p.line_tol_mm, p.arc_tol_mm, p.corner_radius_mm),
                         (FP.LINE_TOL_MM, FP.ARC_TOL_MM, FP.CORNER_RADIUS_MM))
        self.assertEqual((p.min_dist_mm, p.val_frac), (PL.ANCHOR_MIN_DIST_MM, PL.SEG_VAL_FRAC))

    def test_level_defaults_by_method(self):
        self.assertEqual(Params().effective_level, "auto")          # a IA (padrão)
        self.assertEqual(Params(method="ai", level="off").effective_level, "off")
        self.assertEqual(Params(method="photo").effective_level, "off")
        self.assertEqual(Params(method="trace").effective_level, "auto")
        self.assertEqual(Params(method="trace", level="off").effective_level, "off")

    def test_invalid_values_raise_in_english(self):
        for bad in ({"method": "magic"}, {"shadow": "on"}, {"min_dist_mm": -1},
                    {"smooth_mm": "2"}, {"level": "maybe"}):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "must be"):
                    Params(**bad)

    def test_json_roundtrip_and_unknown_keys(self):
        p = Params(min_dist_mm=4.0, symmetry="vertical")
        self.assertEqual(Params.from_json(json.loads(json.dumps(p.to_json()))), p)
        self.assertEqual(Params.from_json({"min_dist_mm": 4}).min_dist_mm, 4)
        with self.assertRaisesRegex(ValueError, "unknown parameter"):
            Params.from_json({"clearance": 1.0})       # removido na v2 (era inerte)

    def test_removed_knobs_are_gone(self):
        names = set(Params().to_json())
        for gone in ("clearance", "min_radius", "pan_mm", "polyline", "faithful", "simplify_mm"):
            self.assertNotIn(gone, names)


class TestEdits(unittest.TestCase):
    def test_rotation_needs_center(self):
        with self.assertRaises(ValueError):
            Edits(rot_deg=1.0)
        self.assertFalse(Edits(rot_deg=1.0, center=(0, 0)).is_empty)
        self.assertTrue(Edits().is_empty)

    def test_json_roundtrip(self):
        a, b = (1.0, 2.0), (3.0, 2.0)
        e = Edits(rot_deg=-0.5, center=(10, 20), pins=[a, b],
                  segments=[{"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}])
        e2 = Edits.from_json(json.loads(json.dumps(e.to_json())))
        self.assertEqual(e2, e)


# =============================================================================
# B. CACHE POR ESTÁGIO
# =============================================================================
class TestStageCache(unittest.TestCase):
    def setUp(self):
        self.rect = synthetic_rect_scene()
        self.patch = fake_rectify(self.rect)
        self.patch.start()
        self.pl = Pipeline(self.rect)

    def tearDown(self):
        self.patch.stop()

    def reran(self, before):
        return {s for s in Pipeline.STAGES if self.pl.runs[s] != before[s]}

    def test_same_params_rerun_nothing(self):
        p = Params(smooth_mm=2.0, min_dist_mm=6.0)
        r1 = self.pl.run(p)
        before = dict(self.pl.runs)
        r2 = self.pl.run(p)
        self.assertEqual(self.reran(before), set())
        self.assertEqual(r1.cubics, r2.cubics)
        self.assertEqual(r1.metrics, r2.metrics)

    def test_fit_param_reruns_only_fit(self):
        self.pl.run(Params(smooth_mm=2.0, min_dist_mm=6.0))
        before = dict(self.pl.runs)
        self.pl.run(Params(smooth_mm=2.0, min_dist_mm=3.0))
        self.assertEqual(self.reran(before), {"fit"})

    def test_mask_param_reruns_from_mask(self):
        self.pl.run(Params(smooth_mm=2.0))
        before = dict(self.pl.runs)
        self.pl.run(Params(smooth_mm=2.0, mask_smooth_mm=1.0))
        self.assertEqual(self.reran(before), {"mask", "orient", "outline", "fit"})

    def test_segmentation_param_reruns_from_segment(self):
        self.pl.run(Params(smooth_mm=2.0))
        before = dict(self.pl.runs)
        self.pl.run(Params(smooth_mm=2.0, val_frac=0.5))
        self.assertEqual(self.reran(before),
                         {"segment", "precision", "mask", "orient", "outline", "fit"})

    def test_trace_only_param_does_not_touch_photo_segmentation(self):
        # trace_smooth_mm não entra na chave do segmento da FOTO.
        self.pl.run(Params(smooth_mm=2.0))
        before = dict(self.pl.runs)
        self.pl.run(Params(smooth_mm=2.0, trace_smooth_mm=1.0))
        self.assertEqual(self.reran(before), set())

    def test_edits_rerun_from_their_stage(self):
        r0 = self.pl.run(Params(smooth_mm=2.0))
        before = dict(self.pl.runs)
        pin = max(r0.silhouette, key=lambda q: q[0])
        self.pl.run(Params(smooth_mm=2.0), Edits(pins=[(pin[0] + 0.5, pin[1])]))
        self.assertEqual(self.reran(before), {"outline", "fit"})
        before = dict(self.pl.runs)
        self.pl.run(Params(smooth_mm=2.0), Edits(rot_deg=1.0, center=(25.0, -25.0)))
        self.assertEqual(self.reran(before), {"orient", "outline", "fit"})

    def test_notices_of_cached_stages_are_replayed(self):
        p = Params(smooth_mm=2.0, shape="rect", corner_radius_mm=40.0)   # não cabe → fallback
        r1 = self.pl.run(p)
        r2 = self.pl.run(p)
        self.assertIn("shape_fallback", [n.code for n in r1.notices])
        self.assertEqual([n.code for n in r1.notices], [n.code for n in r2.notices])

    def test_shape_report_survives_the_cache(self):
        # Portado de test_shape_report_comes_back_through_the_api (v1): o relato do modelo
        # declarado chega pelo Result também quando o fit vem do cache.
        p = Params(smooth_mm=1.0, shape="rect", corner_radius_mm=3.0)
        r1 = self.pl.run(p)
        before = dict(self.pl.runs)
        r2 = self.pl.run(p)
        self.assertEqual(self.reran(before), set())
        self.assertEqual(r1.metrics["shape"]["shape"], "rect")
        self.assertAlmostEqual(r1.metrics["shape"]["r"], 3.0 + p.clearance_mm, delta=0.15)
        self.assertEqual(r2.metrics["shape"], r1.metrics["shape"])
        self.assertEqual(r2.cubics, r1.cubics)

    def test_pipelines_do_not_share_state(self):
        other = Pipeline(self.rect)
        self.pl.run(Params(smooth_mm=2.0))
        self.assertEqual(sum(other.runs.values()), 0)
        self.assertFalse(hasattr(F, "_ANCHORED_CACHE"))     # o cache global da v1 sumiu


class TestResult(unittest.TestCase):
    def test_metric_measures_the_curve_it_wrote(self):
        """O `contains` descreve a curva que vai para o SVG: as métricas são medidas em
        Result.cubics, e o width/height do SVG é a bbox dessas cúbicas."""
        rect = synthetic_rect_scene()
        with fake_rectify(rect):
            r = Pipeline(rect).run(Params())
        want = C.coverage(G.flatten_beziers(r.cubics), r.silhouette_ref,
                          tol_mm=C.CONTAIN_TOL_MM)
        self.assertAlmostEqual(r.metrics["contain"], want, places=9)
        svg = r.svg("x")
        w = float(re.search(r'width="([\d.]+)mm"', svg).group(1))
        h = float(re.search(r'height="([\d.]+)mm"', svg).group(1))
        self.assertAlmostEqual(w, r.metrics["pocket_mm"][0], places=3)
        self.assertAlmostEqual(h, r.metrics["pocket_mm"][1], places=3)

    def test_to_json_is_serializable(self):
        rect = synthetic_rect_scene()
        with fake_rectify(rect):
            r = Pipeline(rect).run(Params(shape="rect", corner_radius_mm=2.0))
        doc = json.loads(json.dumps(r.to_json()))
        self.assertEqual(doc["metrics"]["beziers"], len(r.cubics))
        self.assertEqual(len(doc["cubics"][0]), 4)

    def test_overlay_is_the_rectified_image_size(self):
        rect = synthetic_rect_scene()
        with fake_rectify(rect):
            r = Pipeline(rect).run(Params())
        self.assertEqual(r.overlay().shape, rect.shape)

    def test_pocket_is_not_smaller_than_the_part(self):
        shape = rounded_rect(50, 34, 8)
        tw, th = G.size(shape)
        pocket = PL._stage_fit(shape, Params(smooth_mm=1.0, min_dist_mm=6.0), Edits())["cubics"]
        pw, ph = G.size(G.flatten_beziers(pocket))
        self.assertGreaterEqual(pw, tw - 0.15)
        self.assertGreaterEqual(ph, th - 0.15)

    def test_fit_protects_fixed_arc(self):
        # Portado de test_fit_for_output_protects_fixed_arc (v1): com um segmento fixo o
        # ajuste não põe nó no arco protegido e a cúbica salva sai literal.
        from ptoo import constraints as K
        sil = TestFixedSegments._bumped_square(step=0.1, side=40.0, x0=15.0, x1=25.0, depth=3.0)
        a, b = (10.0, -40.0), (30.0, -40.0)
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        sil2 = K.apply_segments(sil, [seg])
        cub = PL._stage_fit(sil2, Params(smooth_mm=2.0, min_dist_mm=6.0),
                            Edits(segments=[seg]))["cubics"]
        self.assertTrue(any(
            all(abs(p[0] - q[0]) < 1e-9 and abs(p[1] - q[1]) < 1e-9
                for p, q in zip(bez, seg["cubic"])) for bez in cub))
        inner = [bez[0] for bez in cub
                 if a[0] + 0.5 < bez[0][0] < b[0] - 0.5 and abs(bez[0][1] + 40.0) < 0.5]
        self.assertEqual(inner, [])
        for k in range(len(cub)):
            p3, p0n = cub[k][3], cub[(k + 1) % len(cub)][0]
            self.assertAlmostEqual(p3[0], p0n[0], places=6)
            self.assertAlmostEqual(p3[1], p0n[1], places=6)


# =============================================================================
# C. PONTA A PONTA (fotos reais)
# =============================================================================
class TestEdgeContact(unittest.TestCase):
    """Aviso de peça encostando na borda da área branca (roadmap herdado, F5.4): o contorno
    é cortado ali e o pocket sai menor que a peça."""

    def test_contact_length_per_side(self):
        m = np.zeros((100, 200), np.uint8)
        m[60:100, 20:60] = 255                     # 40 px na borda de baixo
        m[10:30, 190:200] = 255                    # 20 px na borda da direita
        got = PL.edge_contact_mm(m, 0.5)
        self.assertEqual(got, {"bottom": 20.0, "right": 10.0})
        self.assertEqual(PL.edge_contact_mm(np.zeros((50, 50), np.uint8), 0.5), {})

    def test_warns_when_the_part_is_cut_by_the_edge(self):
        rect = np.full((400, 400, 3), 255, np.uint8)
        cv2.rectangle(rect, (120, 200), (280, 399), (30, 30, 30), -1)
        with fake_rectify(rect):
            r = Pipeline(rect).run(Params())
        n = [x for x in r.notices if x.code == "outline_at_image_edge"]
        self.assertEqual(len(n), 1)
        self.assertEqual(n[0].data["sides"], {"bottom": 20.125})
        self.assertIn("bottom", n[0].message)
        self.assertTrue(n[0].message.isascii())

    def test_no_warning_for_a_centered_part(self):
        rect = synthetic_rect_scene()
        with fake_rectify(rect):
            r = Pipeline(rect).run(Params())
        self.assertNotIn("outline_at_image_edge", [x.code for x in r.notices])


class TestEndToEndThermpro(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # a segmentação da foto (a reserva sem o modelo) de ponta a ponta
        cls.res = pipe(THERMPRO_JPG).run(Params(method="photo"))
        cls.sil = cls.res.silhouette
        cls.cubics = cls.res.cubics
        cls.flat = G.flatten_beziers(cls.cubics, seg=24)

    def test_all_markers_detected(self):
        self.assertAlmostEqual(pipe(THERMPRO_JPG)._memo["rectify"][1]["confidence"], 1.0)

    def test_scale_plausible(self):
        w, h = G.size(self.sil)
        self.assertTrue(55.0 <= w <= 90.0, f"largura {w:.1f} mm fora do plausível")
        self.assertTrue(55.0 <= h <= 90.0, f"altura {h:.1f} mm fora do plausível")

    def test_fit_contains_tool(self):
        self.assertGreaterEqual(C.coverage(self.flat, self.sil), 0.99)

    def test_clean_line_no_serrilhado(self):
        self.assertLess(C.boundary_roughness(self.flat, win_mm=2.0), 0.15)

    def test_print_rule_min_radius(self):
        self.assertGreaterEqual(G.min_corner_radius(self.flat), 1.0)


    def test_few_nodes(self):
        self.assertLessEqual(len(self.cubics), 45)


    def test_default_pocket_contains(self):
        flat = G.flatten_beziers(self.res.cubics, seg=40)
        self.assertGreaterEqual(C.coverage(flat, self.sil), 0.99)
        pw, ph = G.size(flat)
        tw, th = G.size(self.sil)
        self.assertLess(abs(pw - tw), 2.0)
        self.assertLess(abs(ph - th), 2.0)
        self.assertEqual(self.res.metrics["beziers"], len(self.res.cubics))

    def test_level_auto_is_noop_on_leveled_photo(self):
        sil2 = pipe(THERMPRO_JPG).run(Params(method="photo", level="auto")).silhouette
        self.assertEqual(sil2, self.sil)

    def test_dense_pocket_contour_is_simple(self):
        cub = F.fit_closed_beziers_anchored(self.sil, smooth_mm=2.0, min_dist_mm=0.6,
                                            line_tol_mm=0)
        self.assertGreater(len(cub), 50)
        self.assertEqual(F._self_intersecting_indices(cub), set())
        self.assertGreaterEqual(C.coverage(G.flatten_beziers(cub, seg=40), self.sil), 0.99)

    def test_reference_silhouette_is_the_raw_one(self):
        # Portado de TestSilhouetteRef: com mask_smooth_mm a referência do `contains` é a
        # silhueta CRUA (perímetro ≥, área ~igual).
        r = pipe(THERMPRO_JPG).run(Params(method="photo", mask_smooth_mm=2.0))
        sil, ref = r.silhouette, r.silhouette_ref
        self.assertGreaterEqual(G._perimeter(ref), G._perimeter(sil) - 1e-6)
        self.assertLess(abs(abs(G.signed_area(ref)) - abs(G.signed_area(sil)))
                        / abs(G.signed_area(sil)), 0.05)

    def test_humble_auto_dormant_on_good_photo(self):
        r_auto = pipe(THERMPRO_JPG).run(Params(method="photo", humble="auto"))
        r_off = pipe(THERMPRO_JPG).run(Params(method="photo", humble="off"))
        self.assertFalse(r_auto.humble_report["active"])
        self.assertGreaterEqual(r_auto.humble_report["firm_frac"], M.HUMBLE_MIN_FIRM_FRAC)
        self.assertEqual(r_auto.silhouette, r_off.silhouette)
        self.assertEqual(r_auto.cubics, r_off.cubics)
        self.assertIn("firm_frac", r_auto.metrics)
        self.assertNotIn("firm_frac", r_off.metrics)


    def test_pins_replay(self):
        base = self.sil
        j = min(range(len(base)), key=lambda i: base[i][1])   # ponto mais baixo
        pin = (base[j][0], base[j][1] + 0.7)
        out = pipe(THERMPRO_JPG).run(Params(method="photo"), Edits(pins=[pin])).silhouette
        self.assertEqual(len(out), len(base))
        self.assertLess(min(math.hypot(x - pin[0], y - pin[1]) for (x, y) in out), 1e-6)
        far = (j + len(base) // 2) % len(base)
        self.assertEqual(out[far], base[far])

    def test_lone_pins_are_exact_nodes_of_the_emitted_curve(self):
        # F7.3: antes a curva passava a 0,07–0,13 mm destes pins (e até 1,3 mm noutras
        # peças), sem nó neles; dentro, fora, com outro min_dist — todo pin vira nó
        r0 = pipe(THERMPRO_JPG).run(Params(shadow="remove"))
        nodes = [b[0] for b in r0.cubics]
        cx = sum(p[0] for p in nodes) / len(nodes)
        cy = sum(p[1] for p in nodes) / len(nodes)
        pins = []
        for k, d in ((1, 1.0), (3, 3.0), (5, -0.7)):
            p = nodes[k * len(nodes) // 7]
            L = math.hypot(p[0] - cx, p[1] - cy)
            pins.append((p[0] + d * (p[0] - cx) / L, p[1] + d * (p[1] - cy) / L))
        for md in (10.0, 6.0):
            r = pipe(THERMPRO_JPG).run(Params(shadow="remove", min_dist_mm=md), Edits(pins=pins))
            starts = [b[0] for b in r.cubics]
            for pin in pins:
                self.assertIn(pin, starts, (md, pin))
            self.assertGreaterEqual(r.metrics["contain"], 0.99)

    def test_segments_replay(self):
        base = self.sil
        n = len(base)
        j = min(range(n), key=lambda i: base[i][1])
        k, s = j, 0.0
        while s < 15.0:                          # ~15 mm de arco adiante
            k2 = (k + 1) % n
            s += math.hypot(base[k2][0] - base[k][0], base[k2][1] - base[k][1])
            k = k2
        a, b = base[j], base[k]
        seg = {"a": a, "b": b, "line": True, "cubic": _line_cubic(a, b)}
        out = pipe(THERMPRO_JPG).run(Params(), Edits(pins=[a, b], segments=[seg])).silhouette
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
        devs = [max(G._dist_point_seg(p, a, b) for p in cand)
                for cand in (arc(ia, ib), arc(ib, ia))]
        self.assertLess(min(devs), 1e-6)
        self.assertIn(base[(j + n // 2) % n], out)

    def test_manual_rotation_turns_photo_and_contour_together(self):
        # Novo na v2 (a v1 testava o pan, removido): girar 90° troca largura e altura do
        # objeto, e a máscara continua sobre a foto girada.
        (cx, cy) = (sum(x for x, _ in self.sil) / len(self.sil),
                    sum(y for _, y in self.sil) / len(self.sil))
        r = pipe(THERMPRO_JPG).run(Params(), Edits(rot_deg=90.0, center=(cx, cy)))
        w0, h0 = G.size(self.sil)
        w1, h1 = G.size(r.silhouette)
        self.assertAlmostEqual(w1, h0, delta=0.6)
        self.assertAlmostEqual(h1, w0, delta=0.6)
        self.assertEqual(r.rectified.shape, self.res.rectified.shape)


class TestEndToEndTraced(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tr = pipe(THERMPRO_TRACED_JPG).run(Params(method="trace", level="off",
                                                      mask_smooth_mm=0.0))
        cls.sil, cls.ref = cls.tr.silhouette, cls.tr.silhouette_ref
        cls.sil_photo = pipe(THERMPRO_JPG).run(Params()).silhouette

    def test_dimensions_come_from_the_trace(self):
        w, h = G.size(self.sil)
        self.assertAlmostEqual(w, 70.25, delta=1.5)
        self.assertAlmostEqual(h, 73.38, delta=1.5)

    def test_trace_is_wider_than_the_photo_silhouette(self):
        pw, ph = G.size(self.sil_photo)
        tw, th = G.size(self.sil)
        self.assertGreater(tw - pw, 1.0)
        self.assertGreater(th - ph, 1.0)
        self.assertLess(tw - pw, 6.0)
        self.assertLess(th - ph, 6.0)

    def test_gate_reference_is_the_trace_itself(self):
        self.assertIs(self.ref, self.sil)

    def test_auto_level_is_the_trace_default_and_straightens(self):
        def residual(sil):
            (_c, _wh, ang) = cv2.minAreaRect(np.array(sil, np.float32))
            return abs(M.snap90(ang))
        self.assertGreater(residual(self.sil), 1.0)            # cru: torto
        r = pipe(THERMPRO_TRACED_JPG).run(Params(method="trace"))   # level=None → auto
        self.assertLess(residual(r.silhouette), M.LEVEL_MIN_DEG)
        self.assertIsNotNone(r.level_deg)
        self.assertIn("level_applied", [n.code for n in r.notices])

    @staticmethod
    def _chatter(sil, win=3.0):
        """Tremida = perímetro excedente (%) sobre o próprio low-pass."""
        rp = G.resample_uniform(sil, 0.2, closed=True)
        return 100.0 * (G._perimeter(rp) / G._perimeter(G.lowpass_closed(rp, win, 0.2)) - 1.0)

    def test_traced_boundary_is_cleaner_than_the_photo(self):
        raw = pipe(THERMPRO_TRACED_JPG).run(
            Params(method="trace", level="off", trace_smooth_mm=0.0)).silhouette
        self.assertGreater(self._chatter(raw), self._chatter(self.sil_photo))
        self.assertLess(self._chatter(self.sil), self._chatter(self.sil_photo))

    def test_cleanup_does_not_move_the_dimensions(self):
        raw = pipe(THERMPRO_TRACED_JPG).run(
            Params(method="trace", level="off", trace_smooth_mm=0.0)).silhouette
        rw, rh = G.size(raw)
        cw, ch = G.size(self.sil)
        self.assertLess(abs(rw - cw), 0.5)
        self.assertLess(abs(rh - ch), 0.5)

    def test_humble_is_vetoed_by_the_trace(self):
        r = pipe(THERMPRO_TRACED_JPG).run(Params(method="trace", level="off", humble="on"))
        self.assertIsNone(r.humble_report)
        self.assertIn("humble_ignored", [n.code for n in r.notices])

    def test_photo_only_params_do_not_change_the_geometry(self):
        r = pipe(THERMPRO_TRACED_JPG).run(Params(method="trace", level="off", mask_smooth_mm=0.0,
                                                 shadow="off", val_frac=0.8))
        self.assertEqual(r.silhouette, self.sil)


# =============================================================================
# F8.1 — CORTE MÁXIMO (o quanto o pocket corta a peça, em mm)
# =============================================================================
# foto justa (sem keep_bumps come o degrau); folga mínima: os cortes medidos são de antes dela
TIGHT = dict(method="photo", min_dist_mm=4.0, clearance_mm=0.05)


class TestMaxCut(unittest.TestCase):
    """Medido no thermpro (2026-12-14): o photo_tight sem `keep_bumps` comia 0,56 mm do degrau
    esquerdo com contém 0,9999; com `keep_bumps`, 0,13 mm (ruído). Com simetria, a referência é
    a foto ANTES do espelhamento: o resultado aprovado pelo usuário corta 0,34 mm da foto na
    curva de baixo à direita, e contra a silhueta espelhada isso some (0,06 mm)."""

    def cut_codes(self, r):
        return [n for n in r.notices if n.code == "pocket_cuts_part"]

    def test_metric_is_the_depth_on_the_emitted_curve(self):
        r = pipe(THERMPRO_JPG).run(Params(**TIGHT, mask_smooth_keep_bumps=True))
        depth, at = C.max_cut(G.flatten_beziers(r.cubics), r.silhouette_seen)
        self.assertAlmostEqual(r.metrics["max_cut_mm"], depth, places=9)
        self.assertEqual(r.metrics["max_cut_at_mm"], list(at))
        self.assertLess(r.metrics["max_cut_mm"], C.MAX_CUT_WARN_MM)
        self.assertEqual(self.cut_codes(r), [])

    def test_eaten_step_warns_where_it_is(self):
        r = pipe(THERMPRO_JPG).run(Params(**TIGHT, mask_smooth_keep_bumps=False))
        self.assertGreater(r.metrics["contain"], 0.999)        # o contém não vê
        self.assertGreater(r.metrics["max_cut_mm"], 0.45)
        x, y = r.metrics["max_cut_at_mm"]
        self.assertLess(x, 80.0)                               # o degrau esquerdo
        self.assertTrue(-90.0 < y < -84.0)
        (w,) = self.cut_codes(r)
        self.assertAlmostEqual(w.data["depth_mm"], round(r.metrics["max_cut_mm"], 2))
        self.assertEqual(w.data["limit_mm"], C.MAX_CUT_WARN_MM)

    def test_symmetry_is_measured_against_the_photo_before_mirroring(self):
        p = Params(**TIGHT, mask_smooth_keep_bumps=True, symmetry="vertical")
        r = pipe(THERMPRO_JPG).run(p)
        plain = pipe(THERMPRO_JPG).run(p.replace(symmetry="none"))
        self.assertEqual(r.silhouette_seen, plain.silhouette_ref)
        flat = G.flatten_beziers(r.cubics)
        self.assertLess(C.max_cut(flat, r.silhouette_ref)[0], 0.15)
        self.assertGreater(r.metrics["max_cut_mm"], C.MAX_CUT_WARN_MM)
        (w,) = self.cut_codes(r)
        self.assertIn("symmetry is on", w.message.lower())
        self.assertEqual(w.data["symmetry"], "vertical")

    def test_without_symmetry_the_seen_part_is_the_reference(self):
        r = pipe(THERMPRO_JPG).run(Params(**TIGHT, mask_smooth_keep_bumps=True))
        self.assertIs(r.silhouette_seen, r.silhouette_ref)

    def test_rotation_turns_the_seen_part_too(self):
        p = Params(**TIGHT, mask_smooth_keep_bumps=True, symmetry="vertical")
        r0 = pipe(THERMPRO_JPG).run(p)
        cx = sum(x for x, _ in r0.silhouette) / len(r0.silhouette)
        cy = sum(y for _, y in r0.silhouette) / len(r0.silhouette)
        r = pipe(THERMPRO_JPG).run(p, Edits(rot_deg=90.0, center=(cx, cy)))
        w0, h0 = G.size(r0.silhouette_seen)
        w1, h1 = G.size(r.silhouette_seen)
        self.assertAlmostEqual(w1, h0, delta=0.6)
        self.assertAlmostEqual(h1, w0, delta=0.6)
        self.assertNotEqual(r.silhouette_seen, r.silhouette_ref)

    def test_rotation_mirrors_the_curve_about_the_turned_axis(self):
        """Bug achado na F8.1: a máscara é espelhada no quadro da foto e DEPOIS gira; as
        Béziers eram espelhadas num eixo vertical do quadro já girado — com 2° o pocket
        cortava 1,7 mm da silhueta espelhada (contém 0,9927), com 90° 0,73 mm. O eixo da
        curva gira junto com a peça: girar não muda o formato do pocket."""
        p = Params(**TIGHT, mask_smooth_keep_bumps=True, symmetry="vertical")
        r0 = pipe(THERMPRO_JPG).run(p)
        cx = sum(x for x, _ in r0.silhouette) / len(r0.silhouette)
        cy = sum(y for _, y in r0.silhouette) / len(r0.silhouette)
        for rot in (2.0, 90.0, -30.0):
            with self.subTest(rot=rot):
                r = pipe(THERMPRO_JPG).run(p, Edits(rot_deg=rot, center=(cx, cy)))
                flat = G.flatten_beziers(r.cubics)
                self.assertGreaterEqual(r.metrics["contain"], 0.999)
                self.assertLessEqual(C.max_cut(flat, r.silhouette_ref)[0], 0.15)
                # o pocket, desfeito o giro, é simétrico em torno de um eixo vertical
                a = math.radians(-rot)
                back = [(cx + (x - cx) * math.cos(a) - (y - cy) * math.sin(a),
                         cy + (x - cx) * math.sin(a) + (y - cy) * math.cos(a))
                        for x, y in flat]
                x0, _, x1, _ = G.bbox(back)
                mirror = [(x0 + x1 - x, y) for x, y in back]
                self.assertLess(C.max_cut(back, mirror)[0], 0.05)
                self.assertLess(C.max_cut(mirror, back)[0], 0.05)



class TestMeasurements(unittest.TestCase):
    """F8.2: medidas da peça (paquímetro ou desenho) nos Params; a métrica é pocket − medida,
    no retângulo mínimo do pocket (comprimento = lado maior), e o aviso diz quando o pocket é
    menor que a peça medida — o que a segmentação perdeu, as outras métricas não veem."""

    def setUp(self):
        self.rect = synthetic_rect_scene()                     # peça de 20 × 30 mm
        self.patch = fake_rectify(self.rect)
        self.patch.start()
        self.pl = Pipeline(self.rect)

    def tearDown(self):
        self.patch.stop()

    def run_(self, rot=0.0, **kw):
        e = Edits(rot_deg=rot, center=(25.0, -25.0)) if rot else None
        kw.setdefault("clearance_mm", 0.2)       # a regra da medida, com uma folga conhecida
        return self.pl.run(Params(method="photo", **kw), e)

    def codes(self, r):
        return [n for n in r.notices if n.code == "pocket_smaller_than_measured"]

    def test_defaults_mean_not_measured(self):
        p = Params()
        self.assertEqual((p.part_length_mm, p.part_width_mm, p.part_height_mm), (0.0, 0.0, 0.0))
        self.assertNotIn("vs_measured_mm", self.run_().metrics)
        with self.assertRaisesRegex(ValueError, "must be"):
            Params(part_length_mm=-1)

    def test_pocket_minus_measurement_on_the_long_and_short_side(self):
        r = self.run_(part_length_mm=30.0, part_width_mm=20.0)
        dl, dw = r.metrics["vs_measured_mm"]
        long_, short = sorted(r.metrics["pocket_mm"], reverse=True)
        self.assertAlmostEqual(dl, long_ - 30.0, delta=0.05)
        self.assertAlmostEqual(dw, short - 20.0, delta=0.05)
        # a folga (0,2 mm por lado) está no pocket: medida + 0,4
        self.assertLess(max(abs(dl - 0.4), abs(dw - 0.4)), 0.3)
        self.assertEqual(r.metrics["measured_need_mm"], 0.4)
        self.assertEqual(self.codes(r), [])

    def test_one_side_only(self):
        dl, dw = self.run_(part_width_mm=20.0).metrics["vs_measured_mm"]
        self.assertIsNone(dl)
        self.assertLess(abs(dw - 0.4), 0.3)

    def test_a_pocket_without_room_for_the_clearance_warns(self):
        # a peça cabe, mas sem a folga: medida 0,35 mm abaixo do pocket (precisa de 0,4)
        long_ = max(self.run_().metrics["pocket_mm"])
        r = self.run_(part_length_mm=round(long_ - 0.05, 3))
        (w,) = self.codes(r)
        self.assertEqual(w.data["axis"], "length")
        self.assertIn("clearance", w.message)

    def test_a_pocket_smaller_than_the_part_warns(self):
        r = self.run_(part_length_mm=33.0, part_width_mm=20.0)
        self.assertLess(r.metrics["vs_measured_mm"][0], -2.5)
        (w,) = self.codes(r)
        self.assertEqual(w.data["axis"], "length")
        self.assertEqual(w.data["measured_mm"], 33.0)
        self.assertIn("will not fit", w.message)

    def test_rotation_does_not_change_the_comparison(self):
        r = self.run_(rot=30.0, part_length_mm=30.0, part_width_mm=20.0)
        self.assertLess(max(abs(d - 0.4) for d in r.metrics["vs_measured_mm"]), 0.3)

    def test_measurements_rerun_no_stage(self):
        # sem câmera não há paralaxe: as medidas só mudam as métricas
        self.run_()
        before = dict(self.pl.runs)
        self.run_(part_length_mm=30.0, part_height_mm=5.0)
        self.assertEqual(self.pl.runs, before)


class TestCameraAndBase(unittest.TestCase):
    """F8.3: a pose da câmera vem da retificação (com a focal do EXIF que o Pipeline recebe)
    e chega ao Result; o vão medido da base impressa entra na chave da retificação."""

    CAM = {"height_mm": 410.0, "nadir_mm": [116.0, -73.0], "tilt_deg": 1.3,
           "focal_px": 2658.0, "focal_from": "exif"}

    def test_base_span_default_and_validation(self):
        self.assertEqual(Params().base_span_mm, 0.0)
        Params(base_span_mm=119.78)
        for bad in (-1, 100.0, 140.0):
            with self.assertRaisesRegex(ValueError, "base_span_mm"):
                Params(base_span_mm=bad)

    def test_camera_reaches_the_result_and_the_span_reaches_rectify(self):
        rect = synthetic_rect_scene()
        exif = {"focal_35mm": 23.0, "frame_px": [4000, 1800]}
        with fake_rectify(rect, camera=self.CAM) as fake:
            pl = Pipeline(rect, camera=exif)
            r = pl.run(Params(method="photo"))
            self.assertEqual(r.camera, self.CAM)
            self.assertEqual(fake.call_args.kwargs["camera"], exif)
            self.assertEqual(fake.call_args.kwargs["base_span_mm"], 0.0)
            pl.run(Params(method="photo", base_span_mm=119.78))
            self.assertEqual(fake.call_args.kwargs["base_span_mm"], 119.78)
            self.assertEqual(pl.runs["rectify"], 2)          # outra escala, outra retificação

    def test_base_refs_default_validation_and_cache_key(self):
        """F8.7: a folha A4 e o anel-guia corrigem a escala por padrão; 'off' = só os
        marcadores. O relatório da retificação chega ao Result."""
        self.assertEqual(Params().base_refs, "auto")
        with self.assertRaisesRegex(ValueError, "base_refs"):
            Params(base_refs="maybe")
        rect = synthetic_rect_scene()
        refs = {"sheet": {"x_pct": -0.32}, "ring": None}
        with fake_rectify(rect, base_refs=refs) as fake:
            pl = Pipeline(rect)
            r = pl.run(Params(method="photo"))
            self.assertEqual(fake.call_args.kwargs["base_refs"], "auto")
            self.assertEqual(r.base_refs, refs)
            pl.run(Params(method="photo", base_refs="off"))
            self.assertEqual(fake.call_args.kwargs["base_refs"], "off")
            self.assertEqual(pl.runs["rectify"], 2)


class TestClearance(unittest.TestCase):
    """A folga do pocket: a parede fica `clearance_mm` fora da peça em todo lado. Padrão 0 =
    a precisão que a própria foto dá (precision.py; decisão do usuário, 2026-12-17: sem folga
    fixa); um valor > 0 manda. Entra no SVG."""

    def setUp(self):
        self.rect = synthetic_rect_scene()                     # peça de 20 × 30 mm
        self.patch = fake_rectify(self.rect)
        self.patch.start()
        self.pl = Pipeline(self.rect)

    def tearDown(self):
        self.patch.stop()

    def test_default_and_validation(self):
        self.assertEqual(Params().clearance_mm, 0.0)               # 0 = da foto
        for bad in (-0.1, 3.5, True):
            with self.assertRaisesRegex(ValueError, "clearance_mm"):
                Params(clearance_mm=bad)

    def test_by_default_the_clearance_is_the_photo_precision(self):
        r = self.pl.run(Params(method="photo"))
        c = r.precision["clearance_mm"]
        self.assertEqual(r.precision["source"], "photo")
        self.assertGreater(c, 0.0)
        for got in r.metrics["clearance_mm"]:
            self.assertAlmostEqual(got, 2 * c, delta=0.15)

    def test_a_set_clearance_wins_over_the_photo(self):
        r = self.pl.run(Params(method="photo", clearance_mm=0.6))
        self.assertEqual(r.precision["source"], "set")
        self.assertEqual(r.precision["clearance_mm"], 0.6)
        self.assertIn("edge_mm", r.precision)                     # a precisão segue informada

    def test_the_pocket_keeps_the_clearance_on_every_side(self):
        for c in (0.2, 0.6):
            m = self.pl.run(Params(method="photo", clearance_mm=c)).metrics
            for got in m["clearance_mm"]:                       # pocket − peça, por eixo
                self.assertAlmostEqual(got, 2 * c, delta=0.15)
            self.assertEqual(m["max_cut_mm"], 0.0)

    def test_the_corner_radius_of_the_part_grows_by_the_clearance(self):
        # o raio medido é o da PEÇA (medidor de raios); o canto do pocket é concêntrico a
        # ele, `clearance_mm` mais largo — senão a folga encolhe no canto
        for c in (0.2, 0.6):
            m = self.pl.run(Params(method="photo", shape="rect", corner_radius_mm=4.0,
                                   clearance_mm=c)).metrics
            self.assertAlmostEqual(m["shape"]["r"], 4.0 + c, places=6)

    def test_changing_it_refits_without_segmenting_again(self):
        self.pl.run(Params(method="photo"))
        before = dict(self.pl.runs)
        self.pl.run(Params(method="photo", clearance_mm=0.5))
        self.assertEqual(self.pl.runs["mask"], before["mask"])
        self.assertEqual(self.pl.runs["outline"], before["outline"] + 1)


class TestParallax(unittest.TestCase):
    """F8.3: a foto empurra para fora do ponto sob a câmera (nadir) toda borda acima do papel,
    por H/(H − z). O estágio `parallax` (entre `segment` e `mask`) encolhe a silhueta para o
    nadir por s = (H − z)/H. O `z` vem da medida da peça (o s que leva a silhueta à medida —
    o lado que encolhe menos, para nunca cortar) ou de `widest_z_mm` (a altura da seção mais
    larga). Decisão do usuário, 2026-12-16."""

    H = 400.0

    def cam(self, nadir=(25.0, -25.0), focal="exif"):
        return {"height_mm": self.H, "nadir_mm": list(nadir), "tilt_deg": 0.5,
                "focal_px": 2658.0, "focal_from": focal}

    def run_(self, camera, method="photo", **kw):
        rect = synthetic_rect_scene()                 # peça de 20 × 30 mm, centro (25, −25)
        with fake_rectify(rect, camera=camera):
            pl = Pipeline(rect)
            return pl, pl.run(Params(method=method, **kw))

    def codes(self, r, code):
        return [n for n in r.notices if n.code == code]

    def test_without_information_nothing_changes(self):
        _, plain = self.run_(None)
        for cam, kw in ((self.cam(), {}), (None, {"widest_z_mm": 12.0}),
                        (self.cam(), {"widest_z_mm": 12.0, "parallax": "off"})):
            _, r = self.run_(cam, **kw)
            self.assertEqual(r.cubics, plain.cubics)
            self.assertIsNone(r.parallax)

    def test_widest_section_height_shrinks_toward_the_nadir(self):
        _, r = self.run_(self.cam(), widest_z_mm=12.0)
        s = (self.H - 12.0) / self.H
        w, h = r.metrics["obj_mm"]
        self.assertAlmostEqual(w, 20.0 * s, delta=0.15)
        self.assertAlmostEqual(h, 30.0 * s, delta=0.15)
        self.assertEqual(r.parallax["source"], "height")
        self.assertAlmostEqual(r.parallax["scale"], s, places=6)
        (n,) = self.codes(r, "parallax_applied")
        self.assertIn("12", n.message)

    def test_the_part_moves_toward_the_nadir(self):
        _, r = self.run_(self.cam(nadir=(0.0, -25.0)), widest_z_mm=12.0)
        x0, _y0, x1, _y1 = G.bbox(r.silhouette)
        self.assertAlmostEqual((x0 + x1) / 2, 25.0 * (self.H - 12.0) / self.H, delta=0.1)

    def test_measured_part_gives_the_height(self):
        _, r = self.run_(self.cam(), part_length_mm=29.1, part_width_mm=19.4)
        self.assertEqual(r.parallax["source"], "measured")
        self.assertAlmostEqual(r.parallax["scale"], 0.97, delta=0.005)
        self.assertAlmostEqual(r.parallax["z_mm"], 12.0, delta=2.0)
        dl, dw = r.metrics["vs_measured_mm"]                 # medida + 2 × folga
        need = r.metrics["measured_need_mm"]
        self.assertAlmostEqual(need, 2 * r.precision["clearance_mm"])
        self.assertAlmostEqual(dl, need, delta=0.2)
        self.assertAlmostEqual(dw, need, delta=0.2)
        self.assertEqual(self.codes(r, "pocket_smaller_than_measured"), [])

    def test_the_side_that_shrinks_less_wins(self):
        # comprimento pede 3 %, largura 1 %: encolhe 1 % (o pocket nunca corta a peça)
        _, r = self.run_(self.cam(), part_length_mm=29.1, part_width_mm=19.8)
        self.assertAlmostEqual(r.parallax["scale"], 0.99, delta=0.005)

    def test_a_measurement_bigger_than_the_photo_does_not_grow_it(self):
        _, plain = self.run_(None)
        _, r = self.run_(self.cam(), part_length_mm=31.0, part_width_mm=21.0)
        self.assertIsNone(r.parallax)
        self.assertEqual(r.cubics, plain.cubics)

    def test_a_measurement_taller_than_the_part_is_refused(self):
        # encolher 3 % a 400 mm = z de 12 mm, mas a peça só tem 5 de altura
        _, plain = self.run_(None)
        _, r = self.run_(self.cam(), part_length_mm=29.1, part_width_mm=19.4,
                         part_height_mm=5.0)
        self.assertIsNone(r.parallax)
        self.assertEqual(r.cubics, plain.cubics)
        (n,) = self.codes(r, "parallax_disagrees")
        self.assertEqual(n.data["height_mm"], 5.0)

    def test_pen_trace_has_no_parallax(self):
        # o traço a caneta está no papel (z = 0)
        self.assertIsNone(PL.parallax_key(Params(method="trace", widest_z_mm=12.0), self.cam()))
        self.assertIsNotNone(PL.parallax_key(Params(widest_z_mm=12.0), self.cam()))

    def test_changing_the_height_does_not_segment_again(self):
        pl, _ = self.run_(self.cam(), widest_z_mm=12.0)
        with fake_rectify(synthetic_rect_scene(), camera=self.cam()):
            before = dict(pl.runs)
            pl.run(Params(method="photo", widest_z_mm=8.0))
        self.assertEqual(pl.runs["segment"], before["segment"])
        self.assertEqual(pl.runs["parallax"], before["parallax"] + 1)

    def test_params(self):
        self.assertEqual((Params().parallax, Params().widest_z_mm), ("auto", 0.0))
        with self.assertRaises(ValueError):
            Params(parallax="on")
        with self.assertRaises(ValueError):
            Params(widest_z_mm=-1)



class TestHeightPoints(unittest.TestCase):
    """F8.4: peça de alturas misturadas (o Pi: placa a ~4 mm, USB a ~20; o multímetro e a
    alavanca do ZIF). Uma escala só não acerta: cada PONTO DE ALTURA (x, y, z) marca um trecho
    da borda — o ponto da borda mais perto do clique e os vizinhos enquanto a borda não vira
    mais que HEIGHT_TURN_DEG (uma face) — e diz a altura dele; o trecho recua para o nadir por
    essa altura (pela componente normal), o resto pela altura base (da medida, `widest_z_mm`
    ou 0). A face, e não a parte clicada: no Pi a placa aparece além do lado de cima do USB, e
    a região do USB levava junto a borda da placa (corte de 2,7 mm). Decisão do usuário,
    2026-12-16."""

    H = 400.0

    def cam(self, nadir=(25.0, -25.0)):
        return {"height_mm": self.H, "nadir_mm": list(nadir), "tilt_deg": 0.5,
                "focal_px": 2658.0, "focal_from": "exif"}

    def run_(self, camera, pl=None, **kw):
        rect = synthetic_rect_scene()                 # peça 20 × 30 mm: x 15..35, y −10..−40
        with fake_rectify(rect, camera=camera):
            pl = pl or Pipeline(rect)
            return pl, pl.run(Params(method="photo", mask_smooth_mm=0.0, **kw))

    @staticmethod
    def side_x(r, y0, pick=max):
        pts = G.resample_uniform(r.silhouette, 0.05, closed=True)
        return pick(x for x, y in pts if abs(y - y0) < 0.1)

    @staticmethod
    def top_y(r, x0):
        pts = G.resample_uniform(r.silhouette, 0.05, closed=True)
        return max(y for x, y in pts if abs(x - x0) < 0.1)

    def test_only_the_clicked_face_moves(self):
        _, plain = self.run_(None)
        _, r = self.run_(self.cam(), height_points=[(35.5, -25.0, 20.0)])   # na face direita
        # a 10 mm do nadir, 20 mm de altura: 10 · 20 / 400 = 0,5 mm para dentro, a face toda
        for y in (-14.0, -25.0, -36.0):
            self.assertAlmostEqual(self.side_x(r, y), self.side_x(plain, y) - 0.5, delta=0.15)
        # o lado de cima (a borda vira 90° no canto) e o esquerdo ficam
        self.assertAlmostEqual(self.top_y(r, 25.0), self.top_y(plain, 25.0), delta=0.05)
        self.assertAlmostEqual(self.side_x(r, -25.0, min), self.side_x(plain, -25.0, min),
                               delta=0.05)
        self.assertEqual(r.parallax["z_mm"], 0.0)
        (pt,) = r.parallax["points"]
        self.assertEqual(pt["z_mm"], 20.0)
        self.assertAlmostEqual(pt["edge_mm"], 28.0, delta=3.0)

    def test_a_point_far_from_the_edge_is_reported(self):
        _, plain = self.run_(None)
        _, r = self.run_(self.cam(), height_points=[(25.0, -25.0, 20.0)])    # no meio
        self.assertEqual(r.cubics, plain.cubics)
        (n,) = [n for n in r.notices if n.code == "height_point_off_edge"]
        self.assertEqual(r.parallax["points"][0]["edge_mm"], 0.0)

    def test_the_measurement_sets_the_base_height_after_the_points(self):
        _, r = self.run_(self.cam(), part_length_mm=29.1, part_width_mm=19.4,
                         height_points=[(35.5, -25.0, 10.0)])
        self.assertEqual(r.parallax["source"], "measured")
        long_, short = C.extent(r.silhouette)
        self.assertAlmostEqual(long_, 29.1, delta=0.2)
        self.assertGreaterEqual(short, 19.4 - 0.1)          # o lado que encolhe menos
        self.assertAlmostEqual(r.parallax["z_mm"], 12.0, delta=2.0)

    def test_the_measurement_wins_over_heights_that_would_shrink_past_it(self):
        # o Pi (2026-12-16): com as alturas do desenho, o comprimento ficava 0,18 mm abaixo do
        # paquímetro — a escala da foto erra ~1 % e anula a paralaxe. As alturas encolhem
        # juntas até a peça voltar à medida, e o aviso diz quanto
        _, r = self.run_(self.cam(), part_length_mm=30.0, part_width_mm=19.8,
                         height_points=[(35.5, -25.0, 40.0)])          # 40 mm pediria 1 mm
        long_, short = C.extent(r.silhouette)
        self.assertGreaterEqual(short, 19.8 - 0.1)
        self.assertLess(short, 19.8 + 0.15)
        (pt,) = r.parallax["points"]
        self.assertEqual(pt["z_mm"], 40.0)
        self.assertAlmostEqual(pt["z_applied_mm"], 8.0, delta=2.0)     # 0,2 mm = 8 mm
        (n,) = [n for n in r.notices if n.code == "height_points_reduced"]
        self.assertAlmostEqual(n.data["factor"], 0.2, delta=0.05)

    def test_changing_the_points_does_not_segment_again(self):
        pl, _ = self.run_(self.cam(), height_points=[(35.5, -25.0, 20.0)])
        before = dict(pl.runs)
        self.run_(self.cam(), pl=pl, height_points=[(35.5, -25.0, 10.0)])
        self.assertEqual(pl.runs["segment"], before["segment"])
        self.assertEqual(pl.runs["parallax"], before["parallax"] + 1)

    def test_params(self):
        p = Params(height_points=[[1, -2, 3.5]])
        self.assertEqual(p.height_points, ((1.0, -2.0, 3.5),))
        self.assertEqual(p.to_json()["height_points"], [[1.0, -2.0, 3.5]])
        self.assertEqual(Params.from_json(p.to_json()), p)
        for bad in ([[1, 2]], [[1, 2, 0]], [[1, 2, -1]], "x"):
            with self.subTest(points=bad), self.assertRaises(ValueError):
                Params(height_points=bad)
        self.assertIsNotNone(PL.parallax_key(Params(height_points=[(1, 2, 3)]), self.cam()))
        self.assertIsNone(PL.parallax_key(Params(method="trace", height_points=[(1, 2, 3)]),
                                          self.cam()))


class TestHeightStretch(unittest.TestCase):
    """`parallax.shrink_edges` direto: o trecho de cada clique e o recuo pela normal."""

    PPMM = 8.0

    def setUp(self):
        # um quadrado de 25 mm com um ressalto de 4 mm na direita (o USB além da placa)
        self.mask = np.zeros((400, 420), np.uint8)
        cv2.rectangle(self.mask, (100, 100), (300, 300), 255, -1)
        cv2.rectangle(self.mask, (300, 150), (332, 200), 255, -1)

    def test_the_face_of_the_bump_and_not_the_wall_behind_it(self):
        out, lens = PX.shrink_edges(self.mask, [(333.0, 175.0, 40.0)], (200.0, 200.0), 400.0,
                                    0.0, self.PPMM)
        # a face do ressalto (132 px do nadir, z/H = 0,1) recua 13 px; a parede atrás, não
        self.assertAlmostEqual(np.nonzero(out[175])[0].max(), 332 - 13, delta=1.5)
        self.assertEqual(np.nonzero(out[250])[0].max(), 300)
        self.assertEqual(np.nonzero(out[:, 200])[0].min(), 100)
        self.assertAlmostEqual(lens[0], 50 / self.PPMM, delta=1.0)
        self.assertFalse(np.any((out > 0) & (self.mask == 0)))   # nunca cresce

    def test_the_region_of_the_click_limits_the_face(self):
        # a alavanca do multímetro: ressalto suave numa parede reta — a face sozinha seria a
        # parede inteira; a região que o modelo recorta do clique (o ressalto) a limita
        bump = np.zeros_like(self.mask)
        cv2.rectangle(bump, (250, 150), (332, 200), 255, -1)
        plain = np.zeros_like(self.mask)
        cv2.rectangle(plain, (100, 100), (300, 300), 255, -1)
        out, lens = PX.shrink_edges(plain, [(301.0, 175.0, 40.0)], (200.0, 200.0), 400.0, 0.0,
                                    self.PPMM, regions=[bump])
        # o ressalto (50 px) e o contato de HEIGHT_TOUCH_MM de cada lado
        self.assertAlmostEqual(lens[0], 50 / self.PPMM + 2 * PX.HEIGHT_TOUCH_MM, delta=0.5)
        self.assertEqual(np.nonzero(out[250])[0].max(), 300)
        self.assertAlmostEqual(np.nonzero(out[175])[0].max(), 300 - 10, delta=1.5)

    def test_the_region_of_the_model(self):
        sub = np.zeros_like(self.mask)
        cv2.rectangle(sub, (300, 150), (332, 200), 255, -1)
        (reg,) = PX.height_regions(self.mask, [(331.0, 175.0)], self.PPMM,
                                   predict=lambda pt: (sub, 0.99))
        self.assertTrue(np.array_equal(reg > 0, sub > 0))
        for predict in (None, lambda pt: (self.mask, 0.99), lambda pt: (sub, 0.3)):
            self.assertEqual(PX.height_regions(self.mask, [(331.0, 175.0)], self.PPMM,
                                               predict=predict), [None])

    def test_the_base_height_moves_the_rest_and_a_far_click_touches_nothing(self):
        out, lens = PX.shrink_edges(self.mask, [(200.0, 200.0, 40.0)], (200.0, 200.0), 400.0,
                                    20.0, self.PPMM)
        self.assertEqual(lens, [0.0])
        cols = np.nonzero(out[250])[0]                       # z/H = 0,05 a 100 px: 5 px
        self.assertAlmostEqual(cols.min(), 100 + 5, delta=1)
        self.assertAlmostEqual(cols.max(), 300 - 5, delta=1)

if __name__ == "__main__":
    unittest.main()
