#!/usr/bin/env python3
# =============================================================================
# test_v1_warps.py — as emulações dos warps do OpenCV 4.x (tests/v1_warps.py)
# -----------------------------------------------------------------------------
# A prova de que elas batem byte a byte com o 4.13 de verdade é a paridade com a
# v1 (test_parity*, que só passa com elas). Aqui ficam as propriedades que não
# dependem da versão: casos em que todo OpenCV tem de dar o mesmo resultado.
# =============================================================================

import unittest

import cv2
import numpy as np

from tests.v1_warps import load_homographies, warp_affine_v4, warp_perspective_v4


def _image(h=60, w=80, ch=3, seed=0):
    rng = np.random.default_rng(seed)
    shape = (h, w, ch) if ch else (h, w)
    return rng.integers(0, 256, shape, dtype=np.uint8)


class TestWarpEmulation(unittest.TestCase):
    def test_integer_translation_is_exact_like_any_opencv(self):
        img = _image()
        M = np.array([[1.0, 0, 3], [0, 1, -2]])
        for flags in (cv2.INTER_LINEAR, cv2.INTER_NEAREST):
            want = cv2.warpAffine(img, M, (80, 60), flags=flags, borderValue=(255, 255, 255))
            got = warp_affine_v4(img, M, (80, 60), flags=flags, borderValue=(255, 255, 255))
            self.assertTrue(np.array_equal(want, got), flags)
        H = np.array([[1.0, 0, 3], [0, 1, -2], [0, 0, 1]])
        self.assertTrue(np.array_equal(
            cv2.warpPerspective(img, H, (80, 60), flags=cv2.INTER_LINEAR,
                                borderValue=(255, 255, 255)),
            warp_perspective_v4(img, H, (80, 60))))

    def test_mirror_of_a_mask_and_replicated_border(self):
        mask = _image(ch=0, seed=1)
        M = np.array([[-1.0, 0.0, 79.0], [0.0, 1.0, 0.0]], np.float32)
        self.assertTrue(np.array_equal(
            cv2.warpAffine(mask, M, (80, 60), flags=cv2.INTER_NEAREST, borderValue=0),
            warp_affine_v4(mask, M, (80, 60), flags=cv2.INTER_NEAREST, borderValue=0)))
        img = _image(seed=2)
        M = np.array([[1.0, 0, -10], [0, 1, 7]])
        self.assertTrue(np.array_equal(
            cv2.warpAffine(img, M, (80, 60), borderMode=cv2.BORDER_REPLICATE),
            warp_affine_v4(img, M, (80, 60), borderMode=cv2.BORDER_REPLICATE)))

    def test_rotation_stays_within_one_level_of_the_current_opencv(self):
        # imagem suave (como uma foto): o arredondamento de 1/32 px vale < 1 nível
        ys, xs = np.mgrid[0:60, 0:80]
        img = np.dstack([xs * 3, ys * 4, xs + ys]).astype(np.uint8)
        M = cv2.getRotationMatrix2D((40.3, 29.7), -1.9, 1.0)
        a = cv2.warpAffine(img, M, (80, 60), borderMode=cv2.BORDER_REPLICATE).astype(int)
        b = warp_affine_v4(img, M, (80, 60), borderMode=cv2.BORDER_REPLICATE).astype(int)
        self.assertLessEqual(np.abs(a - b).max(), 1)

    def test_homographies_cover_every_golden_photo(self):
        import json
        import os
        from tests.test_parity import GOLDEN, SIDECAR_GOLDEN
        imgs = set()
        for path in (GOLDEN, SIDECAR_GOLDEN):
            with open(path, encoding="utf-8") as fh:
                imgs |= {c["image"] for c in json.load(fh)["cases"].values()}
        Hs = load_homographies()
        self.assertEqual(set(Hs), imgs)
        for H in Hs.values():
            self.assertEqual(H.shape, (3, 3))


if __name__ == "__main__":
    unittest.main()
