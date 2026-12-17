#!/usr/bin/env python3
# =============================================================================
# session.py — a ÚNICA API do PtoO v2 (design.md §Sessão)
# -----------------------------------------------------------------------------
# Os três adaptadores (app web, CLI de lote, MCP) falam só com esta classe; nenhum
# tem lógica própria de pipeline ou de edição. Entradas e saídas são serializáveis
# em JSON (dicts de números/strings/listas); imagens saem como bytes PNG; avisos
# saem estruturados (código + texto em inglês + dados).
#
# Estado de uma sessão:
#   - a imagem aberta e o seu Pipeline (cache por estágio — design.md §Pipeline);
#   - o último Result (curva AJUSTADA + métricas) e as restrições com que rodou;
#   - a curva EDITÁVEL (editcurve.EditCurve), que nasce da ajustada na primeira
#     edição (ou já no run, se houver restrições) e passa a ser a curva corrente
#     (WYSIWYG: o SVG salvo é exatamente ela);
#   - o histórico de desfazer/refazer das edições.
#
# Edições × reajuste (design.md §Edições e reajuste): o que o usuário faz vira RESTRIÇÃO sempre que
# possível — nó reposicionado vira pin; endireitar fixa as duas pontas da reta;
# mexer numa alça fixa o nó e os vizinhos (os dois trechos saem literais). Um
# `run` sem `edits` explícito reaplica essas restrições; o que não é restrição
# (nó inserido e não movido, nó calculado excluído, espelhar) é recalculado — o
# estado conta essas "edições livres" para o app avisar antes de perdê-las.
#
# Projeto (design.md §Projeto): `save` grava o SVG E o `<nome>.ptoo.json` ao lado da imagem;
# `open_project` refaz a sessão inteira (parâmetros, restrições e a curva editada).
#
# Reserva: a IA é o método padrão; sem o modelo (sem rede na 1ª vez), `run` roda a
# segmentação da foto e avisa (`ai_fallback`) — num lugar só, para app, CLI e MCP.
# =============================================================================

import os

import cv2
import numpy as np

from ptoo import diag
from ptoo import editcore as E
from ptoo import editcurve as EC
from ptoo import holes as H
from ptoo import project as PR
from ptoo.contour import CONTAIN_COVERAGE
from ptoo.geom import bbox, flatten_beziers
from ptoo.imageio import decode_image, encode_png, load_photo, read_camera
from ptoo.pipeline import (Edits, Params, Pipeline, compute_metrics, cut_warning,
                           measure_warnings)
from ptoo.rectify import GridDetectionError
from ptoo.segment_ai import ModelUnavailableError
from ptoo.svg import _svg_from_cubics, render_check_overlay

HISTORY_MAX = 200


class SessionError(Exception):
    """Erro da API com código estável (os adaptadores mapeiam para HTTP/exit/MCP)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message

    def to_json(self):
        return {"code": self.code, "message": self.message}


def _xy(v, what="point"):
    try:
        x, y = v
        return (float(x), float(y))
    except (TypeError, ValueError):
        raise SessionError("bad_request", f"{what} must be [x, y] in mm (got {v!r})") from None


def _index(v, n, what="index"):
    if not isinstance(v, int) or isinstance(v, bool):
        raise SessionError("bad_request", f"{what} must be an integer (got {v!r})")
    if not -n <= v < n:
        raise SessionError("bad_request", f"{what} {v} is out of range (0..{n - 1})")
    return v % n


def _number(v, what):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise SessionError("bad_request", f"{what} must be a number (got {v!r})")
    return float(v)


def _rotate_segment(seg, deg, center):
    a, b = E.rotate_nodes([seg["a"], seg["b"]], deg, center)
    return {"a": a, "b": b, "line": seg["line"],
            "cubic": tuple(E.rotate_nodes(list(seg["cubic"]), deg, center))}


def _turned_axis(symmetry, rot_deg):
    """Eixo de simetria da peça no quadro desenhado, depois do giro manual (a simetria foi
    imposta ANTES dele): 90° troca vertical↔horizontal, 180° mantém; fora dos múltiplos de
    90° o eixo fica oblíquo e o editor (que só espelha em eixo vertical/horizontal) não tem
    eixo → None."""
    if symmetry not in ("vertical", "horizontal"):
        return None
    k = round(rot_deg / 90.0)
    if abs(rot_deg - 90.0 * k) > 1e-9:
        return None
    if k % 2:
        return "horizontal" if symmetry == "vertical" else "vertical"
    return symmetry


class Session:
    EDIT_OPS = ("move", "move_selection", "align", "insert", "delete", "straighten",
                "toggle_pin", "handle", "mirror", "holes", "reset", "undo", "redo")

    def __init__(self):
        self.image_path = None
        self.name = None
        self.project_path = None
        self._pipeline = None
        self._result = None
        self._holes = ()            # furos (x, y, d) no referencial da segmentação
        self._clear_edit_state()

    def _clear_edit_state(self):
        self._curve = None          # EditCurve ou None (= a curva ajustada, intocada)
        self._free = 0              # edições livres (não sobrevivem a um reajuste)
        self._run_curve = None      # a curva como saiu do último run (ainda não editada)
        self._extra_pins = []       # pins do run que não caíram em nenhum nó
        self._run_notices = []      # avisos da sessão sobre o último run (ex.: ai_fallback)
        self._undo = []             # [(curve|None, free, holes)]
        self._redo = []

    # ------------------------------------------------------------------ abrir
    def open(self, path, name=None):
        """Abre uma imagem (foto ou scan do traço) sobre a base de calibração."""
        try:
            img, camera = load_photo(path)
        except FileNotFoundError:
            raise SessionError("image_not_found", f"cannot read image: {path}") from None
        return self._set_image(img, os.path.abspath(path),
                               name or os.path.splitext(os.path.basename(path))[0], camera)

    def open_bytes(self, data, name="outline"):
        """Abre uma imagem recebida em bytes (upload do app): não há caminho em disco,
        então salvar exige um destino explícito."""
        try:
            img = decode_image(data)
        except ValueError:
            raise SessionError("bad_image", f"{name}: not a readable image") from None
        return self._set_image(img, None, os.path.splitext(os.path.basename(name))[0]
                               or "outline", read_camera(data))

    def _set_image(self, img, path, name, camera=None):
        self.image_path = path
        self.name = name
        self.project_path = None
        self._pipeline = Pipeline(img, camera=camera)
        self._result = None
        self._holes = ()
        self._clear_edit_state()
        h, w = img.shape[:2]
        return {"image": self.image_path, "name": self.name, "size_px": [w, h]}

    def open_path(self, path):
        """Abre o que o usuário apontou: um projeto, ou uma imagem — e, se a imagem já tem
        projeto ao lado, o projeto (a sessão volta como estava). Devolve
        {"kind": "project"|"image", "state"|"info"}."""
        if PR.is_project_path(path):
            return {"kind": "project", "state": self.open_project(path)}
        pj = PR.project_path(path)
        if os.path.isfile(path) and os.path.isfile(pj):
            return {"kind": "project", "state": self.open_project(pj)}
        return {"kind": "image", "info": self.open(path)}

    def load(self, path, params=None):
        """Abre e roda: um projeto (ou imagem com projeto ao lado) volta como estava, com
        `params` (parcial) por cima; uma imagem nova roda nos defaults + `params`. Devolve
        ("project"|"image", state)."""
        got = self.open_path(path)
        if got["kind"] == "project":
            st = self.run(self._result.params.replace(**params)) if params else got["state"]
            return "project", st
        return "image", self.run(params or {})

    def open_project(self, path):
        """Abre um `.ptoo.json`: a imagem dele, roda com os parâmetros e restrições dele e
        restaura a curva editada que estava na tela quando ele foi salvo."""
        try:
            pj = PR.load_project(path)
        except PR.ProjectError as e:
            raise SessionError(e.code, e.message) from None
        if not os.path.isfile(pj.image):
            raise SessionError("image_not_found", f"the project's image is missing: {pj.image}")
        self.open(pj.image, name=pj.name)
        self._holes = pj.holes
        self.run(pj.params, pj.edits)
        if pj.curve is not None and self._result.cubics:
            self._curve = EC.EditCurve.from_json(pj.curve)
            self._free = pj.free_edits
        self.project_path = os.path.abspath(path)
        return self.state()

    def default_project_path(self):
        """Onde o projeto vai: o já aberto, ou ao lado da imagem (None se veio por upload)."""
        if self.project_path:
            return self.project_path
        return PR.project_path(self.image_path) if self.image_path else None

    def default_svg_path(self):
        """Onde o SVG vai por padrão: ao lado da imagem (None se ela veio por upload)."""
        if not self.image_path:
            return None
        return os.path.splitext(self.image_path)[0] + ".svg"

    def _need_pipeline(self):
        if self._pipeline is None:
            raise SessionError("no_image", "no image is open")

    def _need_result(self):
        if self._result is None:
            raise SessionError("not_run", "run the pipeline first")

    # ------------------------------------------------------------------ rodar
    def run(self, params=None, edits=None):
        """Roda o pipeline. `params`/`edits` em JSON (dict parcial) ou objetos.

        Sem `edits`, reaplica as restrições correntes (giro + pins + segmentos fixos
        da curva editada, ou as do último run) — é o reajuste do design.md §Edições e reajuste. `edits={}`
        roda sem nenhuma restrição."""
        self._need_pipeline()
        try:
            p = params if isinstance(params, Params) else Params.from_json(params)
            if edits is None:
                e = self._constraints() if self._result is not None else Edits()
            else:
                e = edits if isinstance(edits, Edits) else Edits.from_json(edits)
        except (TypeError, ValueError) as exc:
            raise SessionError("bad_params", str(exc)) from None
        notices = []
        try:
            try:
                res = self._pipeline.run(p, e)
            except ModelUnavailableError as exc:       # reserva: a foto, com aviso
                res = self._pipeline.run(p.replace(method="photo", ai_points=()), e)
                notices.append(diag.Notice(
                    "ai_fallback", f"AI model unavailable ({exc}); ran the photo "
                    "segmentation instead.", {}))
        except GridDetectionError as exc:
            raise SessionError("grid_not_found", str(exc)) from None
        self._result = res
        self._clear_edit_state()
        self._run_notices = notices
        if (e.pins or e.segments) and res.cubics:
            self._curve = self._curve_from_result(res)
        return self.state()

    def _curve_from_result(self, res):
        """Curva editável da saída do ajuste com as restrições À MOSTRA, sem mexer na
        geometria (WYSIWYG: o SVG continua sendo exatamente a saída do ajuste): pin que
        cai num nó marca o nó; trecho reto fixo volta a ser reta. Desde a F7.3 todo pin é
        nó exato da saída (pontas de segmento pela costura, pins soltos por
        `constraints.emit_lone_pins`); um pin fora dos nós (só se a curva sumir, por
        exemplo) fica guardado à parte e continua valendo como restrição."""
        curve = EC.from_cubics(res.cubics)
        pinned, extra = set(), []
        for p in res.edits.pins:
            i = min(range(len(curve.nodes)), key=lambda k: (curve.nodes[k][0] - p[0]) ** 2
                    + (curve.nodes[k][1] - p[1]) ** 2)
            q = curve.nodes[i]
            if abs(q[0] - p[0]) <= 1e-6 and abs(q[1] - p[1]) <= 1e-6:
                pinned.add(i)
            else:
                extra.append(p)
        curve.pinned = pinned
        curve.lines = set(E.lines_from_segments(curve.nodes, res.edits.segments_for_constraints()))
        self._extra_pins = extra
        self._run_curve = curve
        return curve

    @property
    def result(self):
        return self._result

    # ------------------------------------------------------------------ curva corrente
    @property
    def cubics(self):
        """A curva CORRENTE: a editável, se houver; senão a ajustada."""
        self._need_result()
        return self._curve.cubics if self._curve else self._result.cubics

    def metrics(self):
        self._need_result()
        r = self._result
        if not self._curve:
            return dict(r.metrics)
        m = compute_metrics(self._curve.cubics, r.silhouette, r.silhouette_ref,
                            r.params, r.fit_report, r.humble_report, r.silhouette_seen)
        m["edited"] = True
        return m

    def _symmetry(self):
        """Eixo de simetria da detecção (fixo: não anda com as edições de nós; gira com a
        peça no giro manual) e se as edições estão espelhadas agora (pareamento canônico dos
        nós válido em torno dele)."""
        r = self._result
        axis = _turned_axis(r.params.symmetry, r.edits.rot_deg)
        if axis is None or not r.silhouette:
            return None, None, False
        x0, y0, x1, y1 = bbox(r.silhouette)
        c = 0.5 * (x0 + x1) if axis == "vertical" else 0.5 * (y0 + y1)
        nodes = self._curve.nodes if self._curve else E.nodes_from_cubics(r.cubics)
        return axis, c, len(nodes) >= 3 and E.sym_check_pairing(nodes, axis, c)

    def state(self):
        """Tudo que um cliente precisa para desenhar, editar e julgar a curva corrente."""
        self._need_result()
        r = self._result
        m = self.metrics()
        notices = [n.to_json() for n in list(r.notices) + list(self._run_notices)]
        if self._curve and m["contain"] < CONTAIN_COVERAGE:
            notices.append(diag.Notice(
                "pocket_undercontained",
                f"The edited outline does not fully contain the part (contains "
                f"{m['contain']:.4f} < {CONTAIN_COVERAGE:.2f}).",
                {"contain": round(m["contain"], 4), "limit": CONTAIN_COVERAGE}).to_json())
        cut = cut_warning(m, r.params.symmetry) if self._curve else None
        if cut:
            notices.append(diag.Notice("pocket_cuts_part", cut[0], cut[1]).to_json())
        for msg, data in (measure_warnings(m, r.params) if self._curve else ()):
            notices.append(diag.Notice("pocket_smaller_than_measured", msg, data).to_json())
        cub = self.cubics
        holes = self.holes()
        notices += self._hole_notices(holes, cub)
        axis, c, active = self._symmetry()
        doc = {"name": self.name, "image": self.image_path,
               "params": r.params.to_json(), "edits": r.edits.to_json(),
               "mm_per_px": r.mm_per_px, "level_deg": r.level_deg,
               "rectified_size_px": [int(r.rectified.shape[1]), int(r.rectified.shape[0])],
               "silhouette": [[round(float(x), 3), round(float(y), 3)]
                              for (x, y) in r.silhouette],
               "cubics": [[[float(x), float(y)] for (x, y) in b] for b in cub],
               "nodes": [[float(b[0][0]), float(b[0][1])] for b in cub],
               "lines": sorted(self._curve.lines) if self._curve else [],
               "pinned": sorted(self._curve.pinned) if self._curve else [],
               "extra_pins": [list(p) for p in self._extra_pins] if self._curve else [],
               "metrics": m, "notices": notices, "edited": bool(self._curve),
               "holes": [[round(x, 4), round(y, 4), d] for x, y, d in holes],
               "free_edits": self._free, "can_undo": bool(self._undo),
               "can_redo": bool(self._redo),
               "symmetry": {"axis": axis, "c": c, "active": active},
               "project": self.project_path,
               "ai": r.ai_report,
               "camera": (None if r.camera is None else
                          {**r.camera, "nadir_mm": list(r.segment_to_display_mm(
                              r.camera["nadir_mm"]))}),
               "parallax": r.parallax,
               "base_refs": r.base_refs,
               "precision": r.precision,
               "ai_points": [[*r.segment_to_display_mm(q[:2]), q[2]]
                             for q in r.params.ai_points] if r.params.method == "ai" else [],
               "height_points": [[*r.segment_to_display_mm(q[:2]), q[2]]
                                 for q in r.params.height_points]}
        if self._curve:
            doc["curve"] = self._curve.to_json()       # o editor.js re-traça a partir dela
        return doc

    # ------------------------------------------------------------------ imagens
    def rectified_png(self):
        self._need_result()
        return encode_png(self._result.rectified)

    def overlay_png(self):
        """Overlay da segmentação (contorno da máscara) — o "Mask overlay" do app."""
        self._need_result()
        return encode_png(self._result.overlay())

    def check_overlay_png(self):
        """Overlay de conferência do que se salva: a curva CORRENTE sobre a foto (F4.4)."""
        self._need_result()
        r = self._result
        flags = (r.humble_report or {}).get("flag_runs_px")
        return encode_png(render_check_overlay(r.rectified, r.mask, self.cubics,
                                               r.mm_per_px, flags, holes=self.holes()))

    def default_overlay_path(self, svg_path):
        """`pasta/peça.svg` → `pasta/_overlay_peça.png` (mesmo nome que a CLI usa)."""
        d, f = os.path.split(os.path.abspath(svg_path))
        return os.path.join(d, f"_overlay_{os.path.splitext(f)[0]}.png")

    # ------------------------------------------------------------------ editar
    def _current_curve(self):
        if self._curve is None:
            if not self._result.cubics:
                raise SessionError("empty_outline",
                                   "nothing to edit: the detection produced no outline")
            return EC.from_cubics(self._result.cubics)
        return self._curve

    def edit(self, op):
        """Aplica uma operação de edição e devolve o novo `state()`.

        op = {"op": nome, ...}; coordenadas em mm (referencial da silhueta):
          move {i, xy}          · move_selection {sel, xy}   · align {sel, axis}
          insert {segment, xy}  · delete {i}                 · straighten {i, j}
          toggle_pin {i}        · handle {i, side: in|out, xy}
          mirror {keep: low|high} (precisa de simetria V/H nos parâmetros)
          reset (volta à curva do último run) · undo · redo
        Com a simetria ativa, mover/inserir/excluir/endireitar agem no par espelhado."""
        self._need_result()
        if not isinstance(op, dict) or op.get("op") not in self.EDIT_OPS:
            raise SessionError("bad_request",
                               f"op must be one of {', '.join(self.EDIT_OPS)}")
        kind = op["op"]
        if kind in ("undo", "redo"):
            src, dst = (self._undo, self._redo) if kind == "undo" else (self._redo, self._undo)
            if not src:
                raise SessionError("nothing_to_" + kind, f"nothing to {kind}")
            dst.append((self._curve, self._free, self._holes))
            self._curve, self._free, self._holes = src.pop()
            return self.state()
        if kind == "holes":
            new_holes = self._parse_holes(op)
            self._undo.append((self._curve, self._free, self._holes))
            del self._undo[:-HISTORY_MAX]
            self._redo.clear()
            self._holes = new_holes
            return self.state()
        if kind == "reset":
            new_curve, free = (self._curve_from_result(self._result)
                               if (self._result.edits.pins or self._result.edits.segments)
                               else None), 0
        else:
            try:
                new_curve, free = self._apply(kind, op, self._current_curve())
            except ValueError as exc:
                raise SessionError("bad_request", str(exc)) from None
        self._undo.append((self._curve, self._free, self._holes))
        del self._undo[:-HISTORY_MAX]
        self._redo.clear()
        self._curve, self._free = new_curve, self._free + free if kind != "reset" else 0
        return self.state()

    # ------------------------------------------------------------------ furos
    def _parse_holes(self, op):
        """op holes {holes: [[x, y, d]] (tela), snap?} → furos no referencial da
        segmentação. `snap` (true = todos, ou a lista dos índices) centra o furo no que a
        foto mostra perto dele."""
        try:
            holes = H.parse(op.get("holes"))
        except ValueError as exc:
            raise SessionError("bad_request", str(exc)) from None
        r = self._result
        snap = op.get("snap", False)
        if snap is True:
            which = set(range(len(holes)))
        elif snap in (False, None):
            which = set()
        elif isinstance(snap, list) and all(isinstance(k, int) and not isinstance(k, bool)
                                            and 0 <= k < len(holes) for k in snap):
            which = set(snap)
        else:
            raise SessionError("bad_request", "snap must be true, false or a list of hole "
                                              "indexes")
        mmpp = r.mm_per_px
        snapped = []
        for k, (x, y, d) in enumerate(holes):
            c = (H.snap_px(r.rectified, (x / mmpp, -y / mmpp), d / mmpp,
                           H.SNAP_SEARCH_MM / mmpp) if k in which else None)
            snapped.append((c[0] * mmpp, -c[1] * mmpp, d) if c else (x, y, d))
        holes = snapped
        out = []
        for x, y, d in holes:
            sx, sy = r.display_to_segment_mm((x, y))
            out.append((float(sx), float(sy), d))
        return tuple(out)

    def holes(self):
        """Os furos como se veem (após nível e giro): [(x, y, d)] em mm."""
        self._need_result()
        r = self._result
        return [(*(float(v) for v in r.segment_to_display_mm((x, y))), d)
                for x, y, d in self._holes]

    def _hole_notices(self, holes, cubics):
        """Furo que não cabe inteiro dentro do pocket (o corte sairia dele)."""
        if not holes or not cubics:
            return []
        poly = np.asarray(flatten_beziers(cubics), np.float32).reshape(-1, 1, 2)
        out = []
        for k, (x, y, d) in enumerate(holes):
            depth = cv2.pointPolygonTest(poly, (float(x), float(y)), True)
            if depth < d / 2:
                out.append(diag.Notice(
                    "hole_outside_pocket",
                    f"Hole {k} (diameter {d:g} mm at {x:.2f}, {y:.2f}) is not fully inside "
                    f"the pocket.", {"hole": k, "depth_mm": round(float(depth), 3)}).to_json())
        return out

    def _apply(self, kind, op, c):
        """Uma operação sobre a curva `c` → (curva nova, nº de edições livres)."""
        nodes, lines, pinned = c.nodes, set(c.lines), set(c.pinned)
        n = len(nodes)
        axis, ax_c, sym = self._symmetry()
        if kind == "move":
            i = _index(op.get("i"), n, "i")
            xy = _xy(op.get("xy"))
            if sym:
                new = E.move_node_sym(nodes, i, xy, axis, ax_c)
                pinned.update((i, E.mirror_index(i, n)))
            else:
                new = E.move_node(nodes, i, xy)
                pinned.add(i)
            return EC.rebuild(c, new, lines, pinned=pinned), 0
        if kind == "move_selection":
            sel = [_index(i, n, "sel item") for i in op.get("sel") or []]
            new = E.move_selection(nodes, sel, _xy(op.get("xy")))
            return EC.rebuild(c, new, lines, pinned=pinned | set(sel)), 0
        if kind == "align":
            sel = [_index(i, n, "sel item") for i in op.get("sel") or []]
            if op.get("axis") not in ("vertical", "horizontal"):
                raise SessionError("bad_request", "axis must be vertical or horizontal")
            if len(sel) < 2:
                raise SessionError("bad_request", "align needs at least two nodes")
            new = E.align_selection(nodes, sel, op["axis"])
            return EC.rebuild(c, new, lines, pinned=pinned | set(sel)), 0
        if kind == "insert":
            k = _index(op.get("segment"), n, "segment")
            xy = _xy(op.get("xy"))
            if sym:
                new, lines2 = E.insert_node_sym(nodes, lines, k, xy, axis, ax_c)
            else:
                new, lines2 = E.insert_node(nodes, k, xy), E.remap_lines_insert(lines, k)
            pinned2 = E.pin_inserted_nodes(nodes, new, E.remap_pinned(nodes, pinned, new))
            added = [i for i, p in enumerate(new) if p not in set(nodes)]
            free = sum(1 for i in added if i not in pinned2)
            return EC.rebuild(c, new, lines2, pinned=pinned2), free
        if kind == "delete":
            i = _index(op.get("i"), n, "i")
            if sym:
                new, lines2 = E.delete_node_sym(nodes, lines, i, axis, ax_c)
            else:
                new = E.delete_node(nodes, i) if n > 3 else list(nodes)
                lines2 = E.remap_lines_delete(lines, i, n) if n > 3 else lines
            if len(new) == n:
                raise SessionError("min_nodes", "an outline needs at least 3 nodes")
            gone = [p for p in nodes if p not in set(new)]
            free = sum(1 for p in gone if nodes.index(p) not in pinned)
            return EC.rebuild(c, new, lines2, pinned=E.remap_pinned(nodes, pinned, new)), free
        if kind == "straighten":
            i = _index(op.get("i"), n, "i")
            j = _index(op.get("j"), n, "j")
            if sym:
                new, lines2, seg = E.straighten_between_sym(nodes, lines, i, j, axis, ax_c)
            else:
                new, lines2, seg = E.straighten_between(nodes, lines, i, j)
            if seg is None:
                raise SessionError("bad_request", "straighten needs two different nodes "
                                   "and must leave at least 3 nodes")
            pinned2 = E.remap_pinned(nodes, pinned, new)
            old_lines = {(nodes[k], nodes[(k + 1) % n]) for k in lines}
            m = len(new)
            for k in lines2:                       # reta nova = trecho fixo (pontas pin)
                if (new[k], new[(k + 1) % m]) not in old_lines:
                    pinned2.update((k, (k + 1) % m))
            return EC.rebuild(c, new, lines2, pinned=pinned2), 0
        if kind == "toggle_pin":
            i = _index(op.get("i"), n, "i")
            out = c.copy()
            out.pinned = E.toggle_pin(pinned, i, n)
            return out, 0
        if kind == "handle":
            i = _index(op.get("i"), n, "i")
            side = op.get("side")
            if side not in ("in", "out"):
                raise SessionError("bad_request", "side must be in or out")
            out = EC.set_handle(c, i, side, _xy(op.get("xy")))
            out.pinned = pinned | {(i - 1) % n, i, (i + 1) % n}   # os 2 trechos ficam fixos
            return out, 0
        if kind == "mirror":
            if axis is None:
                if self._result.params.symmetry in ("vertical", "horizontal"):
                    raise SessionError("bad_request", "mirror needs the symmetry axis "
                                       "vertical or horizontal on screen: rotate by a "
                                       "multiple of 90°")
                raise SessionError("bad_request", "mirror needs a vertical or horizontal "
                                   "symmetry axis in the parameters")
            keep = op.get("keep")
            if keep not in ("low", "high"):
                raise SessionError("bad_request", "keep must be low or high")
            new, lines2 = E.mirror_contour(nodes, lines, axis, ax_c, keep=keep)
            if new is None:
                raise SessionError("bad_request", "cannot mirror: the outline crosses the "
                                   "axis more than twice")
            return EC.rebuild(c, new, lines2, pinned=E.remap_pinned(nodes, pinned, new)), 1
        raise SessionError("bad_request", f"unknown op {kind}")     # pragma: no cover

    # ------------------------------------------------------------------ restrições
    def _constraints(self):
        """Restrições correntes (objeto Edits): giro do último run + pins e segmentos
        fixos da curva editável (ou os do último run, se ela não existe)."""
        base = self._result.edits
        if not self._curve or self._curve is self._run_curve:   # nada editado: as do run
            return base
        c = self._curve
        pins = [c.nodes[i] for i in sorted(c.pinned)]
        pins += [p for p in self._extra_pins if p not in pins]
        segs = E.export_fixed_segments(c.nodes, c.pinned, c.lines, c.cubics)
        return Edits(rot_deg=base.rot_deg, center=base.center, pins=pins, segments=segs)

    def constraints(self):
        """Restrições correntes no formato JSON de `run(edits=…)`."""
        self._need_result()
        return self._constraints().to_json()

    def rotate(self, deg):
        """Giro manual ABSOLUTO (graus, + = anti-horário) da foto com a peça: refaz o
        pipeline girando foto e máscara juntas; pins e segmentos fixos giram junto."""
        self._need_result()
        deg = _number(deg, "deg")
        cur = self._constraints()
        delta = deg - cur.rot_deg
        if abs(delta) < 1e-12:
            return self.state()
        center = cur.center
        if center is None:                     # pivô = centro da curva, fixado no 1º giro
            x0, y0, x1, y1 = bbox([b[0] for b in self.cubics] or self._result.silhouette)
            center = (0.5 * (x0 + x1), 0.5 * (y0 + y1))
        e = Edits(rot_deg=deg, center=center if deg else None,
                  pins=E.rotate_nodes(list(cur.pins), delta, center),
                  segments=[_rotate_segment(s, delta, center)
                            for s in cur.segments_for_constraints()])
        return self.run(self._result.params, e)

    def set_ai_points(self, points, params=None):
        """Cliques da IA como o usuário os vê ([[x_mm, y_mm, rótulo]], após nível e giro):
        leva cada um ao referencial da segmentação e refaz com o método 'ai' (as
        restrições correntes são reaplicadas). `params` (dict parcial) = o painel."""
        self._need_result()
        try:
            base = (self._result.params if params is None else
                    params if isinstance(params, Params) else Params.from_json(params))
            seg = []
            for p in points or []:
                x, y = _xy(p[:2], "AI point")
                lab = p[2] if len(p) > 2 else 1
                if lab not in (0, 1, True, False):
                    raise ValueError("AI point label must be 1 (part) or 0 (not part)")
                sx, sy = self._result.display_to_segment_mm((x, y))
                seg.append((round(sx, 4), round(sy, 4), int(lab)))
            p = base.replace(method="ai", ai_points=tuple(seg))
        except (TypeError, ValueError, IndexError) as exc:
            raise SessionError("bad_params", str(exc)) from None
        return self.run(p)

    def set_height_points(self, points, params=None):
        """Pontos de altura (F8.4) como o usuário os vê ([[x_mm, y_mm, z_mm]], após nível e
        giro): leva cada um ao referencial da segmentação e refaz (o método não muda).
        `params` (dict parcial) = o painel."""
        self._need_result()
        try:
            base = (self._result.params if params is None else
                    params if isinstance(params, Params) else Params.from_json(params))
            if not isinstance(points, (list, tuple)):
                raise ValueError("height points must be a list of [x_mm, y_mm, z_mm]")
            seg = []
            for p in points:
                if len(p) != 3:
                    raise ValueError("a height point is [x_mm, y_mm, z_mm]")
                sx, sy = self._result.display_to_segment_mm((float(p[0]), float(p[1])))
                seg.append((round(sx, 4), round(sy, 4), float(p[2])))
            p = base.replace(height_points=tuple(seg))
        except (TypeError, ValueError, IndexError) as exc:
            raise SessionError("bad_params", str(exc)) from None
        return self.run(p)

    def clear_constraints(self):
        """Solta todos os pins e segmentos fixos (o giro fica) e refaz o ajuste."""
        self._need_result()
        base = self._result.edits
        return self.run(self._result.params, Edits(rot_deg=base.rot_deg, center=base.center))

    # ------------------------------------------------------------------ projeto
    def project(self, svg_path=None):
        """O projeto da sessão corrente (objeto project.Project)."""
        self._need_result()
        if not self.image_path:
            raise SessionError("no_path", "a project needs the image on disk "
                                          "(this one was uploaded)")
        r = self._result
        return PR.Project(image=self.image_path, name=self.name or "outline", params=r.params,
                          edits=self._constraints(),
                          curve=(self._curve.to_json() if self._curve is not None
                                 and self._curve is not self._run_curve else None),
                          free_edits=self._free, svg=svg_path, metrics=self.metrics(),
                          holes=self._holes)

    def save_project(self, path=None, svg_path=None):
        path = path or self.default_project_path()
        try:
            out = PR.save_project(path, self.project(svg_path))
        except PR.ProjectError as e:
            raise SessionError(e.code, e.message) from None
        self.project_path = out
        return {"project": out}

    def save(self, path=None, name=None, project=True, overlay=True):
        """Salvar do app: o SVG (a curva da tela), o overlay de conferência ao lado dele e,
        se a imagem está em disco, o projeto."""
        path = path or self.default_svg_path()
        if not path:
            raise SessionError("no_path", "choose where to save the SVG (the image was uploaded)")
        info = self.save_svg(path, name=name)
        info["overlay"] = None
        if overlay and self.cubics:
            info["overlay"] = self.save_overlay(self.default_overlay_path(path))["path"]
        info["project"] = None
        if project and self.image_path:
            info.update(self.save_project(svg_path=info["path"]))
        return info

    # ------------------------------------------------------------------ salvar
    def svg(self, name=None):
        cub = self.cubics
        if not cub:
            raise SessionError("empty_outline", "nothing to save: the outline is empty")
        return _svg_from_cubics(cub, name or self.name or "outline", holes=self.holes())

    def save_svg(self, path, name=None):
        text = self.svg(name)
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        except OSError as exc:
            raise SessionError("write_failed", f"cannot write {path}: {exc}") from None
        return {"path": os.path.abspath(path), "beziers": len(self.cubics)}

    def save_overlay(self, path):
        """Grava o overlay de conferência (a curva corrente sobre a foto)."""
        self._need_result()
        data = self.check_overlay_png()
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
        except OSError as exc:
            raise SessionError("write_failed", f"cannot write {path}: {exc}") from None
        return {"path": os.path.abspath(path)}
