#!/usr/bin/env python3
# =============================================================================
# target_svg.py — renderiza o alvo de calibração como SVG (base.svg)
# -----------------------------------------------------------------------------
# Cópia do make_calibration_target.py da v1 (F0.5), sem a CLI própria — o
# subcomando é `python -m ptoo target`. A GEOMETRIA vem de target.py; aqui só se
# desenha:
#   - fundo branco da folha (com margem branca para impressão sem sangria);
#   - cada marcador ArUco como retângulos pretos vetoriais (nítidos no papel);
#   - marcas de canto (cinza-claro) indicando o miolo branco do objeto;
#   - guia de enquadramento "nadir" e a instrução de impressão a 100%.
#
# CONTRATO: com o layout padrão, a GEOMETRIA é byte a byte a do base.svg da v1
# — bases já impressas seguem valendo (teste em tests/test_target.py). Só o
# texto embutido (comentário e rodapé) mudou: em inglês e ASCII (D9). A gravação
# força LF, para o arquivo ter os mesmos bytes em qualquer SO.
# =============================================================================

import cv2

from ptoo import target as CT


def _marker_modules(dict_name, marker_id):
    """Matriz mods×mods (0=preto, 255=branco) do marcador, 1 px por módulo."""
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dict_name))
    mods = CT.DICT_MODULES[dict_name]     # dict validado no layout
    return cv2.aruco.generateImageMarker(dic, marker_id, mods)


_fmt = CT.fmt_mm                         # fonte única do formato (ver target.fmt_mm)


def _marker_rects(mk, dict_name):
    """Retângulos pretos (run-length por linha) de um marcador, em mm."""
    grid = _marker_modules(dict_name, mk.id)
    mods = grid.shape[0]
    cell = mk.size / mods
    out = []
    for r in range(mods):
        c = 0
        while c < mods:
            if grid[r, c] < 128:                      # módulo preto
                c0 = c
                while c < mods and grid[r, c] < 128:
                    c += 1
                x = mk.x + c0 * cell
                y = mk.y + r * cell
                w = (c - c0) * cell
                out.append((x, y, w, cell))
            else:
                c += 1
    return out


def render_svg(layout):
    W, H = layout["page"]
    x0, y0, x1, y1 = layout["inner_rect"]
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8" standalone="no"?>')
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{_fmt(W)}mm" height="{_fmt(H)}mm" '
        f'viewBox="0 0 {_fmt(W)} {_fmt(H)}" version="1.1">')
    parts.append(
        f'  <!-- PtoO calibration target (ArUco frame + white center). '
        f'Dict {layout["dict"]}, side {_fmt(layout["marker_mm"])}mm, '
        f'margin {_fmt(layout["page_margin"])}mm, {len(layout["markers"])} markers. -->')
    # Fundo branco da folha.
    parts.append(f'  <rect x="0" y="0" width="{_fmt(W)}" height="{_fmt(H)}" fill="#ffffff"/>')

    # Marcadores ArUco (preto vetorial).
    parts.append('  <g fill="#000000" stroke="none" shape-rendering="crispEdges">')
    for mk in layout["markers"]:
        for (x, y, w, h) in _marker_rects(mk, layout["dict"]):
            parts.append(
                f'    <rect x="{_fmt(x)}" y="{_fmt(y)}" '
                f'width="{_fmt(w)}" height="{_fmt(h)}"/>')
    parts.append('  </g>')

    # Marcas de canto do miolo branco (cinza-claro, fora do retangulo do objeto).
    arm = 8.0
    ticks = []
    for (cx, cy, dx, dy) in [(x0, y0, -1, -1), (x1, y0, 1, -1),
                             (x1, y1, 1, 1), (x0, y1, -1, 1)]:
        ticks.append(f'M {_fmt(cx + dx * arm)} {_fmt(cy)} L {_fmt(cx)} {_fmt(cy)} '
                     f'L {_fmt(cx)} {_fmt(cy + dy * arm)}')
    parts.append(
        f'  <path d="{" ".join(ticks)}" fill="none" '
        f'stroke="#bbbbbb" stroke-width="0.25"/>')

    # Guia de enquadramento "nadir": anel concentrico + cruz de centragem.
    # Um circulo so aparece redondo na foto se a camera estiver a 90graus; sob
    # inclinacao vira elipse. Raio limitado pela MENOR metade do miolo (circulo
    # verdadeiro), com perimetro fora da pegada do objeto -> sobram arcos
    # visiveis ao redor para o olho julgar a roundeza. Cinza bem claro e fino:
    # fica acima de qualquer limiar de binarizacao, entao a segmentacao do
    # objeto escuro sobre branco o ignora.
    ring = layout["ring"]
    cx, cy, ring_r = ring["cx"], ring["cy"], ring["r"]
    cross = ring["cross"]   # braco da cruz central
    tick = ring["tick"]     # ticks radiais nos 4 pontos cardeais do anel
    parts.append(f'  <g fill="none" stroke="#cccccc" stroke-width="{_fmt(ring["stroke"])}">')
    parts.append(f'    <circle cx="{_fmt(cx)}" cy="{_fmt(cy)}" r="{_fmt(ring_r)}"/>')
    parts.append(
        f'    <path d="M {_fmt(cx - cross)} {_fmt(cy)} L {_fmt(cx + cross)} {_fmt(cy)} '
        f'M {_fmt(cx)} {_fmt(cy - cross)} L {_fmt(cx)} {_fmt(cy + cross)}"/>')
    parts.append(
        f'    <path d="M {_fmt(cx)} {_fmt(cy - ring_r - tick)} L {_fmt(cx)} {_fmt(cy - ring_r + tick)} '
        f'M {_fmt(cx)} {_fmt(cy + ring_r - tick)} L {_fmt(cx)} {_fmt(cy + ring_r + tick)} '
        f'M {_fmt(cx - ring_r - tick)} {_fmt(cy)} L {_fmt(cx - ring_r + tick)} {_fmt(cy)} '
        f'M {_fmt(cx + ring_r - tick)} {_fmt(cy)} L {_fmt(cx + ring_r + tick)} {_fmt(cy)}"/>')
    parts.append('  </g>')

    # Instrucao de impressao no rodape (margem branca).
    parts.append(
        f'  <text x="{_fmt(W / 2)}" y="{_fmt(H - layout["page_margin"] * 0.35)}" '
        f'font-family="sans-serif" font-size="3.2" fill="#999999" '
        f'text-anchor="middle">PtoO base.svg  -  print on A4 at 100% '
        f'(no "fit to page")  -  part on the white center</text>')

    parts.append('</svg>')
    return "\n".join(parts) + "\n"


def write_target(path, layout):
    """Grava o SVG do layout em `path` (UTF-8, LF — bytes iguais em qualquer SO).
    `open()` do Python aceita caminho com acento; não há OpenCV no I/O aqui."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_svg(layout))
