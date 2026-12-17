#!/usr/bin/env python3
# =============================================================================
# aibench.py — banco de testes da IA (F9.1)
# -----------------------------------------------------------------------------
# Mede a IA SEM cliques contra a peça de verdade, não contra a própria segmentação
# (o *Contains* e o corte máximo são cegos ao que a segmentação perdeu: o pi_down
# clássico cortava 3 mm dos USB com Contains 0,9998).
#
# Os dados ficam em bench/parts.json, uma entrada por peça:
#   image   foto (caminho a partir da raiz do repo)
#   params  ajustes por peça por cima dos defaults (a IA) ({} = só a foto)
#   refs    o que o pocket TEM que conter, no referencial da segmentação (mm, Y para
#           cima, a foto retificada antes de nível e giro):
#             {"kind": "point", "at": [x, y]}             um ponto da peça
#             {"kind": "rrect", "center": [x, y], "size": [w, h],
#              "angle_deg": a, "r": raio}                 uma região (ex.: a placa do Pi)
#           cada uma com "label" e, opcional, "tol" (mm; padrão = o limite do aviso de
#           corte, 0,3 mm). Pontos anotados na foto ficam ~1 mm para dentro da borda.
#   size    faixas aceitas do pocket SEM a folga (pocket − 2 × folga: a peça como o pocket
#           a vê; a folga sai da precisão de cada foto): {"w": [min, max], "h": [min, max]}
#           (opcional)
#   expect  "pass" ou "fail" (falha conhecida; "note" diz por quê)
#
# Uso (venv, a partir da raiz):
#   .venv/Scripts/python tests/aibench.py              # tabela das peças
#   .venv/Scripts/python tests/aibench.py trena --view # + imagem em scratch/aibench/out/
# Sai com 0 quando toda peça dá o esperado. test_aibench.py roda o mesmo com o modelo.
# =============================================================================

import dataclasses
import json
import math
import os
import sys
from dataclasses import dataclass, field

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from ptoo.contour import MAX_CUT_WARN_MM, max_cut           # noqa: E402
from ptoo.geom import flatten_beziers                       # noqa: E402
from ptoo.imageio import load_photo, write_image            # noqa: E402
from ptoo.pipeline import Params, Pipeline                  # noqa: E402

BENCH = os.path.join(ROOT, "bench", "parts.json")
OUT_DIR = os.path.join(ROOT, "scratch", "aibench", "out")
TOL_MM = MAX_CUT_WARN_MM
KINDS = ("point", "rrect")


@dataclass
class Ref:
    label: str
    kind: str
    at: tuple = None
    center: tuple = None
    size: tuple = None
    angle_deg: float = 0.0
    r: float = 0.0
    tol: float = TOL_MM
    z_board_mm: float = None        # altura acima da placa (desenho), para a paralaxe (F8.3)
    z_mm: float = 0.0               # altura acima do papel do que foi lido na foto (F8.3)

    def __post_init__(self):
        if self.z_board_mm is not None and self.z_board_mm < 0:
            raise ValueError(f"{self.label}: z_board_mm must be >= 0")
        if self.z_mm < 0:
            raise ValueError(f"{self.label}: z_mm must be >= 0")
        if self.kind not in KINDS:
            raise ValueError(f"unknown reference kind {self.kind!r} (use {', '.join(KINDS)})")
        if self.kind == "point" and self.at is None:
            raise ValueError(f"{self.label}: a point needs 'at'")
        if self.kind == "rrect" and (self.center is None or self.size is None):
            raise ValueError(f"{self.label}: a rrect needs 'center' and 'size'")


@dataclass
class Case:
    name: str
    image: str
    params: dict
    refs: list
    size: dict = None
    expect: str = "pass"
    note: str = ""
    extra: dict = field(default_factory=dict)


def load(path=BENCH):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    cases = []
    for name, d in doc["parts"].items():
        refs = [Ref(**r) for r in d["refs"]]
        cases.append(Case(name=name, image=os.path.join(ROOT, d["image"]),
                          params=d.get("params", {}), refs=refs, size=d.get("size"),
                          expect=d.get("expect", "pass"), note=d.get("note", "")))
    return cases


# -----------------------------------------------------------------------------
# Geometria
# -----------------------------------------------------------------------------
def rrect_polygon(center, size, angle_deg=0.0, r=0.0, n_arc=12):
    """Retângulo de cantos arredondados (raio `r`) centrado em `center`, girado `angle_deg`
    (anti-horário, Y para cima)."""
    w, h = size
    r = min(r, w / 2, h / 2)
    pts = []
    corners = [(w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90),
               (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)]
    for cx, cy, a0 in corners:
        if r <= 0:
            pts.append((cx, cy))
            continue
        for k in range(n_arc + 1):
            a = math.radians(a0 + 90.0 * k / n_arc)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    c, s = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    return [(center[0] + x * c - y * s, center[1] + x * s + y * c) for x, y in pts]


def point_miss(poly, pt):
    """Quanto o ponto está FORA do polígono (mm; 0 dentro)."""
    d = cv2.pointPolygonTest(np.asarray(poly, np.float32).reshape(-1, 1, 2),
                             (float(pt[0]), float(pt[1])), True)
    return max(0.0, -float(d))


def _ref_miss(pocket, ref):
    if ref.kind == "point":
        return point_miss(pocket, ref.at)
    region = rrect_polygon(ref.center, ref.size, ref.angle_deg, ref.r)
    return float(max_cut(pocket, region)[0])


def with_parallax(case, result):
    """F8.3: as referências foram lidas na FOTO, onde o que está a z mm do papel aparece
    H/(H − z) maior a partir do nadir. Quando o pipeline corrigiu a paralaxe, o pocket está no
    mundo físico; as referências vão para lá também, cada uma pelo seu `z_mm` (0 = no papel,
    não muda). Sem correção, foto contra foto: o caso volta como está."""
    px = result.parallax
    if px is None:
        return case
    H = px["height_mm"]
    nx, ny = result.camera["nadir_mm"]

    def shrink(p, k):
        return (nx + (p[0] - nx) * k, ny + (p[1] - ny) * k)

    refs = []
    for ref in case.refs:
        k = (H - ref.z_mm) / H
        if ref.kind == "point":
            refs.append(dataclasses.replace(ref, at=shrink(ref.at, k)))
        else:
            refs.append(dataclasses.replace(ref, center=shrink(ref.center, k),
                                            size=(ref.size[0] * k, ref.size[1] * k),
                                            r=ref.r * k))
    return dataclasses.replace(case, refs=refs)


def _range_miss(v, rng):
    lo, hi = rng
    return max(0.0, lo - v, v - hi)


def score(case, pocket, clearance_mm=0.0):
    """Pontua o pocket (polígono em mm, referencial da segmentação) contra as referências.
    Devolve {items, size_mm, worst, ok}; `worst` é o item mais longe do seu limite. As faixas
    de tamanho valem para o pocket menos a folga dos dois lados."""
    items = []
    for ref in case.refs:
        miss = _ref_miss(pocket, ref)
        items.append({"label": ref.label, "kind": ref.kind, "miss_mm": round(miss, 3),
                      "tol": ref.tol, "ok": miss <= ref.tol})
    xs, ys = [p[0] for p in pocket], [p[1] for p in pocket]
    size = [round(max(xs) - min(xs) - 2 * clearance_mm, 3),
            round(max(ys) - min(ys) - 2 * clearance_mm, 3)]
    for key, label, v in (("w", "width", size[0]), ("h", "height", size[1])):
        rng = (case.size or {}).get(key)
        if rng:
            miss = _range_miss(v, rng)
            items.append({"label": label, "kind": "size", "miss_mm": round(miss, 3),
                          "tol": 0.0, "ok": miss <= 0.0, "range": list(rng)})
    worst = max(items, key=lambda i: i["miss_mm"] - i["tol"]) if items else None
    return {"items": items, "size_mm": size, "worst": worst,
            "ok": all(i["ok"] for i in items)}


# -----------------------------------------------------------------------------
# Rodar
# -----------------------------------------------------------------------------
def params_for(case):
    return Params(**{**case.params, "method": "ai"})


def pocket_in_segment_frame(result):
    """A curva do SVG (referencial exibido: após nível e giro) de volta ao da segmentação."""
    return [tuple(result.display_to_segment_mm(p)) for p in flatten_beziers(result.cubics)]


def run_case(case):
    r = Pipeline(*load_photo(case.image)).run(params_for(case))
    pocket = pocket_in_segment_frame(r)
    return r, pocket, score(with_parallax(case, r), pocket, r.precision["clearance_mm"])


def view(case, result, pocket, s, out_dir=OUT_DIR):
    """Foto retificada (sem nível nem giro) com o pocket (ciano) e as referências
    (verde = dentro, vermelho = fora). Devolve o caminho gravado."""
    case = with_parallax(case, result)
    img = result.rectified.copy()
    A = result.display_affine
    if A is not None:                                  # o exibido → o da segmentação
        inv = cv2.invertAffineTransform(np.asarray(A, np.float64))
        img = cv2.warpAffine(img, inv, (img.shape[1], img.shape[0]),
                             borderValue=(255, 255, 255))
    ppm = 1.0 / result.mm_per_px

    def px(p):
        return (int(round(p[0] * ppm)), int(round(-p[1] * ppm)))

    cv2.polylines(img, [np.array([px(p) for p in pocket], np.int32)], True, (255, 255, 0), 2)
    by_label = {i["label"]: i for i in s["items"]}
    for ref in case.refs:
        col = (0, 170, 0) if by_label[ref.label]["ok"] else (0, 0, 255)
        if ref.kind == "point":
            cv2.circle(img, px(ref.at), 6, col, 2)
        else:
            poly = rrect_polygon(ref.center, ref.size, ref.angle_deg, ref.r)
            cv2.polylines(img, [np.array([px(p) for p in poly], np.int32)], True, col, 1)
    allp = pocket + [r.at for r in case.refs if r.kind == "point"]
    xs, ys = [px(p)[0] for p in allp], [px(p)[1] for p in allp]
    m = int(10 * ppm)
    y0, y1 = max(min(ys) - m, 0), min(max(ys) + m, img.shape[0])
    x0, x1 = max(min(xs) - m, 0), min(max(xs) + m, img.shape[1])
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, case.name + ".png")
    write_image(path, img[y0:y1, x0:x1])
    return path


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    want_view = "--view" in argv
    names = [a for a in argv if not a.startswith("--")]
    cases = [c for c in load() if not names or c.name in names]
    if names and len(cases) != len(set(names)):
        print(f"unknown part: {sorted(set(names) - {c.name for c in cases})}", file=sys.stderr)
        return 2
    mismatches = 0
    print(f"{'part':18} {'expect':6} {'got':4}  {'size (mm)':15} worst")
    for case in cases:
        r, pocket, s = run_case(case)
        got = "pass" if s["ok"] else "fail"
        mismatches += got != case.expect
        w = s["worst"]
        worst = f"{w['label']} {w['miss_mm']:.2f} mm (tol {w['tol']:.2f})" if w else "-"
        flag = "" if got == case.expect else "   <-- differs from bench/parts.json"
        print(f"{case.name:18} {case.expect:6} {got:4}  "
              f"{s['size_mm'][0]:6.2f} x {s['size_mm'][1]:6.2f}  {worst}{flag}")
        if not s["ok"]:
            for i in s["items"]:
                if not i["ok"]:
                    print(f"{'':20}miss: {i['label']} {i['miss_mm']:.2f} mm")
        if want_view:
            print(f"{'':20}view: {view(case, r, pocket, s)}")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
