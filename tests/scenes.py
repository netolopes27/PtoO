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
