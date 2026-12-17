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

from ptoo import baseref as BR
from ptoo import diag
from ptoo import target as CT
from ptoo.imageio import write_image

PX_PER_MM = 8.0            # resolução do canvas métrico retificado (px/mm)
DICT_NAME = "DICT_4X4_50"  # dicionário ArUco da base; DEVE casar com a impressa
MIN_MARKERS = 8            # mínimo de marcadores detectados p/ homografia confiável
TILT_WARN_DEG = 5.0        # avisa se a câmera passou disto do nadir (paralaxe cresce)
BASE_REFS = ("auto", "off")  # F8.7: a folha A4 e o anel-guia corrigem a escala (auto) ou não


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


# F8.3: a focal em px vem da focal equivalente 35 mm do EXIF. Convenção: sensor 4:3 (o de
# quase todo celular), cujo lado maior ocupa os 36 × 24 mm do quadro cheio pela diagonal
# (43,27 mm) — no Galaxy M54 dá 2658 px em 4000, contra 2635 pelos 5,06 mm / 1,92 µm do
# sensor. Sem EXIF, ou com a foto recortada, o chute de sempre: 1,2 × o lado maior.
FULL_FRAME_DIAG_MM = math.hypot(36.0, 24.0)
FOCAL_GUESS = 1.2
BASE_SPAN_MARKERS = 5        # o vão do paquímetro: 5 marcadores da fileira de cima
BASE_SPAN_TOL = 0.10         # mais que ±10 % do nominal é engano de medida, não impressora


def base_span_nominal(layout):
    """O vão nominal (mm) que o usuário mede na base impressa: da borda de fora do 1º ao 5º
    marcador da fileira de cima (120,4 mm na base padrão) — cabe num paquímetro de 150 mm."""
    y_top = min(m.y for m in layout["markers"])
    row = sorted((m for m in layout["markers"] if m.y == y_top), key=lambda m: m.x)
    first, last = row[0], row[BASE_SPAN_MARKERS - 1]
    return last.x + last.size - first.x


def base_scale(layout, base_span_mm):
    """Escala da folha impressa (real / nominal) pelo vão medido; 0 = confiar na impressão."""
    if not base_span_mm:
        return 1.0
    nominal = base_span_nominal(layout)
    s = base_span_mm / nominal
    if abs(s - 1.0) > BASE_SPAN_TOL:
        raise ValueError(f"base_span_mm = {base_span_mm:g} is too far from the nominal "
                         f"{nominal:g} mm: measure the outer edges of the first "
                         f"{BASE_SPAN_MARKERS} markers of the top row")
    return s


def focal_px(image_shape, camera):
    """(focal em px, origem): 'exif' quando o arquivo tem o tamanho do quadro da câmera (em
    pé ou deitado), 'guess' sem EXIF ou com a foto recortada."""
    h, w = image_shape[:2]
    if camera and sorted(camera["frame_px"]) == sorted((w, h)):
        return camera["focal_35mm"] * max(w, h) * 1.25 / FULL_FRAME_DIAG_MM, "exif"
    return FOCAL_GUESS * max(w, h), "guess"


def camera_pose(img_pts, mm_pts, image_shape, camera=None):
    """Pose da câmera pelos cantos dos marcadores (mm REAIS da folha, Y para baixo): o centro
    óptico a `height_mm` do papel, sobre `nadir_mm` (mm da folha), inclinado `tilt_deg` do
    nadir. Perto do nadir a base sozinha não separa focal de altura — a focal vem do EXIF
    (`focal_from`); com o chute, a altura é só um palpite. None se o PnP falhar."""
    h, w = image_shape[:2]
    f, src = focal_px(image_shape, camera)
    K = np.array([[f, 0, w / 2.0], [0, f, h / 2.0], [0, 0, 1]], np.float64)
    obj = np.column_stack([mm_pts, np.zeros(len(mm_pts))]).astype(np.float64)
    # ITERATIVE (Levenberg–Marquardt): o IPPE errava 0,6–0,9° de inclinação e 3,6 mm de
    # nadir nas cenas sintéticas (reprojeção 1,5–1,9 px contra 0,6)
    ok, rv, tv = cv2.solvePnP(obj, np.asarray(img_pts, np.float64), K, None)
    if not ok:
        return None
    Rm, _ = cv2.Rodrigues(rv)
    C = (-Rm.T @ tv).ravel()
    return {"height_mm": float(abs(C[2])), "nadir_mm": [float(C[0]), float(C[1])],
            "tilt_deg": float(math.degrees(math.acos(min(1.0, abs(Rm[2, 2]))))),
            "focal_px": float(f), "focal_from": src}


def rectify_photo(img, dict_name=DICT_NAME, ppmm=PX_PER_MM, layout=None, debug_dir=None,
                  camera=None, base_span_mm=0.0, base_refs="auto"):
    """Estágio 1: detecta a moldura ArUco da base, resolve a homografia imagem→mm
    e RETIFICA recortando o MIOLO BRANCO (onde está o objeto) para um canvas
    métrico de escala UNIFORME `ppmm` px/mm. Os marcadores e o anel-guia ficam de
    FORA do recorte → o segmentador vê só objeto sobre branco.

    `base_span_mm` = o vão medido da base impressa (`base_span_nominal`; 0 = confiar na
    impressão): as posições dos marcadores viram s × o nominal, e o canvas cobre o miolo
    REAL (o referencial escala por s em torno da origem dele). `camera` = o EXIF
    (`imageio.read_camera`) para a pose (F8.3), que também dá o aviso de inclinação.

    `base_refs` (F8.7) = 'auto': sem `base_span_mm`, as bordas da folha A4 dão a escala da
    impressora por eixo; o anel-guia dá a escala local do miolo (`baseref`). 'off' = só os
    marcadores.

    Devolve {"rect", "mmpp", "confidence", "camera", "base_refs", "H", "origin_mm"} (`H` =
    foto → mm reais; o canvas começa em `origin_mm`): `camera` = a pose com
    `nadir_mm` no referencial da segmentação (mm, Y para cima), ou None; `base_refs` =
    {"sheet": {"x_pct", "y_pct"} | None, "ring": {"scale_pct", "rms_mm", "points"} | None}, ou
    None com 'off'. Levanta `GridDetectionError` se faltarem marcadores p/ uma homografia
    confiável."""
    if base_refs not in BASE_REFS:
        raise ValueError(f"base_refs must be one of {', '.join(BASE_REFS)} (got {base_refs!r})")
    if layout is None:
        layout = CT.target_layout(dict_name=dict_name)
    s = base_scale(layout, base_span_mm)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    corners, ids = detect_markers(gray, layout["dict"])
    img_pts, mm_pts = aruco_correspondences(corners, ids, layout)
    n = len(img_pts) // 4
    if n < MIN_MARKERS:
        raise GridDetectionError(
            f"only {n} ArUco markers detected (minimum {MIN_MARKERS}) — check the printed "
            f"base (base.svg), focus and lighting")
    H0, _m = cv2.findHomography(img_pts, mm_pts, cv2.RANSAC, 3.0)   # imagem → mm nominais
    if H0 is None:
        raise GridDetectionError("ArUco homography failed (degenerate markers)")
    # F8.7: escala da impressora (paquímetro > folha A4 > 100 %) e escala local do anel
    pxy, refs = (s, s), None
    if base_refs == "auto":
        sheet = None if base_span_mm else BR.sheet_scale(img, H0)
        if sheet:
            ax = sheet.get("x_pct", sheet.get("y_pct"))
            ay = sheet.get("y_pct", sheet.get("x_pct"))
            pxy = (1.0 + ax / 100.0, 1.0 + ay / 100.0)
        ring = BR.ring_fit(img, H0, layout["ring"]) if "ring" in layout else None
        refs = {"sheet": sheet,
                "ring": None if ring is None else {k: ring[k] for k in
                                                   ("scale_pct", "rms_mm", "points")}}
        A = BR.correction(pxy, ring)
    else:
        A = BR.correction(pxy, None)
    H = A @ H0                                                        # imagem → mm reais
    mm_pts = mm_pts * np.float32(pxy)

    x0, y0, x1, y1 = (layout["inner_rect"][0] * pxy[0], layout["inner_rect"][1] * pxy[1],
                      layout["inner_rect"][2] * pxy[0], layout["inner_rect"][3] * pxy[1])
    pose = camera_pose(img_pts, mm_pts, gray.shape, camera)
    if pose is not None:
        nx, ny = pose["nadir_mm"]                         # mm reais da folha → do anel
        q = A @ np.array([nx / pxy[0], ny / pxy[1], 1.0])
        cx, cy = q[0], q[1]
        pose["nadir_mm"] = [cx - x0, -(cy - y0)]          # → referencial da segmentação
        tilt = pose["tilt_deg"]
        if tilt > TILT_WARN_DEG:
            diag.warn("photo_tilted",
                      f"Photo is ~{tilt:.0f}° off nadir (> {TILT_WARN_DEG:.0f}°): the part's "
                      f"height may inflate the outline — shoot from straight above.",
                      tilt_deg=round(tilt, 2), limit_deg=TILT_WARN_DEG)

    # Canvas = miolo branco do alvo a `ppmm` px/mm. Compõe mm→px(canvas) ∘ imagem→mm.
    S = np.array([[ppmm, 0, -x0 * ppmm], [0, ppmm, -y0 * ppmm], [0, 0, 1]], np.float64)
    Hc = S @ H
    out_w = int(round((x1 - x0) * ppmm))
    out_h = int(round((y1 - y0) * ppmm))
    rect = cv2.warpPerspective(img, Hc, (out_w, out_h), flags=cv2.INTER_LINEAR,
                               borderValue=(255, 255, 255))
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        write_image(os.path.join(debug_dir, "01_rectified.png"), rect)
    return {"rect": rect, "mmpp": 1.0 / ppmm, "confidence": n / len(layout["markers"]),
            "camera": pose, "base_refs": refs, "H": H, "origin_mm": (x0, y0)}


def rectify(img, dict_name=DICT_NAME, ppmm=PX_PER_MM, layout=None, debug_dir=None):
    """`rectify_photo` sem câmera nem escala da base: `(rectified, mm_per_px, mm_per_px,
    confidence)` (escala uniforme, X = Y)."""
    r = rectify_photo(img, dict_name, ppmm, layout, debug_dir)
    return r["rect"], r["mmpp"], r["mmpp"], r["confidence"]
