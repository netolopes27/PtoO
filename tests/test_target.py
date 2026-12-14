#!/usr/bin/env python3
# =============================================================================
# test_target.py — alvo de calibração: layout, detecção sintética e base.svg
# -----------------------------------------------------------------------------
# Portado de test_calibration_target.py da v1, mais o contrato da v2:
#   A. Layout puro — geometria em mm (ptoo.target), sem OpenCV.
#   B. Detecção sintética — renderiza os marcadores numa "foto" numpy, roda o
#      detector ArUco e recupera a homografia imagem→mm, inclusive sob perspectiva.
#   C. base.svg — a GEOMETRIA é byte a byte a da base da v1 (bases já impressas
#      seguem valendo); só o texto embutido (comentário e rodapé) foi traduzido
#      para o inglês (D9). O renderizador e `python -m ptoo target` gravam o
#      mesmo arquivo que está no repositório.
# =============================================================================

import hashlib
import os
import tempfile
import unittest

import cv2
import numpy as np

from ptoo import target as CT
from ptoo import target_svg as TS
from tests.test_cli import run_cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_SVG = os.path.join(ROOT, "base.svg")
# SHA-256 do base.svg da v2 (texto em inglês, D9). O da v1 (tag v1-final) era 615ccdc3….
BASE_SVG_SHA256 = "c1b0cabffe0c5565b98316d90b91313951e566990eeaf60f96118e6ee859e234"
# SHA-256 só da geometria (sem as linhas do comentário e do <text>), igual ao da v1.
# Mudar ISTO invalida as bases já impressas.
BASE_SVG_GEOMETRY_SHA256 = "bf9a92a84d0cca4e826ef046e06c9bd22270074ef5fcde6feda97295d88a437e"
TEXT_LINE_PREFIXES = ("  <!--", "  <text")


def geometry_sha256(svg_bytes):
    """SHA-256 do SVG sem as linhas de texto: o que o detector e a impressão veem."""
    lines = svg_bytes.decode("utf-8").split("\n")
    kept = [ln for ln in lines if not ln.startswith(TEXT_LINE_PREFIXES)]
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()


# =============================================================================
# A. LAYOUT PURO
# =============================================================================
class TestTargetLayout(unittest.TestCase):
    def setUp(self):
        self.L = CT.target_layout()

    def test_deterministic(self):
        a = CT.target_layout()
        b = CT.target_layout()
        self.assertEqual([m.corners_mm() for m in a["markers"]],
                         [m.corners_mm() for m in b["markers"]])

    def test_ids_unique_and_sequential(self):
        ids = [m.id for m in self.L["markers"]]
        self.assertEqual(ids, list(range(len(ids))))
        self.assertEqual(len(set(ids)), len(ids))

    def test_count_within_dictionary_and_enough_for_homography(self):
        n = len(self.L["markers"])
        self.assertLessEqual(n, self.L["capacity"])
        self.assertGreaterEqual(n, 8)  # robustez de homografia

    def test_markers_inside_printable_area(self):
        # Tudo dentro da margem branca (impressão sem sangria).
        W, H = self.L["page"]
        m = self.L["page_margin"]
        s = self.L["marker_mm"]
        for mk in self.L["markers"]:
            self.assertGreaterEqual(mk.x, m - 1e-6)
            self.assertGreaterEqual(mk.y, m - 1e-6)
            self.assertLessEqual(mk.x + s, W - m + 1e-6)
            self.assertLessEqual(mk.y + s, H - m + 1e-6)

    def test_markers_do_not_invade_inner_white(self):
        # Moldura só: nenhum marcador cruza o miolo branco do objeto.
        x0, y0, x1, y1 = self.L["inner_rect"]
        s = self.L["marker_mm"]
        for mk in self.L["markers"]:
            overlaps = (mk.x < x1 and mk.x + s > x0 and
                        mk.y < y1 and mk.y + s > y0)
            self.assertFalse(overlaps, f"marcador {mk.id} invade o miolo")

    def test_inner_rect_fits_thermpro(self):
        # Campo do thermpro ~117x107mm; o miolo precisa acomodar com folga.
        x0, y0, x1, y1 = self.L["inner_rect"]
        self.assertGreaterEqual(x1 - x0, 130.0)
        self.assertGreaterEqual(y1 - y0, 120.0)

    def test_corner_order_is_aruco(self):
        m = CT.Marker(0, 10.0, 20.0, 6.0)
        self.assertEqual(m.corners_mm(),
                         [(10, 20), (16, 20), (16, 26), (10, 26)])

    def test_edge_positions_single_when_two_would_violate_gap(self):
        # Span curto (não cabem 2 marcadores com o vão mínimo): devolve UM, centrado.
        pos = CT._edge_positions(0.0, 20.0, 16.0, 9.6)   # span útil = 4 mm < 16+9.6
        self.assertEqual(len(pos), 1)
        self.assertAlmostEqual(pos[0], 2.0)              # centrado em [0, 20-16]

    def test_tight_page_yields_single_marker_rows_without_overlap(self):
        L = CT.target_layout(page=(95.0, 95.0), marker_mm=30.0)
        s = L["marker_mm"]
        ms = L["markers"]
        self.assertGreaterEqual(len(ms), 2)
        for i in range(len(ms)):
            for j in range(i + 1, len(ms)):
                a, b = ms[i], ms[j]
                self.assertFalse(a.x < b.x + s and a.x + s > b.x and
                                 a.y < b.y + s and a.y + s > b.y,
                                 f"marcadores {a.id} e {b.id} sobrepostos")

    def test_degenerate_inner_rect_raises(self):
        with self.assertRaises(ValueError):
            CT.target_layout(page=(60.0, 60.0), marker_mm=30.0)

    def test_unknown_dict_raises_value_error(self):
        with self.assertRaises(ValueError):
            CT.target_layout(dict_name="DICT_BOGUS")

    def test_fmt_mm(self):
        # Formato único dos números em mm no SVG: 4 casas, sem zeros à direita, '-0'→'0'.
        self.assertEqual(CT.fmt_mm(1.50000), "1.5")
        self.assertEqual(CT.fmt_mm(2.0), "2")
        self.assertEqual(CT.fmt_mm(-0.00001), "0")
        self.assertEqual(CT.fmt_mm(0.123456), "0.1235")


# =============================================================================
# B. DETECÇÃO SINTÉTICA
# =============================================================================
class TestTargetDetection(unittest.TestCase):
    SCALE = 6.0  # px por mm na "foto" sintética

    @staticmethod
    def _render(layout, scale):
        """Renderiza o alvo numa imagem numpy (fundo branco) no dado px/mm."""
        W, H = layout["page"]
        img = np.full((int(round(H * scale)), int(round(W * scale))), 255, np.uint8)
        dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, layout["dict"]))
        mods = layout["modules"]
        for mk in layout["markers"]:
            k = max(1, int(round(mk.size * scale / mods)))
            side = mods * k
            bm = cv2.aruco.generateImageMarker(dic, mk.id, side)
            x0 = int(round(mk.x * scale))
            y0 = int(round(mk.y * scale))
            img[y0:y0 + side, x0:x0 + side] = bm
        return img

    @staticmethod
    def _detect(img, dict_name):
        dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dict_name))
        det = cv2.aruco.ArucoDetector(dic, cv2.aruco.DetectorParameters())
        corners, ids, _ = det.detectMarkers(img)
        return corners, ids

    def _correspondences(self, layout, corners, ids):
        """Casa cantos detectados (px) com cantos do layout (mm)."""
        lut = dict(CT.homography_correspondences(layout))
        src, dst = [], []
        for c, i in zip(corners, ids.flatten()):
            for (px, mm) in zip(c.reshape(-1, 2), lut[int(i)]):
                src.append(px)
                dst.append(mm)
        return np.array(src, np.float64), np.array(dst, np.float64)

    def test_all_markers_detected_flat(self):
        L = CT.target_layout()
        img = self._render(L, self.SCALE)
        corners, ids = self._detect(img, L["dict"])
        self.assertIsNotNone(ids)
        found = set(int(i) for i in ids.flatten())
        self.assertEqual(found, set(m.id for m in L["markers"]))

    def test_homography_recovers_mm_flat(self):
        L = CT.target_layout()
        img = self._render(L, self.SCALE)
        corners, ids = self._detect(img, L["dict"])
        src, dst = self._correspondences(L, corners, ids)
        Hmat, _ = cv2.findHomography(src, dst, cv2.RANSAC, 2.0)
        s = L["marker_mm"]
        for c in corners:
            pts = c.reshape(-1, 1, 2).astype(np.float64)
            mm = cv2.perspectiveTransform(pts, Hmat).reshape(-1, 2)
            for a, b in [(0, 1), (1, 2), (2, 3), (3, 0)]:
                side = float(np.hypot(*(mm[a] - mm[b])))
                self.assertAlmostEqual(side, s, delta=0.4)

    def test_homography_removes_perspective(self):
        L = CT.target_layout()
        flat = self._render(L, self.SCALE)
        h, w = flat.shape
        src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        d = 0.12
        dstq = np.float32([[w * 0.05, h * 0.02], [w * 0.98, h * 0.10],
                           [w * (1 - d * 0.3), h * 0.97], [w * 0.02, h * 0.90]])
        Wp = cv2.getPerspectiveTransform(src, dstq)
        warped = cv2.warpPerspective(flat, Wp, (w, h), borderValue=255)
        corners, ids = self._detect(warped, L["dict"])
        self.assertIsNotNone(ids)
        self.assertGreaterEqual(len(ids), int(0.8 * len(L["markers"])))
        s = L["marker_mm"]
        src2, dst2 = self._correspondences(L, corners, ids)
        Hmat, _ = cv2.findHomography(src2, dst2, cv2.RANSAC, 2.0)
        sides = []
        for c in corners:
            pts = c.reshape(-1, 1, 2).astype(np.float64)
            mm = cv2.perspectiveTransform(pts, Hmat).reshape(-1, 2)
            for a, b in [(0, 1), (1, 2), (2, 3), (3, 0)]:
                sides.append(float(np.hypot(*(mm[a] - mm[b]))))
        sides = np.array(sides)
        self.assertAlmostEqual(float(sides.mean()), s, delta=0.3)
        self.assertLess(float(sides.std()), 0.5)  # uniforme em todo o campo


# =============================================================================
# C. base.svg — contrato da base impressa
# =============================================================================
class TestBaseSvg(unittest.TestCase):
    def test_committed_base_svg_hash(self):
        with open(BASE_SVG, "rb") as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), BASE_SVG_SHA256)

    def test_geometry_is_the_v1_one(self):
        # Bases impressas com a v1 seguem valendo: só o texto mudou.
        with open(BASE_SVG, "rb") as fh:
            self.assertEqual(geometry_sha256(fh.read()), BASE_SVG_GEOMETRY_SHA256)

    def test_embedded_text_is_english_ascii(self):
        # D9 (texto que o usuário vê, em inglês — D3): o comentário e o rodapé.
        svg = TS.render_svg(CT.default_layout())
        text = [ln for ln in svg.split("\n") if ln.startswith(TEXT_LINE_PREFIXES)]
        self.assertEqual(len(text), 2)
        joined = "\n".join(text)
        self.assertTrue(joined.isascii())
        self.assertIn("calibration target", joined)
        self.assertIn("print on A4 at 100%", joined)
        for pt in ("calibracao", "imprima", "pagina", "objeto", "marcadores"):
            self.assertNotIn(pt, joined)

    def test_render_is_byte_identical_to_base_svg(self):
        with open(BASE_SVG, "rb") as fh:
            want = fh.read()
        got = TS.render_svg(CT.default_layout()).encode("utf-8")
        self.assertEqual(got, want)

    def test_cli_writes_byte_identical_base_svg(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "bãse.svg")          # caminho com acento
            code, stdout, _ = run_cli(["target", "--out", out])
            self.assertEqual(code, 0)
            with open(out, "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), BASE_SVG_SHA256)
            self.assertIn("markers", stdout)          # resumo em inglês (D3)

    def test_cli_unknown_dict_rejected_at_parse(self):
        code, _, err = run_cli(["target", "--dict", "DICT_BOGUS", "--out", os.devnull])
        self.assertEqual(code, 2)
        self.assertIn("DICT_BOGUS", err)

    def test_cli_too_many_markers_is_an_error_in_english(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "t.svg")
            code, _, err = run_cli(["target", "--marker-mm", "4", "--out", out])
            self.assertEqual(code, 2)
            self.assertIn("capacity", err)
            self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
