#!/usr/bin/env python3
# =============================================================================
# project.py — o arquivo de projeto `<nome>.ptoo.json` (design.md §Projeto)
# -----------------------------------------------------------------------------
# O projeto guarda TUDO o que refaz a sessão:
#   - a imagem (caminho relativo ao projeto — a pasta pode mudar de lugar inteira);
#   - os parâmetros completos (Params) e as restrições (giro, pins, segmentos fixos);
#   - a curva editada, quando houver (inclui as edições livres: abrir o projeto
#     mostra exatamente a curva que estava na tela quando ele foi salvo);
#   - os furos de parafuso [x, y, d], no referencial da segmentação (seguem um giro);
#   - o SVG gravado junto e as métricas dele (referência para quem só lê o arquivo,
#     ex.: um agente via MCP);
#   - o formato e a versão (um projeto mais novo que este código é recusado).
# Parâmetros que saíram do código (REMOVED_PARAMS) são ignorados ao ler.
# =============================================================================

import json
import math
import os
from dataclasses import dataclass

from ptoo import holes as H
from ptoo.pipeline import Edits, Params

FORMAT = "ptoo-project"
VERSION = 1
SUFFIX = ".ptoo.json"
REMOVED_PARAMS = ("faithful", "simplify_mm")      # projetos antigos ainda os trazem
# F8.7: projeto sem `base_refs` é de antes da régua da folha e do anel — os pins, furos e a
# curva dele foram feitos no quadro só dos marcadores, que ele mantém
LEGACY_DEFAULTS = {"base_refs": "off"}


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
    holes: tuple = ()           # ((x, y, d), …) mm, referencial da segmentação

    def to_json(self, base_dir):
        doc = {"format": FORMAT, "version": VERSION, "name": self.name,
               "image": _rel(self.image, base_dir), "params": self.params.to_json(),
               "edits": self.edits.to_json()}
        if self.holes:
            doc["holes"] = [[round(x, 4), round(y, 4), d] for x, y, d in self.holes]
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
            raw = {k: v for k, v in (doc.get("params") or {}).items()
                   if k not in REMOVED_PARAMS}
            params = Params.from_json({**LEGACY_DEFAULTS, **raw})
            edits = Edits.from_json(doc.get("edits"))
            curve = doc.get("curve")
            if curve is not None:
                _check_curve(curve)
            svg = doc.get("svg")
            return cls(image=_abs(image, base_dir),
                       name=str(doc.get("name") or os.path.splitext(os.path.basename(image))[0]),
                       params=params, edits=edits, curve=curve,
                       free_edits=int(doc.get("free_edits", 0)),
                       svg=_abs(svg, base_dir) if svg else None, metrics=doc.get("metrics"),
                       holes=H.parse(doc.get("holes") or []))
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
