#!/usr/bin/env python3
# =============================================================================
# geom.py — camada PURA de geometria do PtoO (polígono · escala · Bézier)
# -----------------------------------------------------------------------------
# Só a matemática que NÃO depende de OpenCV nem toca disco — polígonos em mm
# (área/orientação/bbox, Douglas-Peucker, low-pass, reamostragem, raio de canto),
# escala/homografia e Béziers cúbicas. Depende apenas de `math` + `numpy`.
#
# Camada: é a base do pacote — nada aqui importa outro módulo de `ptoo`, para
# que fit/, editcore e svg possam depender dela sem ciclo.
#
# Unidades: SEMPRE mm. `pts` = list[(x,y)] ou ndarray Nx2. Bézier = (p0,c1,c2,p3).
# =============================================================================

import math

import numpy as np


ANCHOR_HANDLE_CAP = 0.40   # teto do comprimento de cada handle = fração da corda do trecho. Acima
                           # da "regra de 1/3" (0.333), folgado p/ não engessar a curvatura útil,
                           # mas abaixo do ponto onde um handle longo demais faz a cúbica laçar
                           # sozinha (auto-cruzamento). Ver _cap_handles / _one_cubic_contained.


# =============================================================================
# FUNÇÕES PURAS DE POLÍGONO  (pts = list[(x,y)] ou ndarray Nx2, em mm)
# =============================================================================
def _xy(pts):
    """Normaliza para lista de tuplas float."""
    return [(float(p[0]), float(p[1])) for p in pts]


def signed_area(pts):
    """Área com sinal (shoelace): >0 = CCW (eixo Y para cima)."""
    p = _xy(pts)
    n = len(p)
    a = 0.0
    for i in range(n):
        x0, y0 = p[i]
        x1, y1 = p[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return a / 2.0


def polygon_area(pts):
    return abs(signed_area(pts))


def ensure_ccw(pts):
    p = _xy(pts)
    return p if signed_area(p) >= 0 else list(reversed(p))


def bbox(pts):
    p = _xy(pts)
    xs = [q[0] for q in p]
    ys = [q[1] for q in p]
    return (min(xs), min(ys), max(xs), max(ys))


def size(pts):
    min_x, min_y, max_x, max_y = bbox(pts)
    return (max_x - min_x, max_y - min_y)


def is_closed(pts, tol=1e-6):
    p = _xy(pts)
    if len(p) < 2:
        return False
    return abs(p[0][0] - p[-1][0]) < tol and abs(p[0][1] - p[-1][1]) < tol


def dedup_closing_point(pts, tol=1e-6):
    p = _xy(pts)
    return p[:-1] if (len(p) >= 2 and is_closed(p, tol)) else p


def _dist_point_seg(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    dd = dx * dx + dy * dy
    if dd == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / dd
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


def douglas_peucker(pts, eps):
    """Ramer–Douglas–Peucker numa polilinha ABERTA (mantém extremos)."""
    p = _xy(pts)
    if len(p) < 3:
        return p
    dmax, idx = 0.0, 0
    for i in range(1, len(p) - 1):
        d = _dist_point_seg(p[i], p[0], p[-1])
        if d > dmax:
            dmax, idx = d, i
    if dmax > eps:
        left = douglas_peucker(p[:idx + 1], eps)
        right = douglas_peucker(p[idx:], eps)
        return left[:-1] + right
    return [p[0], p[-1]]


def _circumradius(a, b, c):
    """Raio do círculo por 3 pontos; colineares → inf."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    la = math.hypot(bx - cx, by - cy)
    lb = math.hypot(ax - cx, ay - cy)
    lc = math.hypot(ax - bx, ay - by)
    area2 = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))
    if area2 < 1e-12:
        return float("inf")
    return (la * lb * lc) / (2.0 * area2)


def lowpass_closed(pts, win_mm, step=0.15):
    """Low-pass de um contorno fechado: reamostra uniforme e convolui x(s)/y(s)
    com janela de Hann (circular) de largura ~win_mm. Remove ripple de
    rasterização (sub-mm) preservando a curvatura macro."""
    rp = resample_uniform(pts, step, closed=True)
    n = len(rp)
    if n < 5 or win_mm <= step:
        return rp
    half = max(1, int(round((win_mm / step) / 2.0)))
    w = np.hanning(2 * half + 1)
    w = w / w.sum()
    xs = np.array([p[0] for p in rp])
    ys = np.array([p[1] for p in rp])
    xe = np.concatenate([xs[-half:], xs, xs[:half]])   # padding circular
    ye = np.concatenate([ys[-half:], ys, ys[:half]])
    xf = np.convolve(xe, w, mode="same")[half:half + n]
    yf = np.convolve(ye, w, mode="same")[half:half + n]
    return list(zip(xf.tolist(), yf.tolist()))


def _perimeter(pts, closed=True):
    p = _xy(pts)
    n = len(p)
    rng = range(n) if closed else range(n - 1)
    return sum(math.hypot(p[(i + 1) % n][0] - p[i][0], p[(i + 1) % n][1] - p[i][1]) for i in rng)


def resample_uniform(pts, step, closed=True):
    """Reamostra a poligonal em passos ~iguais de comprimento `step`."""
    p = _xy(pts)
    if len(p) < 2 or step <= 0:
        return p
    pts_loop = p + [p[0]] if closed else p
    out = [pts_loop[0]]
    acc = 0.0
    for i in range(len(pts_loop) - 1):
        a = pts_loop[i]
        b = pts_loop[i + 1]
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg == 0:
            continue
        while acc + seg >= step:
            t = (step - acc) / seg
            nx = a[0] + t * (b[0] - a[0])
            ny = a[1] + t * (b[1] - a[1])
            out.append((nx, ny))
            a = (nx, ny)
            seg = math.hypot(b[0] - a[0], b[1] - a[1])
            acc = 0.0
        acc += seg
    if closed and len(out) > 1:
        # remove ponto final coincidente com o inicial
        if math.hypot(out[-1][0] - out[0][0], out[-1][1] - out[0][1]) < step * 0.5:
            out.pop()
    return out


def min_corner_radius(pts, closed=True, sample_step=0.2, window=0.8):
    """Menor raio de curvatura ao longo do contorno, robusto e sem viés.

    Reamostra a passos uniformes (`sample_step` mm) e mede o circunraio com
    vizinhos afastados ~`window` mm (não os imediatos): 3 pontos sobre um arco de
    raio R dão circunraio R exato, mas o afastamento `window` evita o viés de
    subestimação do estimador de 3 pontos vizinhos sobre um contorno discretizado.
    """
    rp = resample_uniform(pts, sample_step, closed=closed)
    n = len(rp)
    if n < 5:
        return float("inf")
    k = max(1, int(round(window / (2.0 * sample_step))))
    best = float("inf")
    rng = range(n) if closed else range(k, n - k)
    for i in rng:
        a = rp[(i - k) % n]
        b = rp[i]
        c = rp[(i + k) % n]
        r = _circumradius(a, b, c)
        if r < best:
            best = r
    return best

# =============================================================================
# ESCALA (px ↔ mm) e aplicação de homografia
# =============================================================================
def px_per_mm(spacing_px, mm):
    """Utilitário de escala: px por mm dado um comprimento de `mm` em `spacing_px`."""
    return spacing_px / mm


def mm_per_px(spacing_px, mm):
    return mm / spacing_px


def apply_homography(H, pts):
    H = np.asarray(H, np.float64)
    out = []
    for x, y in _xy(pts):
        v = H @ np.array([x, y, 1.0])
        out.append((v[0] / v[2], v[1] / v[2]))
    return out


# =============================================================================
# AJUSTE DE BÉZIERS CÚBICAS (Schneider) — polyline → poucas curvas suaves
# -----------------------------------------------------------------------------
# Substitui o polyline denso/facetado por curvas de Bézier cúbicas com poucos
# nós, que PASSAM PELA MÉDIA do traço (mínimos quadrados): remove o serrilhado
# residual (menos inflexões de curvatura) e economiza pontos. É a matemática do
# "Simplify" do Inkscape — o que o usuário aplicou à mão nas curvas da lâmina.
# Cada Bézier = (p0, c1, c2, p3) em mm.
# =============================================================================
def _bernstein3(t):
    u = 1.0 - t
    return (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)


def bezier_point(bez, t):
    b0, b1, b2, b3 = bez
    c0, c1, c2, c3 = _bernstein3(t)
    return (c0 * b0[0] + c1 * b1[0] + c2 * b2[0] + c3 * b3[0],
            c0 * b0[1] + c1 * b1[1] + c2 * b2[1] + c3 * b3[1])


def _segments_cross(p1, p2, p3, p4):
    """True se os segmentos abertos p1p2 e p3p4 se cruzam ESTRITAMENTE (sem contar
    toque nas pontas) — usado p/ detectar auto-sobreposição de polilinhas/cúbicas."""
    d = (p2[0] - p1[0]) * (p4[1] - p3[1]) - (p2[1] - p1[1]) * (p4[0] - p3[0])
    if abs(d) < 1e-12:
        return False
    t = ((p3[0] - p1[0]) * (p4[1] - p3[1]) - (p3[1] - p1[1]) * (p4[0] - p3[0])) / d
    u = ((p3[0] - p1[0]) * (p2[1] - p1[1]) - (p3[1] - p1[1]) * (p2[0] - p1[0])) / d
    return 1e-6 < t < 1 - 1e-6 and 1e-6 < u < 1 - 1e-6


def _cubic_is_simple(bez, nsamp=16):
    """True se a cúbica NÃO se auto-cruza (sem laço/cusp) em t∈(0,1). Amostra a curva e
    testa cruzamento de cordas não adjacentes — handles longos demais (estufamento p/
    conter) ou tangentes que discordam da corda criam um laço; aqui ele é rejeitado.
    O par de pontas compartilhadas (1ª×última corda) é ignorado: tocam-se só nos nós."""
    pts = [bezier_point(bez, k / nsamp) for k in range(nsamp + 1)]
    for i in range(len(pts) - 1):
        for j in range(i + 2, len(pts) - 1):
            if i == 0 and j == len(pts) - 2:
                continue
            if _segments_cross(pts[i], pts[i + 1], pts[j], pts[j + 1]):
                return False
    return True


def _shrink_handles(bez, factor):
    """Puxa os DOIS handles em direção à corda (alpha·factor), mantendo a DIREÇÃO das
    tangentes (preserva G1) — só encurta, então a curva anda p/ DENTRO, nunca expõe a
    peça. `factor=1` é a cúbica original; `factor→0` tende à reta da corda."""
    p0, c1, c2, p3 = bez
    return (p0,
            (p0[0] + (c1[0] - p0[0]) * factor, p0[1] + (c1[1] - p0[1]) * factor),
            (p3[0] + (c2[0] - p3[0]) * factor, p3[1] + (c2[1] - p3[1]) * factor),
            p3)


def _cap_handles(bez, cap=None):
    """Limita o comprimento de cada handle a `cap`·corda (regra de 1/3 folgada): um handle
    longo demais p/ a corda já produz laço antes mesmo do estufamento. Só ENCURTA handles
    que excedem o teto, mantendo a direção das tangentes (G1)."""
    cap = ANCHOR_HANDLE_CAP if cap is None else cap
    p0, c1, c2, p3 = bez
    L = math.hypot(p3[0] - p0[0], p3[1] - p0[1])
    if L < 1e-9:
        return bez

    def clamp(anchor, ctrl):
        vx, vy = ctrl[0] - anchor[0], ctrl[1] - anchor[1]
        d = math.hypot(vx, vy)
        if d > cap * L and d > 1e-9:
            s = cap * L / d
            return (anchor[0] + vx * s, anchor[1] + vy * s)
        return ctrl

    return (p0, clamp(p0, c1), clamp(p3, c2), p3)


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-12 else (0.0, 0.0)


def _chord_params(pts):
    """Parametrização por comprimento de corda, normalizada em [0,1]."""
    d = [0.0]
    for i in range(1, len(pts)):
        d.append(d[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = d[-1] or 1.0
    return [x / total for x in d]


def _fit_one_cubic(pts, t, that1, that2):
    """Mínimos quadrados de UMA cúbica com tangentes fixas nas pontas (Schneider)."""
    p0, p3 = pts[0], pts[-1]
    c00 = c01 = c11 = x0 = x1 = 0.0
    for i in range(len(pts)):
        b0, b1, b2, b3 = _bernstein3(t[i])
        a1 = (that1[0] * b1, that1[1] * b1)
        a2 = (that2[0] * b2, that2[1] * b2)
        c00 += a1[0] * a1[0] + a1[1] * a1[1]
        c01 += a1[0] * a2[0] + a1[1] * a2[1]
        c11 += a2[0] * a2[0] + a2[1] * a2[1]
        tmp = (pts[i][0] - (p0[0] * (b0 + b1) + p3[0] * (b2 + b3)),
               pts[i][1] - (p0[1] * (b0 + b1) + p3[1] * (b2 + b3)))
        x0 += a1[0] * tmp[0] + a1[1] * tmp[1]
        x1 += a2[0] * tmp[0] + a2[1] * tmp[1]
    det = c00 * c11 - c01 * c01
    seg = math.hypot(p3[0] - p0[0], p3[1] - p0[1])
    if abs(det) < 1e-12:
        alpha1 = alpha2 = seg / 3.0
    else:
        alpha1 = (x0 * c11 - c01 * x1) / det
        alpha2 = (c00 * x1 - x0 * c01) / det
    if alpha1 < 1e-6 or alpha2 < 1e-6:
        alpha1 = alpha2 = seg / 3.0
    return (p0,
            (p0[0] + that1[0] * alpha1, p0[1] + that1[1] * alpha1),
            (p3[0] + that2[0] * alpha2, p3[1] + that2[1] * alpha2),
            p3)


def flatten_beziers(cubics, seg=16):
    """Achata uma lista de cúbicas numa polilinha fechada (p/ métricas/checagem)."""
    out = []
    for bez in cubics:
        for i in range(seg):
            out.append(bezier_point(bez, i / seg))
    return out
