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


def fake_rectify(rect):
    return mock.patch.object(PL, "rectify", return_value=(rect, 0.125, 0.125, 1.0))


# =============================================================================
# A. CONTRATO
# =============================================================================
class TestParams(unittest.TestCase):
    def test_defaults_are_the_v1_cli_defaults(self):
        p = Params()
        self.assertEqual((p.method, p.shadow, p.symmetry, p.humble, p.shape),
                         ("photo", "off", "none", "auto", "off"))
        self.assertEqual((p.smooth_mm, p.min_dist_mm, p.pocket_eps_mm, p.mask_smooth_mm),
                         (8.0, 10.0, 0.5, 0.0))
        self.assertEqual((p.val_frac, p.trace_smooth_mm, p.line_tol_mm, p.arc_tol_mm),
                         (0.30, 0.5, 0.3, 0.3))

    def test_defaults_come_from_the_module_constants(self):
        # Sucessor dos testes de "plumbing" da v1 (kwargs com default em toda a cadeia):
        # na v2 o default mora num lugar só, o Params, e vem das constantes dos módulos.
        from ptoo.fit import primitives as FP
        p = Params()
        self.assertEqual((p.line_tol_mm, p.arc_tol_mm, p.corner_radius_mm),
                         (FP.LINE_TOL_MM, FP.ARC_TOL_MM, FP.CORNER_RADIUS_MM))
        self.assertEqual((p.min_dist_mm, p.pocket_eps_mm, p.smooth_mm),
                         (PL.ANCHOR_MIN_DIST_MM, F.POCKET_EPS_MM, C.SMOOTH_MM))
        self.assertEqual((p.mask_smooth_mm, p.val_frac), (M.MASK_SMOOTH_MM, PL.SEG_VAL_FRAC))

    def test_level_defaults_by_method(self):
        self.assertEqual(Params().effective_level, "off")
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

    def test_removed_v1_knobs_are_gone(self):
        names = set(Params().to_json())
        for gone in ("clearance", "min_radius", "pan_mm", "polyline"):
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
        self.assertEqual(self.reran(before), {"segment", "mask", "orient", "outline", "fit"})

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
        self.assertAlmostEqual(r1.metrics["shape"]["r"], 3.0, delta=0.15)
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

    def test_faithful_snaps_bbox_pocket_does_not(self):
        # Portado de test_fit_for_output_snaps_bbox_only_when_faithful (v1).
        shape = rounded_rect(50, 34, 8)
        tw, th = G.size(shape)
        p = Params(smooth_mm=1.0, min_dist_mm=6.0)
        fiel = PL._stage_fit(shape, p.replace(faithful=True), Edits())["cubics"]
        fw, fh = G.size(G.flatten_beziers(fiel))
        self.assertAlmostEqual(fw, tw, places=6)
        self.assertAlmostEqual(fh, th, places=6)
        pocket = PL._stage_fit(shape, p, Edits())["cubics"]
        pw, ph = G.size(G.flatten_beziers(pocket))
        self.assertGreaterEqual(pw, tw - F.POCKET_EPS_MM - 0.15)
        self.assertGreaterEqual(ph, th - F.POCKET_EPS_MM - 0.15)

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
        cls.res = pipe(THERMPRO_JPG).run(Params())
        cls.sil = cls.res.silhouette
        cls.out = C.process_for_print(cls.sil, min_radius=1.5, smooth_mm=8.0, clearance=0.0)
        # Invariante de contenção verificada no modo FIEL (âncoras em todas as
        # extremidades do fecho convexo), como na v1.
        cub = F.fit_closed_beziers_anchored(cls.sil, smooth_mm=8.0, faithful=True)
        tw, th = G.size(cls.sil)
        cls.cubics = F._scale_cubics_to_bbox(cub, tw, th)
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

    def test_single_closed_contour(self):
        self.assertGreater(len(self.out), 8)
        self.assertGreater(G.signed_area(self.out), 0)

    def test_few_nodes(self):
        self.assertLess(len(self.cubics), len(self.out) // 2)
        self.assertLessEqual(len(self.cubics), 45)

    def test_svg_bbox_equals_measured_object(self):
        ow, oh = G.size(self.flat)
        tw, th = G.size(self.sil)
        self.assertAlmostEqual(ow, tw, delta=0.05)
        self.assertAlmostEqual(oh, th, delta=0.05)

    def test_default_pocket_contains(self):
        flat = G.flatten_beziers(self.res.cubics, seg=40)
        self.assertGreaterEqual(C.coverage(flat, self.sil), 0.99)
        pw, ph = G.size(flat)
        tw, th = G.size(self.sil)
        self.assertLess(abs(pw - tw), 2.0)
        self.assertLess(abs(ph - th), 2.0)
        self.assertEqual(self.res.metrics["beziers"], len(self.res.cubics))

    def test_level_auto_is_noop_on_leveled_photo(self):
        sil2 = pipe(THERMPRO_JPG).run(Params(level="auto")).silhouette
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
        r = pipe(THERMPRO_JPG).run(Params(mask_smooth_mm=2.0))
        sil, ref = r.silhouette, r.silhouette_ref
        self.assertGreaterEqual(G._perimeter(ref), G._perimeter(sil) - 1e-6)
        self.assertLess(abs(abs(G.signed_area(ref)) - abs(G.signed_area(sil)))
                        / abs(G.signed_area(sil)), 0.05)

    def test_humble_auto_dormant_on_good_photo(self):
        r_auto = pipe(THERMPRO_JPG).run(Params(humble="auto"))
        r_off = pipe(THERMPRO_JPG).run(Params(humble="off"))
        self.assertFalse(r_auto.humble_report["active"])
        self.assertGreaterEqual(r_auto.humble_report["firm_frac"], M.HUMBLE_MIN_FIRM_FRAC)
        self.assertEqual(r_auto.silhouette, r_off.silhouette)
        self.assertEqual(r_auto.cubics, r_off.cubics)
        self.assertIn("firm_frac", r_auto.metrics)
        self.assertNotIn("firm_frac", r_off.metrics)

    def test_humble_on_with_faithful_warns_and_is_ignored(self):
        r = pipe(THERMPRO_JPG).run(Params(humble="on", faithful=True))
        self.assertIsNone(r.humble_report)
        self.assertIn("humble_ignored", [n.code for n in r.notices])
        r2 = pipe(THERMPRO_JPG).run(Params(humble="auto", faithful=True))
        self.assertIsNone(r2.humble_report)
        self.assertNotIn("humble_ignored", [n.code for n in r2.notices])
        self.assertEqual(r2.metrics["mode"], "faithful")
        self.assertNotIn("pocket_mm", r2.metrics)

    def test_pins_replay(self):
        base = self.sil
        j = min(range(len(base)), key=lambda i: base[i][1])   # ponto mais baixo
        pin = (base[j][0], base[j][1] + 0.7)
        out = pipe(THERMPRO_JPG).run(Params(), Edits(pins=[pin])).silhouette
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
        cls.tr = pipe(THERMPRO_TRACED_JPG).run(Params(method="trace", level="off"))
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
        r = pipe(THERMPRO_TRACED_JPG).run(Params(method="trace", level="off",
                                                 shadow="remove", val_frac=0.8))
        self.assertEqual(r.silhouette, self.sil)


# =============================================================================
# F8.1 — CORTE MÁXIMO (o quanto o pocket corta a peça, em mm)
# =============================================================================
TIGHT = dict(shadow="remove", smooth_mm=2.5, pocket_eps_mm=0.0, mask_smooth_mm=2.0,
             min_dist_mm=4.0)                    # o photo_tight antes da F8.1 (sem keep_bumps)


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
        r = pipe(THERMPRO_JPG).run(Params(**TIGHT))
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

    def test_faithful_mode_has_no_cut(self):
        r = pipe(THERMPRO_JPG).run(Params(faithful=True))
        self.assertNotIn("max_cut_mm", r.metrics)


if __name__ == "__main__":
    unittest.main()
