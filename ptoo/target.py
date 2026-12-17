#!/usr/bin/env python3
# =============================================================================
# target.py — layout do alvo de calibração (base impressa)
# -----------------------------------------------------------------------------
# Cópia do calibration_target.py da v1 (F0.5). Define a GEOMETRIA do alvo
# "moldura ArUco + centro branco": uma faixa de marcadores ArUco ao redor da
# borda de uma folha A4, com miolo branco liso onde o objeto é apoiado.
#
# Este módulo é PURO (sem OpenCV): só descreve onde cada marcador fica, em mm.
# É a ÚNICA fonte da verdade do layout — o renderizador (target_svg.py) e o
# detector (rectify.py, F1.2) importam daqui, garantindo que "o que é impresso
# == o que o detector assume". Mudar o layout invalida as bases já impressas.
#
# Diferença para a v1: as mensagens de erro saem em inglês (D3).
#
# Convenção de coordenadas: mm, origem no canto superior-esquerdo da folha,
# eixo Y para BAIXO (igual SVG e imagem). Cantos de marcador na ordem do
# OpenCV ArUco: top-left, top-right, bottom-right, bottom-left (horário).
# =============================================================================

from dataclasses import dataclass


def fmt_mm(v):
    """Formata um número (mm) para SVG: 4 casas, sem zeros/ponto à direita, '-0'→'0'.
    Fonte ÚNICA do formato — usada pelo renderizador do alvo e pelo SVG de saída."""
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


# A4 em mm (paisagem é o padrão — foi o que o usuário já imprimiu).
A4_LANDSCAPE = (297.0, 210.0)
A4_PORTRAIT = (210.0, 297.0)

# Capacidade de cada dicionário ArUco predefinido (nº de IDs distintos).
# Mantido aqui para validar a contagem SEM importar o OpenCV.
DICT_CAPACITY = {
    "DICT_4X4_50": 50,
    "DICT_4X4_100": 100,
    "DICT_4X4_250": 250,
    "DICT_5X5_50": 50,
    "DICT_5X5_100": 100,
    "DICT_6X6_50": 50,
    "DICT_6X6_100": 100,
}

# Lado do marcador em módulos (dados + 1 módulo de borda em cada lado).
DICT_MODULES = {
    "DICT_4X4_50": 6, "DICT_4X4_100": 6, "DICT_4X4_250": 6,
    "DICT_5X5_50": 7, "DICT_5X5_100": 7,
    "DICT_6X6_50": 8, "DICT_6X6_100": 8,
}


@dataclass(frozen=True)
class Marker:
    id: int
    x: float   # canto superior-esquerdo, mm
    y: float
    size: float  # lado, mm

    def corners_mm(self):
        """4 cantos em mm na ordem ArUco (tl, tr, br, bl), Y para baixo."""
        s = self.size
        return [(self.x, self.y), (self.x + s, self.y),
                (self.x + s, self.y + s), (self.x, self.y + s)]


def _edge_positions(start, end, size, min_gap):
    """Posições do canto-de-início (top-left) de marcadores de lado `size`
    distribuídos uniformemente no intervalo [start, end] de uma borda. Os
    marcadores ficam dentro de [start, end] (o último começa em end-size).
    Se não cabem DOIS com o vão `min_gap`, devolve UM centrado — nunca um par
    quase-sobreposto (indetectável e fora do contrato de vão mínimo)."""
    span = (end - size) - start
    if span <= 1e-9:
        return [start]
    n = int(span // (size + min_gap)) + 1
    if n < 2:
        return [start + span / 2.0]
    step = span / (n - 1)
    return [start + i * step for i in range(n)]


def target_layout(page=A4_LANDSCAPE, page_margin=10.0, marker_mm=16.0,
                  inner_pad=6.0, min_gap=None, dict_name="DICT_4X4_50"):
    """Calcula o layout do alvo.

    page         (W,H) da folha em mm.
    page_margin  margem branca da folha (impressoras não imprimem até a borda).
    marker_mm    lado de cada marcador ArUco.
    inner_pad    folga entre a moldura de marcadores e o miolo branco do objeto.
    min_gap      vão mínimo entre marcadores numa borda (default 0.6*marker_mm).
    dict_name    dicionário ArUco predefinido.

    Retorna dict com: page, page_margin, marker_mm, dict, capacity, ring (anel-guia),
    inner_rect (x0,y0,x1,y1) = retângulo branco do objeto, e markers = lista de
    Marker com IDs únicos sequenciais. Marcadores formam uma moldura de UMA
    espessura; o miolo (inner_rect) fica livre de marcadores.
    """
    if dict_name not in DICT_CAPACITY:
        raise ValueError(f"unknown ArUco dictionary: {dict_name!r} "
                         f"(known: {', '.join(sorted(DICT_CAPACITY))})")
    W, H = page
    if min_gap is None:
        min_gap = 0.6 * marker_mm
    s = marker_mm

    px0, py0 = page_margin, page_margin
    px1, py1 = W - page_margin, H - page_margin

    xs = _edge_positions(px0, px1, s, min_gap)        # colunas (top-left x)
    ys = _edge_positions(py0, py1, s, min_gap)        # linhas (top-left y)
    ys_interior = ys[1:-1]                            # exclui cantos (já cobertos)

    markers = []
    nid = 0

    def add(x, y):
        nonlocal nid
        markers.append(Marker(nid, x, y, s))
        nid += 1

    # Ordem determinística: topo (E→D), direita (cima→baixo interior),
    # base (E→D), esquerda (cima→baixo interior).
    for x in xs:                 # borda superior
        add(x, py0)
    for y in ys_interior:        # borda direita
        add(px1 - s, y)
    for x in xs:                 # borda inferior
        add(x, py1 - s)
    for y in ys_interior:        # borda esquerda
        add(px0, y)

    inner = (px0 + s + inner_pad, py0 + s + inner_pad,
             px1 - s - inner_pad, py1 - s - inner_pad)
    if inner[2] - inner[0] <= 0 or inner[3] - inner[1] <= 0:
        raise ValueError(
            f"page {W}x{H} mm is too small for {s} mm markers: the white center "
            f"would vanish (marker rows would collide). Reduce the marker size or margins.")

    # Anel-guia (F8.7): círculo cinza fino no miolo, com ticks radiais nos 4 pontos cardeais e
    # cruz no centro. Impresso pela mesma impressora e perto da peça, é a régua LOCAL do miolo
    # (rectify/baseref): a folha que levanta na periferia engana os marcadores, não o anel.
    ring = {"cx": (inner[0] + inner[2]) / 2.0, "cy": (inner[1] + inner[3]) / 2.0,
            "r": min(inner[2] - inner[0], inner[3] - inner[1]) / 2.0 - 5.0,
            "tick": 4.0, "cross": 12.0, "stroke": 0.3}

    return {
        "page": (W, H),
        "page_margin": page_margin,
        "marker_mm": s,
        "dict": dict_name,
        "capacity": DICT_CAPACITY[dict_name],
        "modules": DICT_MODULES[dict_name],
        "inner_rect": inner,
        "ring": ring,
        "markers": markers,
    }


def homography_correspondences(layout):
    """Lista [(id, [4 cantos mm na ordem ArUco]), ...] para casar com os cantos
    detectados na imagem e resolver a homografia imagem→mm. É o contrato que o
    detector (rectify.py) consome."""
    return [(m.id, m.corners_mm()) for m in layout["markers"]]


def default_layout():
    return target_layout()
