# =============================================================================
# precision.py — a precisão que a própria foto dá, e a folga que sai dela
# -----------------------------------------------------------------------------
# A folga do pocket não é um número fixo: é o quanto a borda da peça pode estar FORA do
# contorno, pelo que a foto mostra (design.md §Precisão e folga). Quatro termos, por lado,
# somados em quadratura:
#   - borda: a borda da foto é uma rampa (peça → papel), não um degrau; o contorno corta no
#     meio dela, e a peça pode ir até onde a rampa cai a EDGE_LEVEL_OUT do contraste (a
#     mediana ao longo do contorno);
#   - quadro: o rms da elipse do anel-guia, a régua impressa mais perto da peça;
#   - escala: a incerteza da escala da folha × meio comprimento da peça;
#   - pixel: a quantização do canvas (mm/px ÷ √12).
# =============================================================================

import math

import cv2
import numpy as np

EDGE_LEVEL_OUT = 0.25     # nível da rampa até onde a peça pode ir (medidor de raios: as larguras
                          # saíram 0,06–0,07 mm/lado para dentro; a rampa 50 → 25 % mede 0,16)
EDGE_BAND_MM = 1.5        # meia largura do perfil normal à borda
EDGE_MIN_CONTRAST = 12.0  # peça × papel (distância Lab) para a rampa valer
EDGE_MIN_COVER = 0.2      # menos que isto da borda com contraste: sem medida da rampa
EDGE_FALLBACK_MM = 0.3    # borda sem contraste medido (creme no branco, traço a caneta fraco)
PRINTER_PCT = 0.3         # escala da impressora não medida (sem folha nem paquímetro): a do
                          # usuário mediu −0,27 a −0,52 %
SHEET_ONE_AXIS_PCT = 0.15  # um eixo só da folha: o outro é suposto igual
LIFT_PCT = 0.7            # sem o anel: a periferia engana os marcadores 0,5–0,9 % (9 fotos)


def edge_ramp(mask, dist, ppmm, level_out=EDGE_LEVEL_OUT, band_mm=EDGE_BAND_MM,
              min_contrast=EDGE_MIN_CONTRAST):
    """A rampa da borda: (largura mediana em mm do meio do contraste até `level_out`, para
    fora; fração da borda com contraste). Perfis normais ao contorno da máscara em `dist`
    (distância ao papel); peça = mediana da metade de dentro mais funda, papel = a de fora."""
    if mask is None or dist is None or not np.any(mask):
        return None, 0.0
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cs, key=cv2.contourArea)[:, 0, :].astype(np.float32)
    if len(c) < 20:
        return None, 0.0
    k = max(2, int(round(0.5 * ppmm)))
    t = np.roll(c, -k, 0) - np.roll(c, k, 0)
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-6)
    nrm = np.stack([t[:, 1], -t[:, 0]], 1)
    h, w = mask.shape
    probe = np.round(c + nrm * 2.0).astype(int)
    if (mask[np.clip(probe[:, 1], 0, h - 1), np.clip(probe[:, 0], 0, w - 1)] > 0).mean() > 0.5:
        nrm = -nrm                                   # a normal aponta para fora
    step = 0.25
    B = band_mm * ppmm
    s = np.arange(-B, B + 1e-6, step, dtype=np.float32)
    X = (c[:, 0:1] + nrm[:, 0:1] * s[None, :]).astype(np.float32)
    Y = (c[:, 1:2] + nrm[:, 1:2] * s[None, :]).astype(np.float32)
    prof = cv2.remap(np.asarray(dist, np.float32), X, Y, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)
    din = np.median(prof[:, s <= -B / 2], 1)
    dout = np.median(prof[:, s >= B / 2], 1)
    ok = din - dout >= min_contrast
    if ok.mean() < EDGE_MIN_COVER:
        return None, float(ok.mean())
    fr = (prof[ok] - dout[ok, None]) / (din[ok] - dout[ok])[:, None]

    def last_above(lv):                              # de dentro para fora: o último ≥ lv
        above = fr >= lv
        j = np.where(above.any(1), len(s) - 1 - np.argmax(above[:, ::-1], 1), -1)
        jj = np.clip(j, 0, len(s) - 2)
        r = np.arange(len(fr))
        a0, a1 = fr[r, jj] - lv, fr[r, jj + 1] - lv
        pos = s[jj] + np.where(a0 != a1, a0 / np.where(a0 != a1, a0 - a1, 1.0), 0.5) * step
        return np.where((j >= 0) & (j < len(s) - 1), pos, np.nan)

    width = (last_above(level_out) - last_above(0.5)) / ppmm
    width = width[np.isfinite(width)]
    if len(width) == 0:
        return None, float(ok.mean())
    return float(max(np.median(width), 0.0)), float(ok.mean())


def scale_pct(base_refs, base_span_mm):
    """Incerteza da escala (%) que a foto deixa: a impressora (paquímetro > as duas bordas da
    folha, pelo desacordo entre elas > uma borda > nada) e a periferia (sem o anel)."""
    if base_span_mm:
        printer = 0.0
    else:
        sheet = (base_refs or {}).get("sheet") or {}
        if "x_pct" in sheet and "y_pct" in sheet:
            printer = abs(sheet["x_pct"] - sheet["y_pct"]) / 2.0
        elif sheet:
            printer = SHEET_ONE_AXIS_PCT
        else:
            printer = PRINTER_PCT
    lift = 0.0 if (base_refs or {}).get("ring") else LIFT_PCT
    return math.hypot(printer, lift)


def estimate(mask, dist, mmpp, base_refs=None, base_span_mm=0.0):
    """A precisão por lado (mm) e os termos dela; `clearance_mm` = a folga (arredondada para
    cima a 0,01 mm). `mask` = a segmentação antes da paralaxe (a borda que a foto mostra)."""
    ppmm = 1.0 / mmpp
    edge, cover = edge_ramp(mask, dist, ppmm)
    if edge is None:
        edge = EDGE_FALLBACK_MM
    ring = (base_refs or {}).get("ring") or {}
    frame = float(ring.get("rms_mm") or 0.0)
    half = 0.0
    if mask is not None and np.any(mask):
        pts = cv2.findNonZero(mask)
        (_, _), (w, h), _ = cv2.minAreaRect(pts)
        half = max(w, h) * mmpp / 2.0
    s_pct = scale_pct(base_refs, base_span_mm)
    scale = s_pct / 100.0 * half
    pixel = mmpp / math.sqrt(12.0)
    total = math.sqrt(edge ** 2 + frame ** 2 + scale ** 2 + pixel ** 2)
    return {"clearance_mm": math.ceil(total * 100.0 - 1e-6) / 100.0,
            "edge_mm": round(edge, 3), "edge_cover": round(cover, 3),
            "frame_mm": round(frame, 3), "scale_pct": round(s_pct, 3),
            "scale_mm": round(scale, 3), "pixel_mm": round(pixel, 3)}
