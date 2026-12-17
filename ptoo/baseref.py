#!/usr/bin/env python3
# =============================================================================
# baseref.py — F8.7: a folha A4 e o anel-guia como réguas da foto
# -----------------------------------------------------------------------------
# A homografia dos marcadores (rectify) assume a base impressa a 100 % e plana.
# A foto do medidor de raios (paquímetro 93,10 mm) mostrou os dois enganos:
#
#   - a IMPRESSORA encolheu a base ~0,4 %: as bordas da folha (297 × 210, o
#     corte do papel) medidas nas unidades dos marcadores dão essa escala, por
#     eixo (`sheet_scale`);
#   - a periferia da folha LEVANTA (papel ondulado): os marcadores ficam mais
#     perto da câmera que o miolo e a peça sai ~0,7 % menor. O anel-guia, impresso
#     pela mesma impressora a poucos cm da peça, mede a escala LOCAL do miolo
#     (`ring_fit`): a elipse que ele faz na foto volta a ser o círculo impresso.
#
# `correction` compõe as duas numa afim no referencial dos marcadores (mm
# nominais), aplicada depois da homografia. Cada régua só entra quando a foto a
# mostra com folga (borda de contraste, anel quase inteiro e redondo); senão
# fica a dos marcadores. A medida do paquímetro (`base_span_mm`) manda na escala
# da impressora.
# =============================================================================

import cv2
import numpy as np

SHEET_A4 = (297.0, 210.0)       # o corte do papel: a régua da impressora (paisagem, como o layout)
SHEET_WIN_MM = 3.5              # a borda da folha é procurada até tanto da nominal
SHEET_STEP_MM = 1.0             # um perfil a cada tanto ao longo da borda
SHEET_SKIP_MM = 15.0            # os cantos levantam mais: ficam de fora
SHEET_MIN_CONTRAST = 12.0       # papel × mesa (L de 8 bits) abaixo disto: sem borda
SHEET_MIN_FRAC = 0.5            # fração dos perfis com borda para o lado valer
SHEET_MAX_IQR_MM = 0.6          # borda mais ondulada que isto (folha dobrada): não vale
SHEET_MAX_PCT = 1.5             # escala da impressora além disto: não é A4 (Carta, recorte)

RING_HALF_MM = 3.0              # o traço é procurado até tanto do raio nominal
RING_STEP_DEG = 0.25
RING_TICK_DEG = 4.0             # os ticks cardeais cruzam o anel: ficam de fora
RING_MIN_DEPTH = 5.0            # o traço cinza (L) tem de escurecer ao menos isto o papel
RING_MIN_FRAC = 0.4             # fração dos ângulos com traço achado
RING_MIN_OCTANTS = 7            # e espalhados: elipse de um arco só não é confiável
RING_MAX_RMS_MM = 0.12          # o anel achado tem de ser uma elipse limpa
RING_MAX_PCT = 3.0              # escala do miolo além disto: engano, não a folha


def _lightness(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2Lab)[..., 0].astype(np.float32)


def _to_img(Hinv, pts):
    return cv2.perspectiveTransform(np.asarray(pts, np.float64).reshape(-1, 1, 2),
                                    Hinv).reshape(-1, 2)


def _profiles(L, Hinv, P):
    """Amostra L nos pontos P (mm nominais, ... × 2); NaN onde cai fora da foto."""
    q = _to_img(Hinv, P.reshape(-1, 2)).reshape(P.shape)
    h, w = L.shape
    out = (q[..., 0] < 0) | (q[..., 1] < 0) | (q[..., 0] > w - 1) | (q[..., 1] > h - 1)
    prof = cv2.remap(L, q[..., 0].astype(np.float32), q[..., 1].astype(np.float32),
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    prof[out] = np.nan
    return prof


def sheet_scale(img, H, sheet=SHEET_A4):
    """A escala da impressora (real / nominal − 1, em %) por eixo, pelas bordas da folha medidas
    nas unidades dos marcadores (`H`: foto → mm nominais). Cada eixo precisa das duas bordas
    opostas; None no eixo que a foto não mostra. Devolve {"x_pct", "y_pct"} ou None."""
    L = _lightness(img)
    Hinv = np.linalg.inv(H)
    W, Hh = sheet
    ds = 0.03
    s = np.arange(-SHEET_WIN_MM - 3.0, SHEET_WIN_MM + 3.0 + 1e-9, ds)
    sides = {"top": ((0, 0), (W, 0), (0, -1)), "bottom": ((0, Hh), (W, Hh), (0, 1)),
             "left": ((0, 0), (0, Hh), (-1, 0)), "right": ((W, 0), (W, Hh), (1, 0))}
    off = {}
    for name, (a, b, nout) in sides.items():
        a, b, nout = np.array(a, float), np.array(b, float), np.array(nout, float)
        n = np.linalg.norm(b - a)
        t = np.arange(SHEET_SKIP_MM, n - SHEET_SKIP_MM + 1e-9, SHEET_STEP_MM)
        base = a[None] + t[:, None] * (b - a)[None] / n
        prof = _profiles(L, Hinv, base[:, None, :] + s[None, :, None] * nout[None, None, :])
        got = []
        for p in prof:
            bad = np.nonzero(np.isnan(p))[0]       # a foto pode acabar logo depois da borda
            end = int(bad[0]) if len(bad) else len(p)
            if end < len(p) // 2 + 2 or (bad < len(p) // 2).any():
                continue
            p = p.copy()
            p[end:] = p[end - 1]
            p = cv2.GaussianBlur(p.reshape(1, -1), (0, 0), sigmaX=2.0).ravel()
            g = np.abs(np.diff(p))
            g[np.abs(s[:-1]) > SHEET_WIN_MM] = 0
            g[end - 4:] = 0
            j = int(np.argmax(g))
            sj = s[j]
            pin = p[(s > sj - 3.0) & (s < sj - 1.0)]
            pout = p[(s > sj + 1.0) & (s < sj + 3.0) & (np.arange(len(s)) < end)]
            if len(pin) < 5 or len(pout) < 5:
                continue
            hi, lo = float(np.median(pin)), float(np.median(pout))
            if abs(hi - lo) < SHEET_MIN_CONTRAST:
                continue
            d = p - 0.5 * (hi + lo)
            cr = np.nonzero((np.sign(d[:-1]) != np.sign(d[1:])) & (np.abs(s[:-1] - sj) < 1.0))[0]
            if len(cr) == 0:
                continue
            k = cr[np.argmin(np.abs(s[cr] - sj))]
            got.append(s[k] + d[k] / (d[k] - d[k + 1]) * ds)
        if len(got) >= SHEET_MIN_FRAC * len(t):
            q1, q3 = np.percentile(got, [25, 75])
            if q3 - q1 <= SHEET_MAX_IQR_MM:
                off[name] = float(np.median(got))
    res = {}
    for key, (s1, s2, size) in (("x_pct", ("left", "right", W)), ("y_pct", ("top", "bottom", Hh))):
        if s1 in off and s2 in off:
            pct = 100.0 * (size / (size + off[s1] + off[s2]) - 1.0)
            if abs(pct) <= SHEET_MAX_PCT:
                res[key] = pct
    return res or None


def ellipse_to_circle(pts):
    """A cônica (elipse) pelos pontos e a matriz SIMÉTRICA S (sem giro) com |S (p − c)| = 1 na
    elipse: devolve (S, c)."""
    pts = np.asarray(pts, np.float64)
    m = pts.mean(0)
    q = pts - m
    A = np.c_[q[:, 0] ** 2, q[:, 0] * q[:, 1], q[:, 1] ** 2, q[:, 0], q[:, 1]]
    co = np.linalg.lstsq(A, np.ones(len(q)), rcond=None)[0]
    M = np.array([[co[0], co[1] / 2], [co[1] / 2, co[2]]])
    x0 = -0.5 * np.linalg.solve(M, co[3:])
    k = 1.0 + x0 @ M @ x0
    w, v = np.linalg.eigh(M / k)
    if (w <= 0).any():
        raise np.linalg.LinAlgError("not an ellipse")
    return v @ np.diag(np.sqrt(w)) @ v.T, x0 + m


def ring_fit(img, H, ring):
    """O anel-guia na foto, nas unidades dos marcadores: {"S", "c", "rms_mm", "scale_pct",
    "points"} (S, c de `ellipse_to_circle`, já em unidades do raio nominal), ou None quando a
    foto não o mostra com folga (peça por cima, base sem anel, desfoque)."""
    L = _lightness(img)
    Hinv = np.linalg.inv(H)
    c0 = np.array([ring["cx"], ring["cy"]], float)
    r0 = float(ring["r"])
    th = np.radians(np.arange(0.0, 360.0, RING_STEP_DEG))
    ds = 0.02
    s = np.arange(r0 - RING_HALF_MM, r0 + RING_HALF_MM + 1e-9, ds)
    P = c0 + s[None, :, None] * np.stack([np.cos(th), np.sin(th)], 1)[:, None, :]
    prof = _profiles(L, Hinv, P)
    deg = np.degrees(th)
    tick = np.min(np.abs((deg[:, None] - [0, 90, 180, 270] + 180) % 360 - 180), 1) < RING_TICK_DEG
    edge = int(round(0.8 / ds))                         # o papel: a 0,8 mm das pontas do perfil
    rad = np.full(len(th), np.nan)
    for i, p in enumerate(prof):
        if tick[i] or np.isnan(p).any():
            continue
        p = cv2.GaussianBlur(p.reshape(1, -1), (0, 0), sigmaX=3.0).ravel()
        j = int(np.argmin(p))
        if j < edge or j > len(s) - 1 - edge:
            continue
        left, right = float(np.median(p[:edge])), float(np.median(p[-edge:]))
        depth = min(left, right) - p[j]
        if depth < RING_MIN_DEPTH or abs(left - right) > depth:   # degrau (peça), não traço
            continue
        a, b, cc = p[j - 1], p[j], p[j + 1]
        den = a - 2 * b + cc
        if den <= 0:
            continue
        rad[i] = s[j] + 0.5 * (a - cc) / den * ds
    ok = np.isfinite(rad)
    if ok.sum() < RING_MIN_FRAC * len(th):
        return None
    if len(np.unique((deg[ok] // 45).astype(int))) < RING_MIN_OCTANTS:
        return None
    pts = c0 + rad[ok, None] * np.c_[np.cos(th[ok]), np.sin(th[ok])]
    try:
        for _ in range(3):                                # fora: o que a peça tocou
            S, c = ellipse_to_circle(pts)
            res = r0 * (np.linalg.norm((pts - c) @ S.T, axis=1) - 1.0)
            mad = 1.4826 * np.median(np.abs(res - np.median(res)))
            keep = np.abs(res) <= max(3.0 * mad, 0.1)
            if keep.all():
                break
            pts = pts[keep]
        S, c = ellipse_to_circle(pts)
    except np.linalg.LinAlgError:
        return None
    if len(pts) < RING_MIN_FRAC * len(th):
        return None
    res = r0 * (np.linalg.norm((pts - c) @ S.T, axis=1) - 1.0)
    rms = float(np.sqrt(np.mean(res ** 2)))
    axes = 1.0 / np.linalg.eigvalsh(S)                    # semi-eixos medidos (mm nominais)
    pct = sorted(float(100.0 * (a / r0 - 1.0)) for a in axes)
    if rms > RING_MAX_RMS_MM or max(abs(v) for v in pct) > RING_MAX_PCT:
        return None
    return {"S": S * r0, "c": c, "rms_mm": rms, "scale_pct": pct, "points": int(len(pts))}


def correction(print_xy, ring):
    """A afim 3×3 (mm nominais dos marcadores → mm reais): a escala da impressora `print_xy`
    (real / nominal por eixo) e, com `ring` (`ring_fit`), a escala local do miolo — a elipse do
    anel vira o círculo impresso (`print_xy` × o raio nominal) com o centro no lugar."""
    P = np.diag([float(print_xy[0]), float(print_xy[1])])
    A = np.eye(3)
    if ring is None:
        A[:2, :2] = P
        return A
    c = np.asarray(ring["c"], float)
    lin = P @ ring["S"]                 # S leva a elipse ao círculo do raio nominal (≈ identidade)
    A[:2, :2] = lin
    A[:2, 2] = P @ c - lin @ c
    return A
