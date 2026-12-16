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


def _jpeg_with_camera_exif(img, f35=23, frame=(4000, 1800), big_endian=False):
    """JPEG com um APP1/Exif mínimo: IFD0 → sub-IFD Exif com FocalLengthIn35mmFilm (0xA405),
    PixelXDimension (0xA002, LONG) e PixelYDimension (0xA003, SHORT)."""
    e = ">" if big_endian else "<"
    ok, buf = cv2.imencode(".jpg", img)
    head = (b"MM\x00*" if big_endian else b"II*\x00") + struct.pack(e + "I", 8)
    ifd0 = struct.pack(e + "H", 1) + struct.pack(e + "HHII", 0x8769, 4, 1, 26) \
        + struct.pack(e + "I", 0)                       # 8 + 2 + 12 + 4 = 26
    sub = (struct.pack(e + "H", 3)
           + struct.pack(e + "HHI", 0xA405, 3, 1) + struct.pack(e + "HH", f35, 0)
           + struct.pack(e + "HHII", 0xA002, 4, 1, frame[0])
           + struct.pack(e + "HHI", 0xA003, 3, 1) + struct.pack(e + "HH", frame[1], 0)
           + struct.pack(e + "I", 0))
    exif = b"Exif\x00\x00" + head + ifd0 + sub
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    jpg = buf.tobytes()
    return jpg[:2] + app1 + jpg[2:]


class TestCameraExif(unittest.TestCase):
    """F8.3: a focal do EXIF (equivalente 35 mm) e o tamanho do quadro da câmera — com eles a
    pose pela base dá a altura da câmera. O quadro serve para saber se a foto foi recortada."""

    def test_reads_focal_and_frame_in_both_byte_orders(self):
        img = np.zeros((30, 40, 3), np.uint8)
        for be in (False, True):
            data = _jpeg_with_camera_exif(img, big_endian=be)
            self.assertEqual(imageio.read_camera(data),
                             {"focal_35mm": 23.0, "frame_px": [4000, 1800]})

    def test_none_without_exif_or_with_garbage(self):
        ok, buf = cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))
        self.assertIsNone(imageio.read_camera(buf.tobytes()))
        self.assertIsNone(imageio.read_camera(b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00II*\x00\xff"))
        self.assertIsNone(imageio.read_camera(b""))

    def test_load_photo_returns_the_image_and_the_camera(self):
        img = np.full((30, 40, 3), 90, np.uint8)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "câmera.jpg")
            with open(path, "wb") as fh:
                fh.write(_jpeg_with_camera_exif(img, f35=26, frame=(40, 30)))
            got, cam = imageio.load_photo(path)
            self.assertEqual(got.shape, (30, 40, 3))
            self.assertEqual(cam, {"focal_35mm": 26.0, "frame_px": [40, 30]})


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
