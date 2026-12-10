#!/usr/bin/env python3
# =============================================================================
# v1_warps.py — os warps EXATOS do OpenCV 4.x, para a paridade com a v1 rodar no 5.x (D7)
# -----------------------------------------------------------------------------
# A v1 (e o golden dela) rodou no OpenCV 4.13. No OpenCV 5.1 o pipeline da v2 sai
# diferente da v1 só por causa dos warps (medido na F6.1):
#   - warpPerspective (retificação): o 5.x interpola com mais precisão — contra a
#     bilinear exata, erro máximo 0,50 nível de cinza contra 2,25 do 4.x; e a
#     homografia do findHomography muda ~4e-7 (4e-6 mm no canvas);
#   - warpAffine (giro manual e nivelamento): o 5.x arredonda a coordenada de outro
#     jeito — ±1–2 níveis na foto girada e poucos pixels de borda na máscara.
# Com esses dois warps iguais aos do 4.x, todo o resto do pipeline dá o SVG da v1
# byte a byte. Para a prova continuar na suíte sem o OpenCV 4 instalado:
#   - tests/golden/v1_homographies.json guarda a homografia que a v1 achou em cada
#     foto do golden (gerada com o OpenCV 4.13);
#   - `warp_perspective_v4` e `warp_affine_v4` reproduzem em numpy o código do 4.x:
#     coordenada de origem em ponto fixo (1/32 px no bilinear; 2^-10 px no afim antes
#     disso), a perspectiva acumulada em blocos de 64 colunas, e pesos bilineares
#     inteiros em escala 2^15 — conferidos byte a byte contra o 4.13 (as 11 fotos do
#     golden; giros, espelho e bordas variados no afim);
#   - `v1_warps(image)` liga as duas dentro de um bloco `with`.
# =============================================================================

import contextlib
import json
import os
from unittest import mock

import cv2
import numpy as np

from ptoo import pipeline as PL
from ptoo import rectify as R
from ptoo import target as CT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOMOGRAPHIES = os.path.join(ROOT, "tests", "golden", "v1_homographies.json")

INTER_BITS = 5                    # o 4.x arredonda a coordenada bilinear para 1/32 px
TAB = 1 << INTER_BITS
COEF_BITS = 15                    # pesos bilineares inteiros que somam 2^15
BLOCK_W = 64                      # largura do bloco em que o 4.x acumula a perspectiva
AB_BITS = 10                      # ponto fixo da coordenada no warpAffine do 4.x
AB_SCALE = 1 << AB_BITS


def load_homographies():
    with open(HOMOGRAPHIES, encoding="utf-8") as fh:
        return {k: np.array(v, np.float64) for k, v in json.load(fh)["homographies"].items()}


def _sampler(src, border_mode, border_value):
    """Leitura de pixels com a borda do OpenCV (constante ou replicada), em int64."""
    img = src if src.ndim == 3 else src[..., None]
    sh, sw, ch = img.shape
    bv = np.ravel(border_value)
    bv = np.resize(bv, ch).astype(np.int64) if bv.size > 1 else np.full(ch, bv[0], np.int64)

    def at(yy, xx):
        v = img[np.clip(yy, 0, sh - 1), np.clip(xx, 0, sw - 1)].astype(np.int64)
        if border_mode == cv2.BORDER_REPLICATE:
            return v
        inside = (xx >= 0) & (xx < sw) & (yy >= 0) & (yy < sh)
        return np.where(inside[..., None], v, bv)
    return img, at, bv


def _bilinear(at, X, Y):
    """X, Y: coordenada de origem em 1/32 px (int64) → soma ponderada arredondada."""
    sx, sy = X >> INTER_BITS, Y >> INTER_BITS
    ax, ay = X & (TAB - 1), Y & (TAB - 1)
    k = (1 << COEF_BITS) // (TAB * TAB)
    wts = ((TAB - ax) * (TAB - ay) * k, ax * (TAB - ay) * k, (TAB - ax) * ay * k, ax * ay * k)
    acc = sum(at(yy, xx) * wt[..., None] for (yy, xx), wt in
              zip(((sy, sx), (sy, sx + 1), (sy + 1, sx), (sy + 1, sx + 1)), wts))
    return (acc + (1 << (COEF_BITS - 1))) >> COEF_BITS, sx, sy


def _finish(out, src):
    out = np.clip(out, 0, 255).astype(src.dtype)
    return out if src.ndim == 3 else out[..., 0]


def warp_perspective_v4(src, H, dsize, border=255):
    """cv2.warpPerspective(src, H, dsize, INTER_LINEAR, BORDER_CONSTANT) do OpenCV 4.x."""
    w, h = dsize
    M = cv2.invert(np.asarray(H, np.float64), flags=cv2.DECOMP_LU)[1].ravel()   # destino → origem
    ys, xs = np.mgrid[0:h, 0:w]
    xb = (xs // BLOCK_W) * BLOCK_W
    x1 = (xs - xb).astype(np.float64)
    X0 = M[0] * xb + M[1] * ys + M[2]
    Y0 = M[3] * xb + M[4] * ys + M[5]
    W = M[6] * xb + M[7] * ys + M[8] + M[6] * x1
    W = np.where(W != 0, TAB / np.where(W != 0, W, 1.0), 0.0)
    X = np.rint(np.clip((X0 + M[0] * x1) * W, -2**31, 2**31 - 1)).astype(np.int64)
    Y = np.rint(np.clip((Y0 + M[3] * x1) * W, -2**31, 2**31 - 1)).astype(np.int64)
    img, at, bv = _sampler(src, cv2.BORDER_CONSTANT, border)
    out, sx, sy = _bilinear(at, X, Y)
    sh, sw = img.shape[:2]
    out[(sx < -1) | (sx >= sw) | (sy < -1) | (sy >= sh)] = bv
    return _finish(out, src)


def warp_affine_v4(src, M, dsize, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                   borderValue=0):
    """cv2.warpAffine do OpenCV 4.x (INTER_LINEAR/INTER_NEAREST; borda constante ou replicada)."""
    w, h = dsize
    m = np.asarray(M, np.float64).reshape(2, 3).ravel().copy()
    D = m[0] * m[4] - m[1] * m[3]                          # inversão como no 4.x
    D = 1.0 / D if D != 0 else 0.0
    m[0], m[4] = m[4] * D, m[0] * D
    m[1] *= -D
    m[3] *= -D
    m[2], m[5] = -m[0] * m[2] - m[1] * m[5], -m[3] * m[2] - m[4] * m[5]
    nearest = (flags & cv2.INTER_MAX) == cv2.INTER_NEAREST
    rd = AB_SCALE // 2 if nearest else AB_SCALE // TAB // 2
    xs, ys = np.arange(w), np.arange(h)
    ad = np.rint(m[0] * xs * AB_SCALE).astype(np.int64)
    bd = np.rint(m[3] * xs * AB_SCALE).astype(np.int64)
    X = np.rint((m[1] * ys + m[2]) * AB_SCALE).astype(np.int64)[:, None] + rd + ad[None, :]
    Y = np.rint((m[4] * ys + m[5]) * AB_SCALE).astype(np.int64)[:, None] + rd + bd[None, :]
    img, at, bv = _sampler(src, borderMode, borderValue)
    if nearest:
        return _finish(at(Y >> AB_BITS, X >> AB_BITS), src)
    out, sx, sy = _bilinear(at, X >> (AB_BITS - INTER_BITS), Y >> (AB_BITS - INTER_BITS))
    if borderMode != cv2.BORDER_REPLICATE:
        sh, sw = img.shape[:2]
        out[(sx < -1) | (sx >= sw) | (sy < -1) | (sy >= sh)] = bv
    return _finish(out, src)


def rectify_like_v1(img, H_img2mm, dict_name=R.DICT_NAME):
    """O `rectify` com a homografia da v1 e o warp do 4.x (avisos e confiança reais)."""
    layout = CT.target_layout(dict_name=dict_name)
    x0, y0, x1, y1 = layout["inner_rect"]
    p = R.PX_PER_MM
    S = np.array([[p, 0, -x0 * p], [0, p, -y0 * p], [0, 0, 1]], np.float64)
    size = (int(round((x1 - x0) * p)), int(round((y1 - y0) * p)))
    _rect, mmpp, _, conf = R.rectify(img, dict_name=dict_name)
    return warp_perspective_v4(img, S @ H_img2mm, size), mmpp, mmpp, conf


@contextlib.contextmanager
def v1_warps(image_rel):
    """Dentro do bloco, o pipeline retifica `image_rel` (caminho do golden) e gira como a v1."""
    H = load_homographies()[image_rel]
    with mock.patch.object(PL, "rectify",
                           lambda img, dict_name=R.DICT_NAME: rectify_like_v1(img, H, dict_name)), \
            mock.patch.object(cv2, "warpAffine", warp_affine_v4):
        yield
