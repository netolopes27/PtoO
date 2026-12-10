#!/usr/bin/env python3
# =============================================================================
# test_imageio.py — I/O de imagem unicode-safe (ptoo.imageio)
# -----------------------------------------------------------------------------
# Portado de TestUnicodeImageIO da v1. `cv2.imread`/`cv2.imwrite` usam a locale
# ANSI no Windows: num caminho com ACENTO o read devolve None e o write devolve
# False — SEM exceção. `load_image`/`write_image` passam os bytes pelo Python
# (unicode OK) e ERRAM ALTO. O nome de item acentuado é o caso normal
# (`samples/peça.jpg`), não a exceção.
# =============================================================================

import base64
import os
import struct
import tempfile
import unittest

import cv2
import numpy as np

from ptoo import imageio


class TestUnicodeImageIO(unittest.TestCase):
    def test_roundtrip_on_accented_path(self):
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "acentuação")
            os.makedirs(d)
            img = np.full((8, 12, 3), 200, np.uint8)
            img[2:5, 3:9] = (10, 20, 30)
            path = os.path.join(d, "peça.png")
            imageio.write_image(path, img)
            self.assertTrue(os.path.exists(path))
            np.testing.assert_array_equal(imageio.load_image(path), img)

    def test_write_image_raises_when_unwritable(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(OSError):
                imageio.write_image(os.path.join(td, "no_such_dir", "x.png"),
                                    np.zeros((4, 4, 3), np.uint8))

    def test_exif_orientation_matches_imread(self):
        """`load_image` decodifica em MEMÓRIA (imdecode); o imread aplica a ORIENTAÇÃO
        EXIF, que toda foto de celular carrega. Se um bump de OpenCV parar de aplicar
        EXIF no imdecode, toda foto retratada sairia girada em silêncio: este teste
        prende a equivalência com o imread (referência, caminho ASCII) no mesmo arquivo."""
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
            got = imageio.load_image(path)
            self.assertEqual(got.shape, (80, 40, 3))    # girado: 80x40, não 40x80
            self.assertEqual(got.shape, ref.shape)
            np.testing.assert_array_equal(got, ref)

    def test_load_image_raises_on_corrupt_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "não_é_imagem.jpg")
            with open(path, "wb") as fh:
                fh.write(b"this is not a JPEG")
            with self.assertRaises(FileNotFoundError) as cm:
                imageio.load_image(path)
            self.assertIn("cannot read image", str(cm.exception))   # inglês (D3)

    def test_load_image_raises_on_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            imageio.load_image(os.path.join(tempfile.gettempdir(), "ptoo_missing_ã.jpg"))


class TestEncode(unittest.TestCase):
    def test_png_bytes_and_b64_roundtrip(self):
        # Novo na v2: a API serve imagens como bytes PNG (design.md §Sessão); o b64 é o mesmo
        # conteúdo, usado no overlay SVG embutido.
        img = np.zeros((5, 7, 3), np.uint8)
        img[1:3, 2:5] = (255, 128, 0)
        png = imageio.encode_png(img)
        self.assertTrue(png.startswith(b"\x89PNG"))
        dec = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        np.testing.assert_array_equal(dec, img)
        self.assertEqual(base64.b64decode(imageio.encode_png_b64(img)), png)


if __name__ == "__main__":
    unittest.main()
