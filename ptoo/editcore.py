#!/usr/bin/env python3
# =============================================================================
# editcore.py — núcleo PURO do editor de nós (sem GUI, testável)
# -----------------------------------------------------------------------------
# Cópia fiel do núcleo puro do outline_editor da v1 (F1.8): o "re-traçar" G1
# (`cubics_through_nodes`), as operações de edição dos nós (mover, incluir,
# excluir, alinhar, endireitar, simetria, espelhar, girar), pins e trechos fixos,
# a régua (Measure) e os transforms mm↔pixel-da-foto. A view tkinter da v1 NÃO
# vem: na v2 a GUI é web (F3) e chama este núcleo pela sessão.
# =============================================================================

import math

from ptoo.fit.anchored import _repair_self_intersections
from ptoo.geom import _cap_handles, _dist_point_seg, _unit, dedup_closing_point, signed_area


# =============================================================================
# NÚCLEO PURO — geometria do "re-traçar" + edição dos nós + transforms
# =============================================================================
def nodes_from_cubics(cubics):
    """Nós on-curve (os pontos por onde a curva passa) de uma lista de cúbicas
    `(p0,c1,c2,p3)` ENCADEADAS e FECHADAS: o `p0` de cada cúbica (o `p3` de uma é o
    `p0` da próxima). É a lista inicial de alças que o editor mostra."""
    return [(float(c[0][0]), float(c[0][1])) for c in cubics]


def cubics_through_nodes(nodes, line_segs=frozenset()):
    """RE-TRAÇAR: dado o polígono fechado de nós on-curve, devolve cúbicas G1 que
    PASSAM por cada nó (spline cardinal / Catmull-Rom → Bézier). A tangente em cada
    nó = corda pelos vizinhos imediatos (mesma ideia de _anchor_tangents) e os
    handles ficam a ~1/3 da corda ao longo dela. Como a MESMA tangente serve aos dois
    trechos que se encontram num nó, todo nó é SUAVE (G1, sem bico) — igual à saída
    automática. Reaproveita _cap_handles (teto anti-laço) e _repair_self_intersections
    (de-loop) p/ garantir um contorno fechado SIMPLES.

    `line_segs` (v0.10): índices dos trechos RETOS (trecho k = nó k → nó k+1). Um trecho
    reto vira cúbica DEGENERADA na corda; o vizinho curvo sai TANGENTE à reta (G1).
    EXCEÇÃO ao G1: dois trechos retos consecutivos formam CANTO legítimo — é o que o
    usuário pediu ao retificar os dois. Se o polígono for invertido p/ CCW, os índices
    são REMAPEADOS junto (a reta segue entre os MESMOS dois nós)."""
    pts = dedup_closing_point(nodes)
    n = len(pts)
    if n < 3:
        return []
    lines = {k % n for k in line_segs}
    if signed_area(pts) < 0:                   # ensure_ccw inverteria: remapeia junto
        pts = pts[::-1]
        lines = {(n - 2 - k) % n for k in lines}
    pts = [(float(p[0]), float(p[1])) for p in pts]

    def chord(i, j):
        return _unit((pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]))

    seg_dir = [chord(i, (i + 1) % n) for i in range(n)]
    catmull = [chord((i - 1) % n, (i + 1) % n) for i in range(n)]
    cubics = []
    for i in range(n):
        p0 = pts[i]
        p3 = pts[(i + 1) % n]
        if i in lines:                           # RETA: handles na própria corda
            t0 = t1 = seg_dir[i]
        else:                                    # curva: tangente do vizinho RETO manda
            t0 = seg_dir[(i - 1) % n] if ((i - 1) % n) in lines else catmull[i]
            t1 = seg_dir[(i + 1) % n] if ((i + 1) % n) in lines else catmull[(i + 1) % n]
        L = math.hypot(p3[0] - p0[0], p3[1] - p0[1])
        a = L / 3.0
        c1 = (p0[0] + t0[0] * a, p0[1] + t0[1] * a)
        c2 = (p3[0] - t1[0] * a, p3[1] - t1[1] * a)
        cubics.append(_cap_handles((p0, c1, c2, p3)))
    return _repair_self_intersections(cubics)


# --- edição dos nós (polígono fechado, sem ponto de fechamento duplicado) -----
def move_node(nodes, i, xy):
    """Move o nó `i` p/ a posição `xy` (mm). Devolve uma NOVA lista."""
    out = list(nodes)
    out[i % len(out)] = (float(xy[0]), float(xy[1]))
    return out


def move_selection(nodes, sel, target):
    """Move em GRUPO (clique com seleção ativa): aplica a TODOS os nós de `sel` o
    deslocamento que leva o PRIMEIRO selecionado a `target` (mm). Um só selecionado =
    teleporte simples ("mover o ponto sem arrastar"); vários = o bloco anda RÍGIDO
    (mesmo Δ p/ todos, parem onde pararem). Devolve uma NOVA lista; `sel` vazio = cópia."""
    if not sel:
        return list(nodes)
    n = len(nodes)
    x0, y0 = nodes[sel[0] % n]
    dx, dy = float(target[0]) - x0, float(target[1]) - y0
    out = list(nodes)
    for i in sel:
        x, y = out[i % n]
        out[i % n] = (x + dx, y + dy)
    return out


def align_selection(nodes, sel, axis):
    """Botões Align V/H (v0.16): alinha os nós de `sel` na VERTICAL (todos com o
    mesmo x) ou na HORIZONTAL (mesmo y). A coordenada de referência é SEMPRE a do
    PRIMEIRO selecionado — ele não se move; a OUTRA coordenada de cada nó é
    preservada. Devolve uma NOVA lista; menos de 2 selecionados = cópia."""
    if len(sel) < 2:
        return list(nodes)
    n = len(nodes)
    x0, y0 = nodes[sel[0] % n]
    out = list(nodes)
    for i in sel[1:]:
        x, y = out[i % n]
        out[i % n] = (x0, y) if axis == "vertical" else (x, y0)
    return out


def remap_pinned(nodes_old, pinned, nodes_new, eps=1e-9):
    """Remapeia o conjunto de nós MARCADOS (pins, v0.15) através de uma op ESTRUTURAL
    (inserir/excluir/Line/Mirror) por POSIÇÃO: toda op estrutural preserva a posição
    dos nós que não mexe, então o índice novo de cada marcado é o do nó na MESMA
    posição — marcado cuja posição sumiu (nó excluído/lado regenerado) é DESMARCADO.
    Devolve um NOVO set de índices."""
    n = len(nodes_old)
    out = set()
    for i in pinned:
        p = nodes_old[i % n]
        for k, q in enumerate(nodes_new):
            if abs(q[0] - p[0]) <= eps and abs(q[1] - p[1]) <= eps:
                out.add(k)
                break
    return out


def insert_node(nodes, i, xy):
    """Insere `xy` LOGO APÓS o nó `i` (entre `i` e `i+1`) — usado ao clicar no trecho
    que sai do nó `i`. Devolve uma NOVA lista."""
    out = list(nodes)
    out.insert((i % len(out)) + 1, (float(xy[0]), float(xy[1])))
    return out


def delete_node(nodes, i):
    """Exclui o nó `i`, mantendo no mínimo 3 nós (abaixo disso não há contorno).
    Devolve uma NOVA lista (a original se já estiver no mínimo)."""
    if len(nodes) <= 3:
        return list(nodes)
    out = list(nodes)
    del out[i % len(out)]
    return out


def remap_lines_insert(line_segs, i):
    """Remapeia os trechos RETOS após inserir um nó DENTRO do trecho `i`: o trecho
    dividido vira DOIS retos (visual inalterado — o nó novo cai na reta; arrastá-lo
    depois cria um canto de duas retas); os seguintes deslocam +1."""
    out = set()
    for k in line_segs:
        if k < i:
            out.add(k)
        elif k == i:
            out.update((i, i + 1))
        else:
            out.add(k + 1)
    return out


def remap_lines_delete(line_segs, i, m):
    """Remapeia os trechos RETOS após excluir o nó `i` (de `m` nós): os dois trechos
    vizinhos fundem num só — RETO somente se AMBOS eram retos (reta+curva = curva);
    os seguintes deslocam -1."""
    i %= m
    prev = (i - 1) % m
    out = set()
    for k in line_segs:
        if k == prev or k == i:
            continue                             # par fundido: tratado abaixo
        if i == 0:
            out.add(k - 1)                       # apagou o nó 0: tudo desloca
        else:
            out.add(k if k < prev else k - 1)
    if prev in line_segs and i in line_segs:
        out.add(prev if i > 0 else m - 2)
    return out


def straighten_between(nodes, line_segs, i, j):
    """Botão LINE: remove os nós INTERIORES do caminho MAIS CURTO (em comprimento)
    entre os nós `i` e `j` e marca o trecho resultante como RETA. Devolve
    `(nós, retas, índice_do_trecho_reto)` — ou `(cópias, None)` no índice se a
    operação for inválida (nós iguais ou resultado < 3 nós)."""
    n = len(nodes)
    if n < 3:
        return list(nodes), set(line_segs), None
    i %= n
    j %= n
    if i == j:
        return list(nodes), set(line_segs), None
    # comprimento ANDANDO ADIANTE i→j vs o caminho reverso (j→i adiante)
    def fwd_len(a, b):
        total, k = 0.0, a
        while k != b:
            nk = (k + 1) % n
            total += math.hypot(nodes[nk][0] - nodes[k][0], nodes[nk][1] - nodes[k][1])
            k = nk
        return total
    a, b = (i, j) if fwd_len(i, j) <= fwd_len(j, i) else (j, i)
    interior = ((b - a) % n) - 1
    if n - interior < 3:
        return list(nodes), set(line_segs), None
    out = list(nodes)
    lines = {k % n for k in line_segs}
    for _ in range(interior):                    # apaga sempre o SUCESSOR de `a`
        m = len(out)
        idx = (a + 1) % m
        lines = remap_lines_delete(lines, idx, m)
        del out[idx]
        if idx < a:
            a -= 1                               # apagou antes de `a` (wrap): desloca
    seg = a % len(out)
    lines.add(seg)
    return out, lines, seg


# --- simetria espelhada (F1/F1b, plano 011) -----------------------------------
# O pareamento é POR ÍNDICE: o par do nó i é (N−i) % N (nós 0 e N/2 caem no eixo e
# são auto-pareados) — estrutura herdada de symmetrize_beziers, validada exata em
# float. Nada de matching geométrico nem mapa de pares armazenado.
def mirror_index(i, n):
    """Índice do nó PAR de `i` no invariante canônico i ↔ (N−i) % N."""
    return (n - i) % n


def mirror_point(pt, axis, c):
    """Espelho de `pt` em torno do eixo ('vertical' = reta x=c; 'horizontal' = y=c)."""
    if axis == "vertical":
        return (2.0 * c - pt[0], pt[1])
    return (pt[0], 2.0 * c - pt[1])


def mirror_button_labels(axis):
    """Rótulos (lado 'low', lado 'high') dos botões Mirror p/ o eixo: ◀/▶ no vertical
    (esq./dir.), ▼/▲ no horizontal (base/topo). Fonte única — criação dos botões E o
    on_axis_change usam este mapa, p/ o eixo horizontal vindo do CLI nascer com a seta certa."""
    return ("Mirror ◀", "Mirror ▶") if axis == "vertical" else ("Mirror ▼", "Mirror ▲")


def sym_check_pairing(nodes, axis, c, eps=1e-6):
    """Verifica o invariante canônico: max_i |nó_i − espelho(nó_{(N−i)%N})| < eps.
    Também valida os nós de eixo (i == (N−i)%N exige o nó SOBRE o eixo)."""
    n = len(nodes)
    if n < 3:
        return False
    for i in range(n):
        m = mirror_point(nodes[mirror_index(i, n)], axis, c)
        if math.hypot(nodes[i][0] - m[0], nodes[i][1] - m[1]) >= eps:
            return False
    return True


def _canonicalize_pairing(nodes, lines, axis, c):
    """Devolve o invariante à forma canônica ROTACIONANDO a lista (o pareamento pode
    sobreviver a uma exclusão com um deslocamento de índice — ex.: excluir o nó de
    eixo 0). Os índices das retas giram junto. Sem deslocamento válido, devolve como
    veio (o chamador decide se avisa)."""
    n = len(nodes)
    for r in range(n):
        rot = nodes[r:] + nodes[:r]
        if sym_check_pairing(rot, axis, c):
            if r == 0:
                return list(nodes), set(lines)
            return rot, {(k - r) % n for k in lines}
    return list(nodes), set(lines)


def move_node_sym(nodes, i, xy, axis, c):
    """Op-par de mover: o par j=(N−i)%N recebe o espelho de `xy`. Nó DE EIXO (i==j):
    trava a coordenada do eixo (x=c no vertical) e move só ao longo dele."""
    n = len(nodes)
    i %= n
    j = mirror_index(i, n)
    ai = 0 if axis == "vertical" else 1
    if j == i:
        pt = [float(xy[0]), float(xy[1])]
        pt[ai] = float(c)
        return move_node(nodes, i, tuple(pt))
    out = move_node(nodes, i, xy)
    return move_node(out, j, mirror_point((float(xy[0]), float(xy[1])), axis, c))


def insert_node_sym(nodes, lines, k, xy, axis, c):
    """Op-par de inserir: `xy` entra no trecho `k` E o espelho entra no trecho par
    `(N−1−k)%N`; após o casal, N'=N+2 e o invariante canônico se mantém (as posições
    de inserção são calculadas p/ isso — provado nos testes E). Devolve (nós, retas)."""
    n = len(nodes)
    k %= n
    j = (n - 1 - k) % n
    xy = (float(xy[0]), float(xy[1]))
    mxy = mirror_point(xy, axis, c)
    if k == j:
        # trecho AUTO-espelhado (cruza o eixo): os dois pontos entram no mesmo trecho,
        # ordenados ao longo dele (o mais próximo do nó k primeiro).
        a, b = nodes[k], nodes[(k + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]

        def t_of(p):
            return (p[0] - a[0]) * dx + (p[1] - a[1]) * dy

        first, second = (xy, mxy) if t_of(xy) <= t_of(mxy) else (mxy, xy)
        out = insert_node(nodes, k, first)
        lines2 = remap_lines_insert(lines, k)
        out = insert_node(out, k + 1, second)
        return out, remap_lines_insert(lines2, k + 1)
    out = insert_node(nodes, k, xy)
    lines2 = remap_lines_insert(lines, k)
    jj = j + 1 if k < j else j                   # o 1º insert deslocou (ou não) o trecho par
    out = insert_node(out, jj, mxy)
    return out, remap_lines_insert(lines2, jj)


def delete_node_sym(nodes, lines, i, axis, c):
    """Op-par de excluir: sai o nó `i` E o par (2 por vez); nó DE EIXO sai sozinho.
    Mantém o mínimo de 3 nós (no-op abaixo disso). Devolve (nós, retas)."""
    n = len(nodes)
    i %= n
    j = mirror_index(i, n)
    if j == i:                                   # nó de eixo: exclui sozinho
        if n <= 3:
            return list(nodes), set(lines)
        lines2 = remap_lines_delete(lines, i, n)
        out = list(nodes)
        del out[i]
        # excluir o nó 0 desloca o pareamento: re-canonicaliza (rotação da lista)
        return _canonicalize_pairing(out, lines2, axis, c)
    if n - 2 < 3:
        return list(nodes), set(lines)
    hi, lo = max(i, j), min(i, j)
    lines2 = remap_lines_delete(lines, hi, n)
    out = list(nodes)
    del out[hi]
    lines2 = remap_lines_delete(lines2, lo, n - 1)
    del out[lo]
    return out, lines2


def straighten_between_sym(nodes, lines, i, j, axis, c):
    """Op-par do botão Line: aplica `straighten_between` em (i,j) e repete no par
    espelhado (localizado por POSIÇÃO — os índices mudam após a 1ª retificação).
    Devolve (nós, retas, seg) — seg None = operação inválida."""
    n = len(nodes)
    i %= n
    j %= n
    mi, mj = mirror_index(i, n), mirror_index(j, n)
    pmi = mirror_point(nodes[i], axis, c)        # posição do par ANTES de editar
    pmj = mirror_point(nodes[j], axis, c)
    out, lines2, seg = straighten_between(nodes, lines, i, j)
    if seg is None:
        return list(nodes), set(lines), None
    if {mi, mj} == {i, j}:                       # a seleção É o próprio par (nós de eixo)
        out, lines2 = _canonicalize_pairing(out, lines2, axis, c)
        return out, lines2, seg

    def find(pts, p):
        for k, q in enumerate(pts):
            if math.hypot(q[0] - p[0], q[1] - p[1]) < 1e-6:
                return k
        return None

    a, b = find(out, pmi), find(out, pmj)
    if a is None or b is None:                   # par sumiu (contorno não pareado)
        return out, lines2, seg
    out2, lines3, seg2 = straighten_between(out, lines2, a, b)
    if seg2 is None:
        return out, lines2, seg
    out2, lines3 = _canonicalize_pairing(out2, lines3, axis, c)
    return out2, lines3, seg2


def snap_seam_nodes(nodes, axis, c_old, c_new, eps=1e-6):
    """F1b, caso 'eixo movido com pareamento ainda válido': encosta os nós de emenda
    (os que estão SOBRE o eixo antigo `c_old`) no eixo novo `c_new`, mantendo a outra
    coordenada — sem isso o Mirror deixaria um degrau de 2(c_new−c_old) na emenda."""
    ai = 0 if axis == "vertical" else 1
    out = []
    for p in nodes:
        q = [float(p[0]), float(p[1])]
        if abs(q[ai] - c_old) <= eps:
            q[ai] = float(c_new)
        out.append(tuple(q))
    return out


def mirror_contour(nodes, lines, axis, c, keep="high", eps=1e-7):
    """F1b — botão Mirror: reconstrói um lado como ESPELHO do outro em torno do eixo.
    `keep`: 'high' mantém o lado de coordenada ≥ c (direita no eixo vertical; topo no
    horizontal), 'low' o oposto. Onde um trecho cruza o eixo entra um NÓ DE EMENDA na
    interseção exata (coordenada do eixo == c); lista final = metade-mestre + espelho
    em ordem reversa → invariante canônico POR CONSTRUÇÃO (mesma estrutura da saída
    do CLI). Retas do lado-mestre são espelhadas junto; as do lado regenerado,
    descartadas. Devolve (nós, retas), ou (None, None) se o contorno cruza o eixo mais
    de 2× (o espelho fecharia laços separados — mesma limitação/critério do CLI em
    symmetrize_beziers)."""
    n = len(nodes)
    if n < 3:
        return None, None
    ai = 0 if axis == "vertical" else 1
    pts = []
    for p in nodes:                              # snap dos nós que JÁ estão no eixo
        q = [float(p[0]), float(p[1])]
        if abs(q[ai] - c) <= eps:
            q[ai] = float(c)
        pts.append(tuple(q))
    crossings = []                               # (trecho original, nó de emenda)
    for k in range(n):
        a, b = pts[k], pts[(k + 1) % n]
        da, db = a[ai] - c, b[ai] - c
        if da * db < 0.0:                        # cruzamento estrito do eixo
            t = da / (da - db)
            q = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
            q[ai] = float(c)                     # interseção EXATA no eixo
            crossings.append((k, tuple(q)))
    out, lines2 = pts, set(lines)
    for k, q in reversed(crossings):             # de trás p/ frente: índices anteriores valem
        out = insert_node(out, k, q)
        lines2 = remap_lines_insert(lines2, k)
    m = len(out)
    seams = [k for k, p in enumerate(out) if p[ai] == c]
    if len(seams) != 2:                          # > 2 cruzamentos (ou tangência): recusa
        return None, None
    sgn = 1.0 if keep == "high" else -1.0

    def side_ok(i0, i1):                         # arco i0→i1 (adiante) todo no lado-mestre?
        k = (i0 + 1) % m
        while k != i1:
            if sgn * (out[k][ai] - c) <= 0.0:
                return False
            k = (k + 1) % m
        return True

    a, b = seams
    if side_ok(a, b):
        start, end = a, b
    elif side_ok(b, a):
        start, end = b, a
    else:
        return None, None
    master = [out[start]]
    k = (start + 1) % m
    while True:
        master.append(out[k])
        if k == end:
            break
        k = (k + 1) % m
    segs = len(master) - 1
    if segs < 2:                                 # espelho degeneraria (N < 4)
        return None, None
    mirrored = [mirror_point(p, axis, c) for p in reversed(master[1:-1])]
    new_nodes = master + mirrored                # N' = 2·segs, nós 0 e segs no eixo
    nn = len(new_nodes)
    new_lines = set()
    for t in range(segs):
        if (start + t) % m in lines2:
            new_lines.add(t)                     # reta do mestre…
            new_lines.add(nn - 1 - t)            # …e o espelho dela
    return new_nodes, new_lines


def translate_nodes(nodes, dxy):
    """Modo Pan: translação 2D pura dos nós (mm). Devolve NOVA lista. Deslocar todos
    os nós E o eixo de simetria pelo mesmo passo preserva o pareamento — por isso o
    Pan, ao contrário do Rotate, NÃO desliga a simetria."""
    dx, dy = float(dxy[0]), float(dxy[1])
    if dx == 0.0 and dy == 0.0:
        return list(nodes)
    return [(x + dx, y + dy) for (x, y) in nodes]


def rotate_nodes(nodes, angle_deg, center):
    """F4: rotação 2D pura dos nós (mm) em torno de `center`. Devolve NOVA lista."""
    if angle_deg == 0.0:
        return list(nodes)
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    cx, cy = center
    return [(cx + (x - cx) * ca - (y - cy) * sa,
             cy + (x - cx) * sa + (y - cy) * ca) for (x, y) in nodes]


def nearest_node(nodes, xy, max_dist=None):
    """Índice do nó mais próximo de `xy` (mesmo referencial). `None` se a lista for
    vazia ou se o mais próximo estiver além de `max_dist`."""
    if not nodes:
        return None
    best_i, best_d2 = None, float("inf")
    for i, (x, y) in enumerate(nodes):
        d2 = (x - xy[0]) ** 2 + (y - xy[1]) ** 2
        if d2 < best_d2:
            best_i, best_d2 = i, d2
    if max_dist is not None and best_d2 > max_dist * max_dist:
        return None
    return best_i


def nearest_segment(nodes, xy):
    """Índice `i` do trecho [nó i → nó i+1] mais próximo de `xy` (referencial mm/px),
    p/ inserir um nó ali. `None` se houver menos de 2 nós."""
    n = len(nodes)
    if n < 2:
        return None
    best_i, best_d = None, float("inf")
    for i in range(n):
        d = _dist_point_seg(xy, nodes[i], nodes[(i + 1) % n])
        if d < best_d:
            best_i, best_d = i, d
    return best_i


PIN_SNAP_TOL_MM = 1.0           # v0.17: pin herdado a ≤ isto de um nó ENCAIXA nele
                                # (o nó vai exato p/ o pin); além disso, INSERE um nó novo


def snap_pins_to_nodes(nodes, pins, tol_mm=PIN_SNAP_TOL_MM):
    """Pins HERDADOS do sidecar (pontos fixos do --edit) viram NÓS on-curve (v0.17):
    cada pin ENCAIXA no nó existente mais próximo (≤ `tol_mm`, movido EXATO p/ o pin)
    ou, se nenhum está perto, é INSERIDO como nó novo no trecho mais próximo. Assim o
    pin herdado é um nó magenta normal — a curva passa exato por ele (é on-curve) e ele
    é arrastável/deletável como um pin da sessão, sem o antigo marcador × solto. Devolve
    (NOVA lista de nós, set de índices marcados). Puro (testável no runner headless)."""
    out = [(float(x), float(y)) for (x, y) in nodes]
    for p in pins:
        pin = (float(p[0]), float(p[1]))
        j = nearest_node(out, pin, max_dist=tol_mm)
        if j is not None:
            out[j] = pin                         # encaixa: nó existente vai EXATO p/ o pin
        else:
            seg = nearest_segment(out, pin)
            if seg is None:                      # < 2 nós: sem trecho p/ inserir
                out.append(pin)
            else:
                out = insert_node(out, seg, pin)  # nó novo no trecho mais próximo
    pinned = set()
    for p in pins:
        pin = (float(p[0]), float(p[1]))
        for k, q in enumerate(out):
            if q[0] == pin[0] and q[1] == pin[1]:
                pinned.add(k)
                break
    return out, pinned


# --- segmentos FIXOS (v0.18): hierarquia magenta (usuário) / amarelo (calculado) --
# Trecho k (nó k → nó k+1) é FIXO sse as DUAS pontas são pins — status DERIVADO de
# `pinned`, sem estado paralelo p/ dessincronizar. Ao Finalizar, cada trecho fixo
# vai p/ o sidecar com a cúbica DA TELA (WYSIWYG) e o flag de reta; o pipeline o
# reaplica em toda execução (apply_segments + splice_fixed_cubics) sem nunca
# adicionar nó nem deformar nada ali.
def fixed_segment_indices(nodes, pinned):
    """Índices dos trechos FIXOS: k tal que os nós k e k+1 (circular) são pins."""
    n = len(nodes)
    if n < 2:
        return set()
    marked = {i % n for i in pinned}
    return {k for k in range(n) if k in marked and ((k + 1) % n) in marked}


def _cubic_between(cubics, a, b, eps=1e-6):
    """Cúbica exibida cujas pontas casam com (a, b) — em QUALQUER orientação (o
    re-traçar inverte p/ CCW quando os nós chegam CW). Devolve orientada a→b, ou
    None se o trecho não está na curva da tela (não deveria acontecer após um
    Re-trace são)."""
    def close(p, q):
        return abs(p[0] - q[0]) <= eps and abs(p[1] - q[1]) <= eps
    for (p0, c1, c2, p3) in cubics:
        if close(p0, a) and close(p3, b):
            return (p0, c1, c2, p3)
        if close(p0, b) and close(p3, a):
            return (p3, c2, c1, p0)
    return None


def export_fixed_segments(nodes, pinned, lines, cubics):
    """Segmentos FIXOS prontos p/ o sidecar (Finalize): p/ cada trecho com as duas
    pontas pinned, `{'a','b','line','cubic'}` com a cúbica DA TELA orientada a→b
    (WYSIWYG entre sessões — é ela que o replay emite literalmente)."""
    out = []
    n = len(nodes)
    line_set = {k % n for k in lines} if n else set()
    for k in sorted(fixed_segment_indices(nodes, pinned)):
        a, b = nodes[k], nodes[(k + 1) % n]
        cubic = _cubic_between(cubics, a, b)
        if cubic is None:
            continue
        out.append({"a": a, "b": b, "line": k in line_set, "cubic": cubic})
    return out


def lines_from_segments(nodes, segments, eps=1e-6):
    """Restaura o flag de RETA herdado do sidecar: trecho k cujo par de nós casa
    com (a, b) de um segmento `line:true` (qualquer orientação) volta p/ `lines`.
    Pontas não adjacentes (a costura falhou nesta execução) são ignoradas."""
    def close(p, q):
        return abs(p[0] - q[0]) <= eps and abs(p[1] - q[1]) <= eps
    out = set()
    n = len(nodes)
    for s in segments:
        if not s.get("line"):
            continue
        a, b = s["a"], s["b"]
        for k in range(n):
            p, q = nodes[k], nodes[(k + 1) % n]
            if (close(p, a) and close(q, b)) or (close(p, b) and close(q, a)):
                out.add(k)
                break
    return out


def pin_inserted_nodes(nodes_old, nodes_new, pinned, eps=1e-9):
    """Nó NOVO (posição ausente na lista antiga) cujos DOIS vizinhos são pins nasce
    pin também: inserir DENTRO de um trecho fixo é refinar o setor do usuário — o
    trecho não pode ser rebaixado a calculado por isso. Devolve um NOVO set."""
    n = len(nodes_new)
    out = {i % n for i in pinned}
    for k, q in enumerate(nodes_new):
        is_new = not any(abs(q[0] - p[0]) <= eps and abs(q[1] - p[1]) <= eps
                         for p in nodes_old)
        if is_new and ((k - 1) % n) in out and ((k + 1) % n) in out:
            out.add(k)
    return out


def toggle_pin(pinned, i, n):
    """Double-clique num nó: alterna sua marca de FIXO. Nó CALCULADO (amarelo) vira
    FIXO (magenta) e vice-versa — sem mover o nó nem tocar na curva. O trecho com as
    DUAS pontas fixas passa a ser segmento fixo (magenta); tirar a marca de uma ponta
    devolve o trecho ao amarelo. Devolve um NOVO set de índices."""
    out = {k % n for k in pinned}
    i %= n
    if i in out:
        out.discard(i)
    else:
        out.add(i)
    return out


# --- transforms mm ↔ pixel da foto retificada --------------------------------
# Convenção idêntica à de write_overlay_svg: a silhueta/cúbicas estão em mm com
# Y p/ CIMA (x ≥ 0, y ≤ 0, pois extract_outline faz y = -py·mmpp); a foto tem o
# pixel (0,0) no topo-esquerdo. Logo px = x/mmpp_x, py = -y/mmpp_y (e o inverso).
def mm_to_px(pt, mmpp_x, mmpp_y):
    """Ponto em mm (Y p/ cima) → pixel da foto retificada (Y p/ baixo)."""
    return (pt[0] / mmpp_x, -pt[1] / mmpp_y)


def px_to_mm(pt, mmpp_x, mmpp_y):
    """Pixel da foto retificada (Y p/ baixo) → ponto em mm (Y p/ cima)."""
    return (pt[0] * mmpp_x, -pt[1] * mmpp_y)


# --- ferramenta Measure (medição em mm; view = modo "Measure") ----------------
# Uma medição é o par ((x0,y0),(x1,y1)) em mm. O 2º ponto TRAVA no eixo dominante
# do gesto (Ctrl = ângulo livre); a view desenha linha + marca central + rótulo e
# a medição PERSISTE até o botão-direito excluí-la (anotação: fora do Undo/Reset
# e do Finalize).
def measure_snap(p0, p1, free=False):
    """2º ponto EFETIVO da medição: trava o segmento no eixo dominante — |dx| ≥ |dy|
    → horizontal (empate inclusive), senão vertical. `free=True` (Ctrl no clique)
    mantém o ângulo livre (o ponto sai intacto)."""
    if free:
        return (float(p1[0]), float(p1[1]))
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    if abs(dx) >= abs(dy):
        return (float(p1[0]), float(p0[1]))
    return (float(p0[0]), float(p1[1]))


def measure_length(m):
    """Comprimento (mm) da medição `m = (p0, p1)`."""
    (x0, y0), (x1, y1) = m
    return math.hypot(x1 - x0, y1 - y0)


def measure_midpoint(m):
    """Ponto central da medição (onde a view põe a marca e o rótulo)."""
    (x0, y0), (x1, y1) = m
    return (0.5 * (x0 + x1), 0.5 * (y0 + y1))


def nearest_measure(measures, xy, max_dist=None):
    """Índice da medição cujo SEGMENTO passa mais perto de `xy` (mesmo referencial) —
    hit-test do excluir com botão-direito. `None` se a lista for vazia ou se a mais
    próxima estiver além de `max_dist`."""
    best_i, best_d = None, float("inf")
    for i, (a, b) in enumerate(measures):
        d = _dist_point_seg(xy, a, b)
        if d < best_d:
            best_i, best_d = i, d
    if max_dist is not None and best_d > max_dist:
        return None
    return best_i
