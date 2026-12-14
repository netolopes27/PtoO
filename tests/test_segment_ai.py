#!/usr/bin/env python3
# =============================================================================
# test_segment_ai.py — segmentação por IA (F6.3)
# -----------------------------------------------------------------------------
# Três blocos:
#   A. Sem modelo: arquivos do modelo (lugar, download conferido pelo SHA-256 com um
#      `opener` falso — nenhum teste baixa nada), máscara, crescimento pela clássica,
#      caixa automática iterativa e cliques, com um modelo FALSO.
#   B. O método 'ai' no pipeline e na sessão com o modelo falso: parâmetros, cache do
#      embedding (1× por foto), cliques na tela ↔ referencial da segmentação sob giro.
#   C. Com o modelo de verdade (só se os arquivos estiverem em PTOO_MODEL_DIR ou em
#      scratch/models — fora do git; pula sem eles): as medições da F6.3.
# =============================================================================

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from ptoo import diag
from ptoo import pipeline as PL
from ptoo import segment_ai as A
from ptoo.imageio import load_image
from ptoo.pipeline import Edits, Params, Pipeline
from ptoo.rectify import GridDetectionError
from ptoo.session import Session, SessionError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THERMPRO_JPG = os.path.join(ROOT, "tests", "fixtures", "thermpro.jpg")
TRENA_JPG = os.path.join(ROOT, "samples", "trena.jpg")
MMPP = 0.125


def _disc(shape, center, r):
    m = np.zeros(shape, np.uint8)
    cv2.circle(m, center, r, 255, -1)
    return m


class FakeModel:
    """Faz o papel do SAM: a peça é `truth`; com caixa, devolve a peça dentro da caixa
    mais `SPILL` px (o SAM se prende à caixa, mas transborda um pouco); com cliques, a peça inteira se algum clique positivo cai
    nela. Guarda as chamadas."""

    SPILL = 60

    def __init__(self, truth, score=0.99):
        self.truth = truth
        self.score = score
        self.calls = []
        self.embeds = 0

    def embed(self, rect):
        self.embeds += 1
        return {"embedding": None, "scale": 1.0, "size_hw": rect.shape[:2]}

    def predict(self, emb, points_px=(), labels=(), box_px=None):
        self.calls.append({"points": list(points_px), "labels": list(labels), "box": box_px})
        if box_px is not None:
            x0, y0, x1, y1 = (int(round(v)) for v in box_px)
            x0, y0, x1, y1 = x0 - self.SPILL, y0 - self.SPILL, x1 + self.SPILL, y1 + self.SPILL
            m = np.zeros_like(self.truth)
            m[max(y0, 0):y1 + 1, max(x0, 0):x1 + 1] = self.truth[max(y0, 0):y1 + 1,
                                                                 max(x0, 0):x1 + 1]
        else:
            hit = any(lab == 1 and self.truth[int(round(y)), int(round(x))]
                      for (x, y), lab in zip(points_px, labels))
            m = self.truth if hit else np.zeros_like(self.truth)
        return np.where(m > 0, 5.0, -5.0).astype(np.float32), self.score


class StallingModel(FakeModel):
    """O SAM de verdade numa peça com uma linha interna (multímetro claro, zoerax): com uma
    caixa que não cobre a peça, devolve só o painel `inner` dentro dela e não cresce."""

    SPILL = 0

    def __init__(self, truth, inner, score=0.99):
        super().__init__(truth, score)
        self.inner = inner

    def predict(self, emb, points_px=(), labels=(), box_px=None):
        if box_px is None:
            return super().predict(emb, points_px, labels, box_px)
        ys, xs = np.nonzero(self.truth)
        x0, y0, x1, y1 = box_px
        covers = x0 <= xs.min() and y0 <= ys.min() and x1 >= xs.max() and y1 >= ys.max()
        if covers:
            return super().predict(emb, points_px, labels, box_px)
        self.calls.append({"points": [], "labels": [], "box": box_px})
        return np.where(self.inner > 0, 5.0, -5.0).astype(np.float32), self.score


# -----------------------------------------------------------------------------
# A. Sem modelo
# -----------------------------------------------------------------------------
class TestModelFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.blobs = {"encoder": b"encoder-bytes" * 100, "decoder": b"decoder-bytes" * 50}
        self.specs = {role: {"file": f"{role}.onnx", "size": len(b), "url": f"https://x/{role}",
                             "sha256": hashlib.sha256(b).hexdigest()}
                      for role, b in self.blobs.items()}
        patcher = mock.patch.dict(A.MODELS, self.specs, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.opened = []

    def opener(self, url, timeout=None):
        self.opened.append(url)
        return io.BytesIO(self.blobs[url.rsplit("/", 1)[1]])

    def test_model_dir_follows_the_environment_variable(self):
        with mock.patch.dict(os.environ, {"PTOO_MODEL_DIR": self.dir}):
            self.assertEqual(A.model_dir(), self.dir)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(A.model_dir().endswith(os.path.join("ptoo", "models")))

    def test_missing_files_are_downloaded_once_and_checked(self):
        with diag.collect() as notes:
            paths = A.ensure_models(self.dir, opener=self.opener)
        self.assertEqual(sorted(self.opened), ["https://x/decoder", "https://x/encoder"])
        for role, path in paths.items():
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), self.blobs[role])
        self.assertEqual([n.code for n in notes], ["ai_model_downloaded"] * 2)
        self.assertTrue(A.models_present(self.dir))
        A.ensure_models(self.dir, opener=self.opener)           # já estão: nada de novo
        self.assertEqual(len(self.opened), 2)

    def test_a_corrupt_download_is_refused_and_not_kept(self):
        self.blobs["decoder"] = b"tampered"
        with self.assertRaises(A.ModelUnavailableError):
            A.ensure_models(self.dir, opener=self.opener)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "decoder.onnx")))
        self.assertFalse(any(f.endswith(".part") for f in os.listdir(self.dir)))

    def test_network_failure_and_no_download_raise_model_unavailable(self):
        def offline(url, timeout=None):
            raise OSError("offline")
        with self.assertRaises(A.ModelUnavailableError):
            A.ensure_models(self.dir, opener=offline)
        with self.assertRaises(A.ModelUnavailableError):
            A.ensure_models(self.dir, download=False)
        self.assertEqual(os.listdir(self.dir), [])


class _FakeNet:
    """Uma cv2.dnn.Net falsa: guarda as entradas e devolve saídas do formato do SAM."""

    def __init__(self, path):
        self.path, self.fed = path, []

    def setInput(self, v, k):
        if k == "point_coords":
            self.fed.append(v.shape[1])

    def getUnconnectedOutLayersNames(self):
        return ["masks", "iou_predictions"]

    def forward(self, names):
        return [np.zeros((1, 1, 4, 4), np.float32), np.ones((1, 1), np.float32)]


class TestSamModelNets(unittest.TestCase):
    def test_each_point_count_has_its_own_decoder_net(self):
        # F7.3: a mesma Net morre no OpenCV 5.1 quando o nº de pontos cresce de < 8
        # para ≥ 8; uma Net por nº de pontos (lidas sob demanda, poucas guardadas) evita
        made = []

        def read(path, engine=None):
            made.append(_FakeNet(path))
            return made[-1]
        with mock.patch.object(cv2.dnn, "readNetFromONNX", side_effect=read):
            m = A.SamModel({"encoder": "enc.onnx", "decoder": "dec.onnx"})
            emb = {"embedding": None, "scale": 1.0, "size_hw": (4, 4)}
            for n in (1, 7, 1, 9, 7):
                m.predict(emb, [(1, 1)] * n, [1] * n)
        decs = [net for net in made if net.path == "dec.onnx"]
        fed = {tuple(net.fed) for net in decs}
        self.assertEqual(fed, {(2, 2), (8, 8), (10,)})      # +1 = o ponto de enchimento
        self.assertEqual(len(decs), 3)


class TestModelSpecs(unittest.TestCase):
    def test_the_real_model_files_are_pinned_by_hash(self):
        self.assertEqual(set(A.MODELS), {"encoder", "decoder"})
        for spec in A.MODELS.values():
            self.assertRegex(spec["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(spec["url"].startswith("https://huggingface.co/"))
            self.assertTrue(spec["url"].endswith("/" + spec["file"]))


class TestMasks(unittest.TestCase):
    def test_clean_mask_keeps_the_largest_blob_without_holes(self):
        m = _disc((100, 100), (50, 50), 30)
        cv2.circle(m, (50, 50), 8, 0, -1)                       # buraco
        cv2.circle(m, (5, 5), 3, 255, -1)                       # farelo
        out = A.clean_mask(m)
        self.assertEqual(out[50, 50], 255)
        self.assertEqual(out[5, 5], 0)

    def test_classic_only_grows_the_model_edge_up_to_the_band(self):
        ai = _disc((200, 200), (100, 100), 50)
        classic = _disc((200, 200), (100, 100), 54)             # 4 px = 0,5 mm a mais
        cut = _disc((200, 200), (100, 100), 40)                 # clássica que "não vê" a borda
        leak = _disc((200, 200), (100, 100), 90)                # clássica que vaza (sombra)
        grown = A.grow_with_classic(ai, classic, 8.0, band_mm=1.5)
        self.assertEqual(np.count_nonzero(grown), np.count_nonzero(classic))
        self.assertTrue(np.array_equal(A.grow_with_classic(ai, cut, 8.0, 1.5), ai))
        limited = A.grow_with_classic(ai, leak, 8.0, 1.5)
        self.assertTrue(np.array_equal(limited, A.clean_mask(cv2.dilate(ai, A._ellipse(1.5, 8.0)))))
        self.assertTrue(np.array_equal(A.grow_with_classic(ai, None, 8.0), ai))
        self.assertTrue(np.array_equal(A.grow_with_classic(ai, classic, 8.0, 0), ai))


class TestSegmentAi(unittest.TestCase):
    def setUp(self):
        self.truth = np.zeros((400, 600), np.uint8)
        cv2.rectangle(self.truth, (100, 80), (500, 320), 255, -1)
        self.classic = np.zeros_like(self.truth)              # a clássica viu só um pedaço
        cv2.rectangle(self.classic, (250, 150), (330, 220), 255, -1)
        self.model = FakeModel(self.truth)
        self.emb = self.model.embed(self.truth)

    def test_the_automatic_box_grows_until_it_holds_the_part(self):
        mask, rep = A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic)
        self.assertTrue(np.array_equal(mask, self.truth))
        self.assertEqual(rep["prompt"], "box")
        self.assertGreater(rep["steps"], 1)
        self.assertLessEqual(rep["steps"], A.AI_BOX_ITERATIONS)
        x0, y0, x1, y1 = self.model.calls[0]["box"]
        pad = A.AI_BOX_PAD_MM / MMPP
        self.assertEqual((x0, y0, x1, y1), (250 - pad, 150 - pad, 330 + pad, 220 + pad))

    def test_clicks_are_sent_in_canvas_pixels_with_their_labels(self):
        pts = ((300 * MMPP, -200 * MMPP, 1), (10 * MMPP, -10 * MMPP, 0))
        mask, rep = A.segment_ai(self.emb, self.model, MMPP, points=pts,
                                 classic_mask=self.classic)
        call = self.model.calls[-1]
        self.assertIsNone(call["box"])
        np.testing.assert_allclose(call["points"], [(300, 200), (10, 10)])
        self.assertEqual(call["labels"], [1, 0])
        self.assertEqual((rep["prompt"], rep["steps"]), ("clicks", 1))
        self.assertTrue(np.array_equal(mask, self.truth))

    def test_nothing_to_start_from_or_nothing_found_raises(self):
        with self.assertRaises(GridDetectionError):
            A.segment_ai(self.emb, self.model, MMPP)
        with self.assertRaises(GridDetectionError):           # clique fora da peça
            A.segment_ai(self.emb, self.model, MMPP, points=((1.0, -1.0, 1),))

    def test_the_paper_difference_rescues_a_box_the_model_stalls_in(self):
        # F9.2: o SAM de verdade se prende à caixa e para numa linha interna (multímetro
        # claro: só a metade de baixo; zoerax: sem a cabeça) — o modelo falso sem
        # transbordo faz o mesmo. A região que difere do papel mostra a peça inteira.
        self.model = StallingModel(self.truth, self.classic)
        partial, rep = A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic)
        self.assertLess(np.count_nonzero(partial), np.count_nonzero(self.truth) / 4)
        self.assertEqual(rep["rescued"], [])
        mask, rep = A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic,
                                 paper_mask=self.truth)
        self.assertTrue(np.array_equal(mask, self.truth))
        self.assertEqual(rep["prompt"], "box")
        self.assertEqual(sorted(rep["rescued"]), ["bottom", "left", "right", "top"])

    def test_a_paper_difference_just_past_the_box_is_not_a_rescue(self):
        # sombra rente à peça: passa da caixa menos que AI_RESCUE_MM → a caixa não muda
        shadow = cv2.dilate(self.truth, A._ellipse(A.AI_RESCUE_MM - 3.0, 1 / MMPP))
        _, rep = A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic)
        calls = len(self.model.calls)
        mask, rep2 = A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic,
                                  paper_mask=shadow)
        self.assertTrue(np.array_equal(mask, self.truth))
        self.assertEqual(rep2["rescued"], [])
        self.assertEqual(len(self.model.calls) - calls, rep["steps"])

    def test_the_rescue_follows_the_paper_region_that_touches_the_part(self):
        self.model = StallingModel(self.truth, self.classic)
        noise = np.zeros_like(self.truth)
        cv2.rectangle(noise, (0, 340), (599, 399), 255, -1)    # faixa longe da máscara
        mask, rep = A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic,
                                 paper_mask=noise)
        self.assertEqual(rep["rescued"], [])
        self.assertLess(np.count_nonzero(mask), np.count_nonzero(self.truth) / 4)

    def test_paper_difference_sees_a_light_part_the_brightness_threshold_misses(self):
        flat = np.full((300, 400, 3), 235, np.uint8)               # papel branco
        flat[100:200, 120:300] = (190, 222, 236)                    # creme (BGR), claro
        flat[150:160, 50:60] = 225                                  # mancha cinza pequena
        m = A.paper_difference(flat, 8.0)
        self.assertTrue(m[150, 200] > 0 and m[105, 125] > 0)
        self.assertEqual(m[20, 20], 0)
        self.assertEqual(m[155, 55], 0)

    def test_low_model_confidence_warns(self):
        self.model.score = 0.5
        with diag.collect() as notes:
            A.segment_ai(self.emb, self.model, MMPP, classic_mask=self.classic)
        self.assertEqual([n.code for n in notes], ["ai_low_confidence"])
        self.assertTrue(notes[0].message.isascii())


# -----------------------------------------------------------------------------
# B. Pipeline e sessão com o modelo falso
# -----------------------------------------------------------------------------
def _thermpro_truth():
    """A peça do thermpro como a clássica a vê, 4 px (0,5 mm) mais justa — o que a IA faz."""
    pl = Pipeline(load_image(THERMPRO_JPG))
    pl.run(Params(shadow="remove"))
    classic = pl._memo["segment"][1]["mask"]
    return cv2.erode(classic, A._ellipse(0.5, 8.0)), classic


class AiPipelineCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truth, cls.classic = _thermpro_truth()
        cls.image = load_image(THERMPRO_JPG)

    def setUp(self):
        self.model = FakeModel(self.truth)
        patcher = mock.patch.object(A, "get_model", return_value=self.model)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestAiParams(unittest.TestCase):
    def test_points_are_normalized_and_round_trip_through_json(self):
        p = Params(method="ai", ai_points=[[1, -2, 1], (3.5, -4, 0)])
        self.assertEqual(p.ai_points, ((1.0, -2.0, 1), (3.5, -4.0, 0)))
        doc = p.to_json()
        self.assertEqual(doc["ai_points"], [[1.0, -2.0, 1], [3.5, -4.0, 0]])
        self.assertEqual(Params.from_json(doc), p)

    def test_bad_points_and_band_are_refused(self):
        for bad in ([[1, 2]], [[1, 2, 5]], "x"):
            with self.subTest(points=bad), self.assertRaises(ValueError):
                Params(method="ai", ai_points=bad)
        with self.assertRaises(ValueError):
            Params(ai_band_mm=-1)


class TestAiPipeline(AiPipelineCase):
    def test_ai_mask_is_the_model_grown_by_the_classic_and_embeds_once(self):
        pl = Pipeline(self.image)
        r = pl.run(Params(method="ai", shadow="remove"))
        seg = pl._memo["segment"][1]["mask"]
        self.assertTrue(np.array_equal(seg, A.grow_with_classic(self.truth, self.classic, 8.0)))
        self.assertEqual(r.ai_report["prompt"], "box")
        pl.run(Params(method="ai", shadow="remove", min_dist_mm=4.0))
        pl.run(Params(method="ai", shadow="remove", ai_band_mm=0.0))
        self.assertEqual(self.model.embeds, 1)
        self.assertEqual(pl.runs["embed"], 1)
        self.assertEqual(pl.runs["segment"], 2)
        self.assertTrue(np.array_equal(pl._memo["segment"][1]["mask"], self.truth))

    def test_photo_and_trace_never_touch_the_model(self):
        with mock.patch.object(A, "get_model", side_effect=AssertionError("model used")):
            Pipeline(self.image).run(Params(shadow="remove"))

    def test_clicks_map_between_screen_and_segmentation_under_rotation(self):
        pl = Pipeline(self.image)
        plain = pl.run(Params(method="ai", shadow="remove"))
        self.assertIsNone(plain.display_affine)
        self.assertEqual(plain.display_to_segment_mm((10.0, -20.0)), (10.0, -20.0))
        r = pl.run(Params(method="ai", shadow="remove"),
                   Edits(rot_deg=7.0, center=(90.0, -60.0)))
        p = (110.0, -50.0)
        q = r.display_to_segment_mm(p)
        self.assertGreater(abs(q[0] - p[0]) + abs(q[1] - p[1]), 1.0)
        np.testing.assert_allclose(r.segment_to_display_mm(q), p, atol=1e-9)
        # o centro do giro não se move; +7° (anti-horário) leva (1, 0) a (cos, sen)
        np.testing.assert_allclose(r.segment_to_display_mm((90.0, -60.0)), (90.0, -60.0),
                                   atol=1e-9)
        d = np.subtract(r.segment_to_display_mm((91.0, -60.0)), (90.0, -60.0))
        np.testing.assert_allclose(d, (np.cos(np.radians(7)), np.sin(np.radians(7))), atol=1e-9)


class TestAiSession(AiPipelineCase):
    def setUp(self):
        super().setUp()
        self.ses = Session()
        self.ses.open(THERMPRO_JPG)
        self.ses.run({"method": "ai", "shadow": "remove"})

    def test_screen_clicks_are_stored_in_segmentation_coordinates(self):
        self.ses.rotate(5.0)
        ys, xs = np.nonzero(self.truth)
        seg_pt = (float(xs.mean()) * MMPP, -float(ys.mean()) * MMPP)
        screen = self.ses.result.segment_to_display_mm(seg_pt)
        st = self.ses.set_ai_points([[screen[0], screen[1], 1], [1.0, -1.0, 0]])
        stored = st["params"]["ai_points"]
        np.testing.assert_allclose(stored[0][:2], seg_pt, atol=1e-3)
        self.assertEqual([p[2] for p in stored], [1, 0])
        np.testing.assert_allclose(st["ai_points"][0][:2], screen, atol=1e-3)
        self.assertEqual(st["ai"]["prompt"], "clicks")
        self.assertEqual(st["edits"]["rot_deg"], 5.0)             # o giro continua
        st = self.ses.set_ai_points([])
        self.assertEqual((st["params"]["ai_points"], st["ai"]["prompt"]), ([], "box"))

    def test_bad_clicks_and_missing_model_are_session_errors(self):
        for bad in ([[1, 2, 7]], [["a", 2, 1]]):
            with self.subTest(points=bad), self.assertRaises(SessionError):
                self.ses.set_ai_points(bad)
        with mock.patch.object(A, "get_model",
                               side_effect=A.ModelUnavailableError("offline")):
            ses = Session()
            ses.open(THERMPRO_JPG)
            with self.assertRaises(SessionError) as cm:
                ses.run({"method": "ai"})
        self.assertEqual(cm.exception.code, "ai_model_unavailable")


# -----------------------------------------------------------------------------
# C. Com o modelo de verdade
# -----------------------------------------------------------------------------
def _real_model_dir():
    for d in (os.environ.get("PTOO_MODEL_DIR"), os.path.join(ROOT, "scratch", "models")):
        if d and A.models_present(d):
            return d
    return None


@unittest.skipUnless(_real_model_dir(), "MobileSAM model files not available locally")
class TestRealModel(unittest.TestCase):
    """As medições da F6.3 (ver o cabeçalho de segment_ai.py)."""

    @classmethod
    def setUpClass(cls):
        cls.env = mock.patch.dict(os.environ, {"PTOO_MODEL_DIR": _real_model_dir()})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()

    def test_thermpro_ai_edge_is_the_classic_one_and_the_bare_model_is_tighter(self):
        pl = Pipeline(load_image(THERMPRO_JPG))
        pl.run(Params(shadow="remove"))
        classic = pl._memo["segment"][1]["mask"].copy()
        photo = pl.run(Params(shadow="remove")).metrics["obj_mm"]
        r = pl.run(Params(method="ai", shadow="remove"))
        self.assertGreaterEqual(r.ai_report["score"], 0.95)
        a, b = classic > 0, pl._memo["segment"][1]["mask"] > 0     # medido: 5 px de diferença
        self.assertGreaterEqual((a & b).sum() / (a | b).sum(), 0.9999)
        self.assertEqual(r.metrics["obj_mm"], photo)
        bare = pl.run(Params(method="ai", shadow="remove", ai_band_mm=0)).metrics["obj_mm"]
        full = r.metrics["obj_mm"]
        for a, b in zip(bare, full):
            self.assertTrue(0.25 <= b - a <= 1.5, (bare, full))
        self.assertEqual(pl.runs["embed"], 1)

    def test_growing_the_click_count_past_eight_does_not_crash(self):
        # F7.3: no OpenCV 5.1 a mesma Net do decodificador morre (crash nativo, sem
        # exceção) quando o nº de pontos cresce de < 8 para ≥ 8 — num subprocesso, para
        # o crash não derrubar a suíte
        code = ("import numpy as np\n"
                "from ptoo import segment_ai as A\n"
                "m = A.get_model()\n"
                "e = m.embed(np.full((400, 500, 3), 200, np.uint8))\n"
                "for n in (1, 7, 3, 9):\n"
                "    m.predict(e, [(20 + 30 * i, 20 + 20 * i) for i in range(n)], [1] * n)\n"
                "print('ok')\n")
        env = {**os.environ, "PYTHONPATH": ROOT}
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           env=env, timeout=120)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "ok"), p.stderr[-2000:])

    def test_trena_is_found_whole(self):
        r = Pipeline(load_image(TRENA_JPG)).run(Params(method="ai"))
        w, h = r.metrics["obj_mm"]
        self.assertAlmostEqual(w, 60.0, delta=1.5)
        self.assertAlmostEqual(h, 59.25, delta=1.5)
        self.assertGreaterEqual(r.ai_report["steps"], 2)
        self.assertGreaterEqual(r.metrics["contain"], 0.998)


if __name__ == "__main__":
    unittest.main()
