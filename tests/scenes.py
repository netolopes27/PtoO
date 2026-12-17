# =============================================================================
# scenes.py — cenas sintéticas da base ArUco para os testes (copiadas da v1)
# -----------------------------------------------------------------------------
# Renderiza uma "foto" da base (marcadores ArUco nas posições nominais) com um
# objeto escuro de tamanho CONHECIDO no centro, opcionalmente sob perspectiva.
# =============================================================================

import cv2
import numpy as np


def aruco_scene(layout, ppmm_img=6.0, warp=0.0, obj_mm=(40.0, 30.0)):
    W, H = layout["page"]
    iw, ih = int(round(W * ppmm_img)), int(round(H * ppmm_img))
    img = np.full((ih, iw, 3), 255, np.uint8)
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, layout["dict"]))
    for mk in layout["markers"]:
        side = int(round(mk.size * ppmm_img))
        tile = cv2.aruco.generateImageMarker(dic, mk.id, side)
        tile = cv2.cvtColor(tile, cv2.COLOR_GRAY2BGR)
        x = int(round(mk.x * ppmm_img))
        y = int(round(mk.y * ppmm_img))
        img[y:y + side, x:x + side] = tile[:ih - y, :iw - x]
    # Objeto escuro centrado no miolo (cor saturada p/ exercitar a segmentação).
    x0, y0, x1, y1 = layout["inner_rect"]
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    ow, oh = obj_mm
    p0 = (int(round((cx - ow / 2) * ppmm_img)), int(round((cy - oh / 2) * ppmm_img)))
    p1 = (int(round((cx + ow / 2) * ppmm_img)), int(round((cy + oh / 2) * ppmm_img)))
    cv2.rectangle(img, p0, p1, (30, 60, 200), -1)   # BGR: laranja/vermelho saturado
    if warp:
        d = warp * iw
        src = np.float32([[0, 0], [iw, 0], [iw, ih], [0, ih]])
        dst = np.float32([[d, 1.4 * d], [iw - 0.5 * d, 0.3 * d],
                          [iw - 0.2 * d, ih - 1.1 * d], [0.6 * d, ih - 0.2 * d]])
        Hm = cv2.getPerspectiveTransform(src, dst)
        img = cv2.warpPerspective(img, Hm, (iw, ih), borderValue=(255, 255, 255))
    return img


def page_image(layout, ppmm, print_scale=1.0, obj_mm=(40.0, 30.0), ring=False, center_scale=1.0):
    """A folha da base vista de frente a `ppmm` px/mm (mm REAIS): os marcadores impressos em
    `print_scale` × o nominal (a impressora que encolhe ou estica a folha; um par (x, y) =
    escala por eixo) e o objeto escuro com o tamanho real `obj_mm`, centrado no miolo nominal
    × `print_scale`. `ring` desenha o anel-guia (cinza fino, como o base.svg). `center_scale`
    encolhe o miolo em volta do centro (anel e objeto) como a foto de uma folha cuja periferia
    levantou: os marcadores ficam mais perto da câmera que o miolo."""
    sx, sy = (print_scale, print_scale) if np.isscalar(print_scale) else print_scale
    W, H = layout["page"]
    iw, ih = int(round(W * ppmm)), int(round(H * ppmm))
    img = np.full((ih, iw, 3), 255, np.uint8)
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, layout["dict"]))
    for mk in layout["markers"]:
        sw, sh = int(round(mk.size * sx * ppmm)), int(round(mk.size * sy * ppmm))
        tile = cv2.aruco.generateImageMarker(dic, mk.id, max(sw, sh))
        tile = cv2.cvtColor(cv2.resize(tile, (sw, sh), interpolation=cv2.INTER_NEAREST),
                            cv2.COLOR_GRAY2BGR)
        x, y = int(round(mk.x * sx * ppmm)), int(round(mk.y * sy * ppmm))
        img[y:y + sh, x:x + sw] = tile[:ih - y, :iw - x]
    x0, y0, x1, y1 = layout["inner_rect"]
    cx, cy = (x0 + x1) / 2.0 * sx, (y0 + y1) / 2.0 * sy
    if ring:
        rg = layout["ring"]; k = center_scale; sub = 16
        cv2.ellipse(img, (int(round(cx * ppmm * sub)), int(round(cy * ppmm * sub))),
                    (int(round(rg["r"] * sx * k * ppmm * sub)), int(round(rg["r"] * sy * k * ppmm * sub))),
                    0, 0, 360, (204, 204, 204), max(1, int(round(rg["stroke"] * ppmm))),
                    cv2.LINE_AA, shift=4)
    ow, oh = obj_mm[0] * center_scale, obj_mm[1] * center_scale
    cv2.rectangle(img, (int(round((cx - ow / 2) * ppmm)), int(round((cy - oh / 2) * ppmm))),
                  (int(round((cx + ow / 2) * ppmm)) - 1, int(round((cy + oh / 2) * ppmm)) - 1),
                  (30, 60, 200), -1)
    return img


def camera_scene(layout, f_px, height_mm, nadir_mm, tilt_deg=0.0, size=(2400, 1800),
                 print_scale=1.0, ppmm_page=8.0, table=(120, 120, 120), **page_kw):
    """A foto que uma câmera pinhole tiraria da folha: focal `f_px`, centro óptico a
    `height_mm` acima do papel, sobre o ponto `nadir_mm` (mm da folha, Y para baixo), eixo
    inclinado `tilt_deg` em torno do eixo X da folha, ponto principal no centro da imagem."""
    page = page_image(layout, ppmm_page, print_scale, **page_kw)
    w, h = size
    K = np.array([[f_px, 0, w / 2.0], [0, f_px, h / 2.0], [0, 0, 1]])
    a = np.radians(tilt_deg)
    R = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    C = np.array([nadir_mm[0], nadir_mm[1], -height_mm])      # Z do mundo entra no papel
    t = -R @ C
    H_mm = K @ np.column_stack([R[:, 0], R[:, 1], t])           # mm da folha → px da foto
    S = np.diag([1.0 / ppmm_page, 1.0 / ppmm_page, 1.0])        # px da folha → mm
    return cv2.warpPerspective(page, H_mm @ S, (w, h), flags=cv2.INTER_AREA,
                               borderValue=table)
