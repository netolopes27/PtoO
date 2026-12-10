# =============================================================================
# shapes.py — formas sintéticas compartilhadas pelos testes (copiadas da v1)
# -----------------------------------------------------------------------------
# Polígonos em mm, sem imagem. Os demais helpers da v1 (estrela, retângulo
# arredondado, ressalto lateral) entram aqui quando os testes do fit/ chegarem.
# =============================================================================

import math


def regular_polygon(n, r, cx=0.0, cy=0.0):
    return [(cx + r * math.cos(2 * math.pi * k / n),
             cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def rectangle(w, h, cx=0.0, cy=0.0):
    return [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
            (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]
