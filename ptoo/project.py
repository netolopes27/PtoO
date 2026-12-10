#!/usr/bin/env python3
# =============================================================================
# project.py — o arquivo de projeto `<nome>.ptoo.json` (design.md §Projeto)
# -----------------------------------------------------------------------------
# Na v1 os parâmetros viviam na linha de comando e só o ajuste manual ia para o
# sidecar `.adjust.json`. O projeto da v2 guarda TUDO o que refaz a sessão:
#   - a imagem (caminho relativo ao projeto — a pasta pode mudar de lugar inteira);
#   - os parâmetros completos (Params) e as restrições (giro, pins, segmentos fixos);
#   - a curva editada, quando houver (inclui as edições livres: abrir o projeto
#     mostra exatamente a curva que estava na tela quando ele foi salvo);
#   - o SVG gravado junto e as métricas dele (referência para quem só lê o arquivo,
#     ex.: um agente via MCP);
#   - o formato e a versão (um projeto mais novo que este código é recusado).
# O importador do `.adjust.json` da v1 (F4.2) tem o formato copiado aqui, sem importar a v1.
# =============================================================================

import json
import math
import os
from dataclasses import dataclass

from ptoo.pipeline import Edits, Params

FORMAT = "ptoo-project"
VERSION = 1
SUFFIX = ".ptoo.json"
V1_SUFFIX = ".adjust.json"


class ProjectError(Exception):
    """Erro de projeto com código estável (vira SessionError na sessão)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def is_project_path(path):
    return str(path).lower().endswith(SUFFIX)


def project_path(image_path):
    """`foto.jpg` → `foto.ptoo.json` (ao lado da imagem)."""
    return os.path.splitext(image_path)[0] + SUFFIX


def _rel(path, base_dir):
    """Caminho relativo à pasta do projeto (absoluto se estiver em outro drive)."""
    try:
        return os.path.relpath(path, base_dir).replace(os.sep, "/")
    except ValueError:
        return os.path.abspath(path)


def _abs(path, base_dir):
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(base_dir, path))


@dataclass
class Project:
    image: str                  # caminho absoluto da imagem
    name: str
    params: Params
    edits: Edits
    curve: dict | None = None   # EditCurve.to_json() da curva editada (None = a ajustada)
    free_edits: int = 0
    svg: str | None = None      # caminho absoluto do SVG gravado com o projeto
    metrics: dict | None = None

    def to_json(self, base_dir):
        doc = {"format": FORMAT, "version": VERSION, "name": self.name,
               "image": _rel(self.image, base_dir), "params": self.params.to_json(),
               "edits": self.edits.to_json()}
        if self.curve is not None:
            doc["curve"] = self.curve
            doc["free_edits"] = int(self.free_edits)
        if self.svg:
            doc["svg"] = _rel(self.svg, base_dir)
        if self.metrics is not None:
            doc["metrics"] = self.metrics
        return doc

    @classmethod
    def from_json(cls, doc, base_dir, where="project"):
        if not isinstance(doc, dict) or doc.get("format") != FORMAT:
            raise ProjectError("bad_project", f"{where}: not a PtoO project file")
        ver = doc.get("version")
        if not isinstance(ver, int) or ver < 1:
            raise ProjectError("bad_project", f"{where}: missing or invalid format version")
        if ver > VERSION:
            raise ProjectError("bad_project", f"{where}: made by a newer PtoO (project format "
                                              f"{ver}, this version reads up to {VERSION})")
        try:
            image = doc["image"]
            if not isinstance(image, str) or not image:
                raise ValueError("image path is missing")
            params = Params.from_json(doc.get("params"))
            edits = Edits.from_json(doc.get("edits"))
            curve = doc.get("curve")
            if curve is not None:
                _check_curve(curve)
            svg = doc.get("svg")
            return cls(image=_abs(image, base_dir),
                       name=str(doc.get("name") or os.path.splitext(os.path.basename(image))[0]),
                       params=params, edits=edits, curve=curve,
                       free_edits=int(doc.get("free_edits", 0)),
                       svg=_abs(svg, base_dir) if svg else None, metrics=doc.get("metrics"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectError("bad_project", f"{where}: {exc}") from None


def _check_curve(curve):
    """Validação estrutural da curva guardada (a sessão confia nela ao reabrir)."""
    nodes, tan, cubics = curve["nodes"], curve["tan"], curve["cubics"]
    n = len(nodes)
    if n < 3 or len(tan) != n or len(cubics) != n:
        raise ValueError("curve: nodes, tangents and cubics must have the same length (>= 3)")
    for b in cubics:
        if len(b) != 4:
            raise ValueError("curve: every cubic needs 4 points")
        for p in b:
            if len(p) != 2 or not all(math.isfinite(float(v)) for v in p):
                raise ValueError("curve: points must be finite [x, y]")
    for key in ("lines", "pinned", "sticky"):
        if any(not isinstance(i, int) or not 0 <= i < n for i in curve.get(key, ())):
            raise ValueError(f"curve: {key} has an index out of range")


def save_project(path, project):
    """Grava o projeto (troca atômica: um projeto pela metade nunca fica no disco)."""
    path = os.path.abspath(path)
    base = os.path.dirname(path)
    text = json.dumps(project.to_json(base), indent=1, ensure_ascii=False) + "\n"
    tmp = path + ".tmp"
    try:
        os.makedirs(base, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError as exc:
        raise ProjectError("write_failed", f"cannot write {path}: {exc}") from None
    return path


def load_project(path):
    """Lê um projeto. Erros: project_not_found, bad_project."""
    path = os.path.abspath(path)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        raise ProjectError("project_not_found", f"cannot read project: {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProjectError("bad_project", f"{path}: not a readable project ({exc})") from None
    return Project.from_json(doc, os.path.dirname(path), where=path)


# ----------------------------------------------------------------------------- v1
# Sidecar `.adjust.json` da v1: {"rot_deg", "pan_mm", "center", "pins", "segments"}
# (pins = pontos fixos em mm; segments = {a, b, line, cubic}). Os parâmetros não
# estavam nele — viviam na linha de comando.

def v1_adjust_path(image_path):
    """`foto.jpg` → `foto.adjust.json` (onde a v1 gravava o sidecar)."""
    return os.path.splitext(image_path)[0] + V1_SUFFIX


def edits_from_v1_adjust(doc, where="v1 adjustment"):
    """Sidecar da v1 (dict) → (Edits, notas em inglês). O `pan_mm` é descartado: na v1
    ele não chegava ao SVG (design.md §Edições e reajuste), então ignorá-lo mantém a paridade."""
    if not isinstance(doc, dict):
        raise ProjectError("bad_project", f"{where}: not a v1 adjustment file")
    try:
        rot = float(doc.get("rot_deg", 0.0))
        pan = float(doc.get("pan_mm", 0.0))
        c = doc.get("center")
        center = (float(c[0]), float(c[1])) if c is not None else None
        pins = [(float(p[0]), float(p[1])) for p in (doc.get("pins") or [])]
        segments = [{"a": (float(s["a"][0]), float(s["a"][1])),
                     "b": (float(s["b"][0]), float(s["b"][1])),
                     "line": bool(s.get("line")),
                     "cubic": [(float(p[0]), float(p[1])) for p in s["cubic"]]}
                    for s in (doc.get("segments") or [])]
        if any(len(s["cubic"]) != 4 for s in segments):
            raise ValueError("every fixed segment needs a cubic with 4 points")
        if rot != 0.0 and center is None:
            raise ValueError("rot_deg without a rotation center")
        edits = Edits(rot_deg=rot, center=center if rot != 0.0 else None, pins=pins,
                      segments=segments)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise ProjectError("bad_project", f"{where}: {exc}") from None
    notes = []
    if pan != 0.0:
        notes.append(f"The v1 pan offset ({pan:g} mm) was ignored: it never changed the v1 SVG.")
    return edits, notes


def import_v1_adjust(path):
    """Lê um `.adjust.json` da v1 → (Edits, notas)."""
    path = os.path.abspath(path)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        raise ProjectError("project_not_found", f"cannot read {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProjectError("bad_project", f"{path}: not readable ({exc})") from None
    return edits_from_v1_adjust(doc, where=path)
