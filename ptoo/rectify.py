#!/usr/bin/env python3
# =============================================================================
# rectify.py — estágio 1: detecção ArUco + homografia + recorte do miolo
# -----------------------------------------------------------------------------
# Copiado do photo_to_outline.py da v1 (F1.2): detecta a moldura de marcadores
# da base impressa, resolve a homografia imagem→mm e retifica o MIOLO BRANCO
# num canvas métrico de escala uniforme (PX_PER_MM). Mudanças da cópia: avisos
# estruturados (diag) e mensagens em inglês (D3).
#
# O layout vem de target.py — fonte única, a mesma que gera o base.svg.
# =============================================================================

import math
import os

import cv2
import numpy as np

from ptoo import diag
from ptoo import target as CT
from ptoo.imageio import write_image

PX_PER_MM = 8.0            # resolução do canvas métrico retificado (px/mm)
DICT_NAME = "DICT_4X4_50"  # dicionário ArUco da base; DEVE casar com a impressa
MIN_MARKERS = 8            # mínimo de marcadores detectados p/ homografia confiável
TILT_WARN_DEG = 5.0        # avisa se a câmera passou disto do nadir (paralaxe cresce)


class GridDetectionError(RuntimeError):
    """Confiança insuficiente na retificação (marcadores ArUco insuficientes)."""


def homography_from_corners(src4, dst4):
    """Homografia exata de 4 pares de pontos (src → dst)."""
    s = np.array(src4, np.float32)
    d = np.array(dst4, np.float32)
    return cv2.getPerspectiveTransform(s, d)


def detect_markers(gray, dict_name=DICT_NAME):
    """Detecta os marcadores ArUco da base. Devolve `(corners, ids)` onde `corners`
    é a lista de arrays (1×4×2) de cantos sub-pixel (ordem ArUco) e `ids` é a lista
    de IDs inteiros (vazia se nenhum)."""
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dict_name))
    det = cv2.aruco.ArucoDetector(dic, cv2.aruco.DetectorParameters())
    corners, ids, _rej = det.detectMarkers(gray)
    return list(corners), ([] if ids is None else [int(i) for i in ids.flatten()])


def aruco_correspondences(corners, ids, layout):
    """Casa os cantos DETECTADOS (px na imagem) com os cantos NOMINAIS (mm) de cada
    marcador, pelo ID — o contrato de `target.homography_correspondences`.
    Devolve `(img_pts Nx2, mm_pts Nx2)` em float32 (4 pontos por marcador casado)."""
    corr = dict(CT.homography_correspondences(layout))
    img_pts, mm_pts = [], []
    for c, i in zip(corners, ids):
        if i in corr:
            for (px, py), (mx, my) in zip(np.asarray(c).reshape(-1, 2), corr[i]):
                img_pts.append((float(px), float(py)))
                mm_pts.append((float(mx), float(my)))
    return np.array(img_pts, np.float32), np.array(mm_pts, np.float32)


def estimate_tilt_deg(H_mm2img, image_shape):
    """Inclinação (graus) entre o eixo da câmera e a NORMAL do papel, a partir da
    homografia mm→pixel `H_mm2img` — o INVERSO da imagem→mm que a retificação já
    resolveu (nada de um segundo RANSAC aqui) — decomposta com uma intrínseca
    APROXIMADA (foco ~1,2·lado maior — chute razoável p/ celular). Mede o quão longe
    do nadir a foto está; o valor é aproximado (não temos calibração da lente),
    serve de aviso de paralaxe. Devolve `nan` se não der p/ estimar."""
    if H_mm2img is None:
        return float("nan")
    h, w = image_shape[:2]
    f = 1.2 * max(h, w)
    K = np.array([[f, 0, w / 2.0], [0, f, h / 2.0], [0, 0, 1]], np.float64)
    B = np.linalg.inv(K) @ np.asarray(H_mm2img, np.float64)
    n0 = np.linalg.norm(B[:, 0])
    if n0 < 1e-12:                             # homografia degenerada
        return float("nan")
    lam = 1.0 / n0
    r0 = B[:, 0] * lam
    r1 = B[:, 1] * lam
    r2 = np.cross(r0, r1)
    U, _s, Vt = np.linalg.svd(np.column_stack([r0, r1, r2]))
    R = U @ Vt
    return float(math.degrees(math.acos(min(1.0, abs(R[2, 2])))))



def rectify(img, dict_name=DICT_NAME, ppmm=PX_PER_MM, layout=None, debug_dir=None):
    """Estágio 1: detecta a moldura ArUco da base, resolve a homografia imagem→mm
    e RETIFICA recortando o MIOLO BRANCO (onde está o objeto) para um canvas
    métrico de escala UNIFORME `ppmm` px/mm. Os marcadores e o anel-guia ficam de
    FORA do recorte → o segmentador vê só objeto sobre branco.

    A dimensão real do objeto sai daqui (px do canvas × 1/ppmm). `layout` é o layout
    do alvo (default = o padrão de target.py, que casa com a base.svg
    impressa nos defaults). Também estima a INCLINAÇÃO da foto vs o nadir e AVISA se
    passar de TILT_WARN_DEG (a paralaxe pela altura do objeto cresce com o ângulo).

    Devolve `(rectified, mm_per_px, mm_per_px, confidence)` (escala uniforme, X = Y);
    levanta `GridDetectionError` se faltarem marcadores p/ uma homografia confiável.
    """
    if layout is None:
        layout = CT.target_layout(dict_name=dict_name)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    corners, ids = detect_markers(gray, layout["dict"])
    img_pts, mm_pts = aruco_correspondences(corners, ids, layout)
    n = len(img_pts) // 4
    if n < MIN_MARKERS:
        raise GridDetectionError(
            f"only {n} ArUco markers detected (minimum {MIN_MARKERS}) — check the printed "
            f"base (base.svg), focus and lighting")
    H, _m = cv2.findHomography(img_pts, mm_pts, cv2.RANSAC, 3.0)   # imagem → mm
    if H is None:
        raise GridDetectionError("ArUco homography failed (degenerate markers)")

    # Aviso de inclinação (aproximado): longe do nadir = mais paralaxe pela altura.
    # Reusa o H imagem→mm já resolvido (invertido) em vez de um segundo RANSAC.
    try:
        tilt = estimate_tilt_deg(np.linalg.inv(H), gray.shape)
    except np.linalg.LinAlgError:
        tilt = float("nan")
    if not math.isnan(tilt) and tilt > TILT_WARN_DEG:
        diag.warn("photo_tilted",
                  f"Photo is ~{tilt:.0f}° off nadir (> {TILT_WARN_DEG:.0f}°): the part's "
                  f"height may inflate the outline — shoot from straight above.",
                  tilt_deg=round(tilt, 2), limit_deg=TILT_WARN_DEG)

    # Canvas = miolo branco do alvo a `ppmm` px/mm. Compõe mm→px(canvas) ∘ imagem→mm.
    x0, y0, x1, y1 = layout["inner_rect"]
    S = np.array([[ppmm, 0, -x0 * ppmm], [0, ppmm, -y0 * ppmm], [0, 0, 1]], np.float64)
    Hc = S @ H
    out_w = int(round((x1 - x0) * ppmm))
    out_h = int(round((y1 - y0) * ppmm))
    rect = cv2.warpPerspective(img, Hc, (out_w, out_h), flags=cv2.INTER_LINEAR,
                               borderValue=(255, 255, 255))
    mmpp = 1.0 / ppmm
    conf = n / len(layout["markers"])
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "01_rectified.png"), rect)
    return rect, mmpp, mmpp, conf
