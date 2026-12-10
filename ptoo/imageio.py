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
