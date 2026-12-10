#!/usr/bin/env python3
# =============================================================================
# editcurve.py — a curva EDITÁVEL do app: nós + tangentes + cúbicas (F3)
# -----------------------------------------------------------------------------
# Na v1 o editor re-traçava a curva INTEIRA por Catmull-Rom a cada edição (e já
# ao abrir): mexer num nó mudava o contorno em todo lugar. Aqui a curva guarda uma
# tangente por nó e o re-traçado é LOCAL: só os trechos cuja geometria depende do
# que mudou são refeitos; o resto continua EXATAMENTE a curva ajustada.
#
# Regra (a mesma localidade do Catmull-Rom — prova: numa curva toda Catmull-Rom o
# resultado é idêntico ao `editcore.cubics_through_nodes`, teste):
#   - nó MOVIDO ou NOVO: recalcula a tangente dele e dos dois vizinhos;
#   - ADJACÊNCIA nova (exclusão, endireitar) ou trecho que virou/deixou de ser
#     reta: recalcula a tangente das duas pontas do trecho;
#   - trecho refeito = algum dos seus dois nós teve a tangente recalculada (ou o
#     trecho é novo / mudou de reta); os demais mantêm a cúbica anterior.
#   - nó com alça definida pelo usuário ("sticky") mantém a direção da tangente.
# Depois, o mesmo teto de handles e o mesmo de-loop da v1 (cap + repair).
#
# FONTE DA VERDADE da geometria de edição: o ptoo/web/curve.js é uma cópia (para
# o arrastar responder na hora) e os dois são mantidos iguais pelos vetores
# compartilhados de tests/golden/editcurve_vectors.json (Python e node --test).
# =============================================================================

import math
from dataclasses import dataclass, field

from ptoo.fit.anchored import _repair_self_intersections
from ptoo.geom import _cap_handles, _unit


@dataclass
class EditCurve:
    """Estado da curva editável. `nodes[k]` → `nodes[k+1]` é o trecho k, desenhado por
    `cubics[k]`; `tan[k]` é a tangente (unitária) no nó k; `lines` = trechos retos;
    `pinned` = nós fixados (restrições); `sticky` = nós cuja tangente o usuário definiu."""
    nodes: list
    tan: list
    cubics: list
    lines: set = field(default_factory=set)
    pinned: set = field(default_factory=set)
    sticky: set = field(default_factory=set)

    def copy(self):
        return EditCurve(list(self.nodes), list(self.tan), list(self.cubics),
                         set(self.lines), set(self.pinned), set(self.sticky))

    def to_json(self):
        return {"nodes": [list(p) for p in self.nodes], "tan": [list(t) for t in self.tan],
                "cubics": [[list(p) for p in b] for b in self.cubics],
                "lines": sorted(self.lines), "pinned": sorted(self.pinned),
                "sticky": sorted(self.sticky)}

    @classmethod
    def from_json(cls, d):
        pt = lambda p: (float(p[0]), float(p[1]))  # noqa: E731
        return cls([pt(p) for p in d["nodes"]], [pt(t) for t in d["tan"]],
                   [tuple(pt(p) for p in b) for b in d["cubics"]], set(d["lines"]),
                   set(d.get("pinned", ())), set(d.get("sticky", ())))


def _pt(p):
    return (float(p[0]), float(p[1]))


def catmull_tangent(nodes, i):
    """Tangente Catmull-Rom no nó i: corda pelos vizinhos imediatos."""
    n = len(nodes)
    a, b = nodes[(i - 1) % n], nodes[(i + 1) % n]
    return _unit((b[0] - a[0], b[1] - a[1]))


def tangents_from_cubics(cubics):
    """Tangente em cada nó lida das cúbicas (handle de saída; se degenerado, o de
    chegada; se ambos, a corda do trecho)."""
    n = len(cubics)
    out = []
    for k in range(n):
        p0, c1 = cubics[k][0], cubics[k][1]
        t = _unit((c1[0] - p0[0], c1[1] - p0[1]))
        if t == (0.0, 0.0):
            prev = cubics[(k - 1) % n]
            t = _unit((prev[3][0] - prev[2][0], prev[3][1] - prev[2][1]))
        if t == (0.0, 0.0):
            p3 = cubics[k][3]
            t = _unit((p3[0] - p0[0], p3[1] - p0[1]))
        out.append(t)
    return out


def from_cubics(cubics, lines=(), pinned=()):
    """Curva editável que reproduz EXATAMENTE `cubics` (a saída do ajuste)."""
    cubs = [tuple(_pt(p) for p in b) for b in cubics]
    return EditCurve([b[0] for b in cubs], tangents_from_cubics(cubs), cubs,
                     set(lines), set(pinned), set())


def segment_cubic(nodes, lines, tan, k):
    """Cúbica do trecho k a partir das tangentes: handles a 1/3 da corda (com o teto
    anti-laço). Trecho reto = cúbica degenerada na corda; vizinho de reta sai tangente
    a ela (G1); duas retas seguidas fazem canto."""
    n = len(nodes)
    p0, p3 = nodes[k], nodes[(k + 1) % n]

    def seg_dir(j):
        a, b = nodes[j % n], nodes[(j + 1) % n]
        return _unit((b[0] - a[0], b[1] - a[1]))
    if k in lines:
        t0 = t1 = seg_dir(k)
    else:
        t0 = seg_dir(k - 1) if ((k - 1) % n) in lines else tan[k]
        t1 = seg_dir(k + 1) if ((k + 1) % n) in lines else tan[(k + 1) % n]
    a = math.hypot(p3[0] - p0[0], p3[1] - p0[1]) / 3.0
    return _cap_handles((p0, (p0[0] + t0[0] * a, p0[1] + t0[1] * a),
                         (p3[0] - t1[0] * a, p3[1] - t1[1] * a), p3))


def rebuild(prev, nodes, lines, pinned=None, sticky=None, touched=()):
    """Nova curva para a lista `nodes`/`lines`, re-traçando só o que mudou em relação a
    `prev` (nós casados por POSIÇÃO exata). `touched` = nós a tratar como movidos mesmo
    com a mesma posição. `sticky` (índices novos) = None → herda os do `prev` que não
    se moveram (um nó MOVIDO volta à tangente automática). Devolve um EditCurve novo."""
    nodes = [_pt(p) for p in nodes]
    n = len(nodes)
    m = len(prev.nodes)
    if n < 3:
        raise ValueError("an outline needs at least 3 nodes")
    lines = {k % n for k in lines}
    old_index = {p: i for i, p in enumerate(prev.nodes)}
    carried = [old_index.get(p) for p in nodes]
    if sticky is None:          # alça do usuário acompanha o nó (que não se moveu)
        sticky = {i for i in range(n) if carried[i] is not None and carried[i] in prev.sticky}
    else:
        sticky = {i % n for i in sticky}
    old_seg = []
    for k in range(n):
        a, b = carried[k], carried[(k + 1) % n]
        old_seg.append(a if a is not None and b is not None and (a + 1) % m == b else None)

    recompute = set()
    for i in range(n):
        if carried[i] is None or i in touched:
            recompute.update(((i - 1) % n, i, (i + 1) % n))
    seg_changed = set()
    for k in range(n):
        if old_seg[k] is None or ((k in lines) != (old_seg[k] in prev.lines)):
            seg_changed.add(k)
            recompute.update((k, (k + 1) % n))

    tan = []
    for i in range(n):
        if i in recompute and i not in sticky:
            tan.append(catmull_tangent(nodes, i))
        elif carried[i] is not None:
            tan.append(prev.tan[carried[i]])
        else:
            tan.append(catmull_tangent(nodes, i))
    cubics = []
    for k in range(n):
        if k in seg_changed or k in recompute or ((k + 1) % n) in recompute:
            cubics.append(segment_cubic(nodes, lines, tan, k))
        else:
            cubics.append(prev.cubics[old_seg[k]])
    cubics = _repair_self_intersections(cubics)
    return EditCurve(nodes, tan, cubics, lines,
                     set(prev.pinned if pinned is None else pinned), sticky)


def set_handle(curve, i, side, xy):
    """Arrasto de uma ALÇA do nó i: `side` 'out' = handle de saída (c1 do trecho i),
    'in' = de chegada (c2 do trecho i−1). A tangente do nó segue a alça (G1: a alça do
    outro lado gira junto, mantendo o comprimento) e o nó vira "sticky". Nó encostado
    numa reta não tem alça livre (ValueError)."""
    n = len(curve.nodes)
    i %= n
    if i in curve.lines or ((i - 1) % n) in curve.lines:
        raise ValueError("a node next to a straight segment has no free handle")
    p = curve.nodes[i]
    x, y = _pt(xy)
    v = (x - p[0], y - p[1]) if side == "out" else (p[0] - x, p[1] - y)
    t = _unit(v)
    if t == (0.0, 0.0):
        raise ValueError("the handle cannot sit on its node")
    out = curve.copy()
    out.tan[i] = t
    out.sticky.add(i)
    k_out, k_in = i, (i - 1) % n
    co = list(out.cubics[k_out])
    ci = list(out.cubics[k_in])
    len_out = math.hypot(co[1][0] - p[0], co[1][1] - p[1])
    len_in = math.hypot(ci[2][0] - p[0], ci[2][1] - p[1])
    if side == "out":
        len_out = math.hypot(*v)
    else:
        len_in = math.hypot(*v)
    co[1] = (p[0] + t[0] * len_out, p[1] + t[1] * len_out)
    ci[2] = (p[0] - t[0] * len_in, p[1] - t[1] * len_in)
    out.cubics[k_out] = tuple(co)
    out.cubics[k_in] = tuple(ci)
    out.cubics = _repair_self_intersections(out.cubics)
    return out
