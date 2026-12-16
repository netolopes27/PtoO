#!/usr/bin/env python3
# =============================================================================
# imageio.py — I/O de imagem unicode-safe (load/write/encode)
# -----------------------------------------------------------------------------
# Copiado da v1 (load_image, write_image, encode_png_b64 do photo_to_outline.py)
# com as mensagens em inglês (D3) e o `encode_png` em bytes que a API da sessão
# serve (design.md §Sessão).
#
# Regra do projeto: NUNCA cv2.imread/cv2.imwrite — no Windows eles passam o
# caminho pela locale ANSI e falham SEM exceção em qualquer caminho com acento.
# Toda imagem entra e sai por aqui.
# =============================================================================

import base64
import os
import struct

import cv2
import numpy as np


def load_image(path):
    """Lê a foto em BGR. Os bytes vêm pelo Python (unicode nativo) e a decodificação é
    em memória — o imdecode aplica a orientação EXIF como o imread (teste prende isso)."""
    try:
        buf = np.fromfile(path, np.uint8)
    except OSError as e:                            # inexistente, sem permissão, é pasta…
        raise FileNotFoundError(f"cannot read image: {path} ({e})") from e
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None
    if img is None:
        raise FileNotFoundError(f"cannot read image: {path}")
    return img


def load_photo(path):
    """`load_image` + a câmera do EXIF (`read_camera`), lendo o arquivo uma vez só."""
    try:
        buf = np.fromfile(path, np.uint8)
    except OSError as e:
        raise FileNotFoundError(f"cannot read image: {path} ({e})") from e
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None
    if img is None:
        raise FileNotFoundError(f"cannot read image: {path}")
    return img, read_camera(buf.tobytes())


# Tags EXIF da câmera (F8.3): a focal equivalente 35 mm e o quadro que a câmera gravou.
_EXIF_IFD = 0x8769
_F35, _FRAME_W, _FRAME_H = 0xA405, 0xA002, 0xA003


def read_camera(data):
    """A câmera pelo EXIF de um JPEG: `{"focal_35mm": f, "frame_px": [w, h]}`, ou None se
    faltar algo. O quadro é o que a câmera gravou: diferente do arquivo = foto recortada
    (aí a focal não vale para o arquivo). Só stdlib: um APP1 'Exif', IFD0 → sub-IFD Exif."""
    try:
        i = bytes(data).find(b"Exif\x00\x00")
        if i < 0:
            return None
        t = bytes(data)[i + 6:]
        e = {b"II": "<", b"MM": ">"}[t[:2]]

        def entries(off):
            n = struct.unpack_from(e + "H", t, off)[0]
            for k in range(n):
                tag, typ, cnt = struct.unpack_from(e + "HHI", t, off + 2 + 12 * k)
                yield tag, typ, cnt, off + 2 + 12 * k + 8

        def value(typ, pos):
            if typ == 3:                                    # SHORT
                return struct.unpack_from(e + "H", t, pos)[0]
            if typ == 4:                                    # LONG
                return struct.unpack_from(e + "I", t, pos)[0]
            return None

        sub = next((value(typ, pos) for tag, typ, _c, pos in
                    entries(struct.unpack_from(e + "I", t, 4)[0]) if tag == _EXIF_IFD), None)
        if sub is None:
            return None
        got = {tag: value(typ, pos) for tag, typ, _c, pos in entries(sub)}
        f35, w, h = got.get(_F35), got.get(_FRAME_W), got.get(_FRAME_H)
        if not (f35 and w and h):
            return None
        return {"focal_35mm": float(f35), "frame_px": [int(w), int(h)]}
    except (KeyError, struct.error, ValueError):
        return None


def decode_image(data):
    """Bytes de um arquivo de imagem (upload do app) → BGR, com a mesma orientação EXIF
    do `load_image`. ValueError se não for uma imagem."""
    buf = np.frombuffer(bytes(data), np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None
    if img is None:
        raise ValueError("not a readable image")
    return img


def write_image(path, img):
    """Contraparte de `load_image` — grava pelo mesmo caminho (unicode OK) e ERRA ALTO
    (o imwrite devolvia False em silêncio: acento, permissão, disco cheio). O formato
    vem da extensão (sem extensão = PNG)."""
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise OSError(f"cannot encode image as {ext}: {path}")
    buf.tofile(path)                                # levanta OSError se não gravar
    return path


def encode_png(img):
    """Imagem OpenCV → bytes PNG (o formato das imagens na API da sessão)."""
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("cannot encode image as PNG")
    return buf.tobytes()


def encode_png_b64(img):
    """Imagem OpenCV → base64 de PNG (string ascii, sem o prefixo `data:`), para a foto
    embutida no overlay SVG."""
    return base64.b64encode(encode_png(img)).decode("ascii")
