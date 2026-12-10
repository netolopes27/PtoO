#!/usr/bin/env python3
# =============================================================================
# session.py — a ÚNICA API do PtoO v2 (plano §4.5)
# -----------------------------------------------------------------------------
# Os três adaptadores (app web, CLI de lote, MCP) falam só com esta classe; nenhum
# tem lógica própria de pipeline ou de edição. Entradas e saídas são serializáveis
# em JSON (dicts de números/strings/listas); imagens saem como bytes PNG; avisos
# saem estruturados (código + texto em inglês + dados).
#
# Estado de uma sessão:
#   - a imagem aberta e o seu Pipeline (cache por estágio — §4.2);
#   - o último Result (curva AJUSTADA + métricas);
#   - a curva EDITADA (nós on-curve, trechos retos, nós fixados), que nasce da
#     ajustada no primeiro `edit` e passa a ser a curva corrente (WYSIWYG: o SVG
#     salvo é exatamente ela).
#
# `run` sempre recomeça da curva ajustada: as edições livres se perdem, as
# restrições (giro, pins, segmentos fixos) só sobrevivem se vierem em `edits` —
# `constraints()` devolve as da curva editada no formato que `run` aceita. A regra
# completa de reajuste com restrições é a F3.4.
# =============================================================================

import os

from ptoo import diag
from ptoo import editcore as E
from ptoo.contour import CONTAIN_COVERAGE
from ptoo.imageio import decode_image, encode_png, load_image
from ptoo.pipeline import Edits, Params, Pipeline, compute_metrics
from ptoo.rectify import GridDetectionError
from ptoo.svg import _svg_from_cubics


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


class Session:
    EDIT_OPS = ("move", "move_selection", "align", "insert", "delete", "straighten",
                "toggle_pin", "reset")

    def __init__(self):
        self.image_path = None
        self.name = None
        self._pipeline = None
        self._result = None
        self._edited = None        # {"nodes", "lines", "pinned", "cubics"} ou None

    # ------------------------------------------------------------------ abrir
    def open(self, path, name=None):
        """Abre uma imagem (foto ou scan do traço) sobre a base de calibração."""
        try:
            img = load_image(path)
        except FileNotFoundError:
            raise SessionError("image_not_found", f"cannot read image: {path}") from None
        return self._set_image(img, os.path.abspath(path),
                               name or os.path.splitext(os.path.basename(path))[0])

    def open_bytes(self, data, name="outline"):
        """Abre uma imagem recebida em bytes (upload do app): não há caminho em disco,
        então salvar exige um destino explícito."""
        try:
            img = decode_image(data)
        except ValueError:
            raise SessionError("bad_image", f"{name}: not a readable image") from None
        return self._set_image(img, None, os.path.splitext(os.path.basename(name))[0]
                               or "outline")

    def _set_image(self, img, path, name):
        self.image_path = path
        self.name = name
        self._pipeline = Pipeline(img)
        self._result = None
        self._edited = None
        h, w = img.shape[:2]
        return {"image": self.image_path, "name": self.name, "size_px": [w, h]}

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
        """Roda o pipeline. `params`/`edits` em JSON (dict parcial) ou objetos."""
        self._need_pipeline()
        try:
            p = params if isinstance(params, Params) else Params.from_json(params)
            e = edits if isinstance(edits, Edits) else Edits.from_json(edits)
        except (TypeError, ValueError) as exc:
            raise SessionError("bad_params", str(exc)) from None
        try:
            res = self._pipeline.run(p, e)
        except GridDetectionError as exc:
            raise SessionError("grid_not_found", str(exc)) from None
        self._result = res
        self._edited = None
        return self.state()

    @property
    def result(self):
        return self._result

    # ------------------------------------------------------------------ curva corrente
    @property
    def cubics(self):
        """A curva CORRENTE: a editada, se houver; senão a ajustada."""
        self._need_result()
        return self._edited["cubics"] if self._edited else self._result.cubics

    def metrics(self):
        self._need_result()
        r = self._result
        if not self._edited:
            return dict(r.metrics)
        m = compute_metrics(self._edited["cubics"], r.silhouette, r.silhouette_ref,
                            r.params, r.fit_report, r.humble_report)
        m["edited"] = True
        return m

    def state(self):
        """Tudo que um cliente precisa para desenhar e julgar a curva corrente."""
        self._need_result()
        r = self._result
        m = self.metrics()
        notices = [n.to_json() for n in r.notices]
        if self._edited and m["mode"] == "pocket" and m["contain"] < CONTAIN_COVERAGE:
            notices.append(diag.Notice(
                "pocket_undercontained",
                f"The edited outline does not fully contain the part (contains "
                f"{m['contain']:.4f} < {CONTAIN_COVERAGE:.2f}).",
                {"contain": round(m["contain"], 4), "limit": CONTAIN_COVERAGE}).to_json())
        doc = {"name": self.name, "image": self.image_path,
               "params": r.params.to_json(), "edits": r.edits.to_json(),
               "mm_per_px": r.mm_per_px, "level_deg": r.level_deg,
               "rectified_size_px": [int(r.rectified.shape[1]), int(r.rectified.shape[0])],
               "silhouette": [[round(float(x), 3), round(float(y), 3)]
                              for (x, y) in r.silhouette],
               "cubics": [[[float(x), float(y)] for (x, y) in b] for b in self.cubics],
               "metrics": m, "notices": notices, "edited": bool(self._edited)}
        if self._edited:
            ed = self._edited
            doc["nodes"] = [list(p) for p in ed["nodes"]]
            doc["lines"] = sorted(ed["lines"])
            doc["pinned"] = sorted(ed["pinned"])
        return doc

    # ------------------------------------------------------------------ imagens
    def rectified_png(self):
        self._need_result()
        return encode_png(self._result.rectified)

    def overlay_png(self):
        self._need_result()
        return encode_png(self._result.overlay())

    # ------------------------------------------------------------------ editar
    def _start_edit(self):
        if self._edited is None:
            if not self._result.cubics:
                raise SessionError("empty_outline",
                                   "nothing to edit: the detection produced no outline")
            nodes = E.nodes_from_cubics(self._result.cubics)
            self._edited = {"nodes": nodes, "lines": set(), "pinned": set(),
                            "cubics": list(self._result.cubics)}
        return self._edited

    def edit(self, op):
        """Aplica uma operação de edição de nós e devolve o novo `state()`.

        op = {"op": nome, ...}; coordenadas em mm (referencial da silhueta):
          move {i, xy}            · move_selection {sel, xy}  · align {sel, axis}
          insert {segment, xy}    · delete {i}                · straighten {i, j}
          toggle_pin {i}          · reset
        Como na v1, todo nó REPOSICIONADO vira pin (restrição para o reajuste)."""
        self._need_result()
        if not isinstance(op, dict) or op.get("op") not in self.EDIT_OPS:
            raise SessionError("bad_request",
                               f"op must be one of {', '.join(self.EDIT_OPS)}")
        kind = op["op"]
        if kind == "reset":
            self._edited = None
            return self.state()
        ed = self._start_edit()
        nodes, lines, pinned = ed["nodes"], set(ed["lines"]), set(ed["pinned"])
        n = len(nodes)
        if kind == "move":
            i = _index(op.get("i"), n, "i")
            nodes = E.move_node(nodes, i, _xy(op.get("xy")))
            pinned.add(i)
        elif kind == "move_selection":
            sel = [_index(i, n, "sel item") for i in op.get("sel") or []]
            nodes = E.move_selection(nodes, sel, _xy(op.get("xy")))
            pinned.update(sel)
        elif kind == "align":
            sel = [_index(i, n, "sel item") for i in op.get("sel") or []]
            if op.get("axis") not in ("vertical", "horizontal"):
                raise SessionError("bad_request", "axis must be vertical or horizontal")
            nodes = E.align_selection(nodes, sel, op["axis"])
            if len(sel) >= 2:
                pinned.update(sel)
        elif kind == "insert":
            j = _index(op.get("segment"), n, "segment")
            old = nodes
            nodes = E.insert_node(nodes, j, _xy(op.get("xy")))
            lines = E.remap_lines_insert(lines, j)
            pinned = E.remap_pinned(old, pinned, nodes)
            pinned = E.pin_inserted_nodes(old, nodes, pinned)
        elif kind == "delete":
            i = _index(op.get("i"), n, "i")
            if n <= 3:
                raise SessionError("min_nodes", "an outline needs at least 3 nodes")
            old = nodes
            nodes = E.delete_node(nodes, i)
            lines = E.remap_lines_delete(lines, i, n)
            pinned = E.remap_pinned(old, pinned, nodes)
        elif kind == "straighten":
            i = _index(op.get("i"), n, "i")
            j = _index(op.get("j"), n, "j")
            old = nodes
            nodes, lines, seg = E.straighten_between(nodes, lines, i, j)
            if seg is None:
                raise SessionError("bad_request", "straighten needs two different nodes "
                                   "and must leave at least 3 nodes")
            pinned = E.remap_pinned(old, pinned, nodes)
        elif kind == "toggle_pin":
            i = _index(op.get("i"), n, "i")
            pinned = E.toggle_pin(pinned, i, n)
        cubics = E.cubics_through_nodes(nodes, frozenset(lines))
        self._edited = {"nodes": nodes, "lines": set(lines), "pinned": set(pinned),
                        "cubics": cubics}
        return self.state()

    def constraints(self):
        """Restrições da curva corrente no formato de `run(edits=…)`: o giro do último
        run + pins (nós fixados) + segmentos fixos (trechos entre dois pins)."""
        self._need_result()
        base = self._result.edits
        if not self._edited:
            return base.to_json()
        ed = self._edited
        nodes = ed["nodes"]
        pins = [nodes[i] for i in sorted(ed["pinned"])]
        segs = E.export_fixed_segments(nodes, ed["pinned"], ed["lines"], ed["cubics"])
        return Edits(rot_deg=base.rot_deg, center=base.center, pins=pins,
                     segments=segs).to_json()

    # ------------------------------------------------------------------ salvar
    def svg(self, name=None):
        cub = self.cubics
        if not cub:
            raise SessionError("empty_outline", "nothing to save: the outline is empty")
        return _svg_from_cubics(cub, name or self.name or "outline")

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
        self._need_result()
        data = self.overlay_png()
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)
        except OSError as exc:
            raise SessionError("write_failed", f"cannot write {path}: {exc}") from None
        return {"path": os.path.abspath(path)}
