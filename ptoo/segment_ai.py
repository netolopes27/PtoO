#!/usr/bin/env python3
# =============================================================================
# segment_ai.py — estágio 2 (modo IA): o modelo diz O QUE é peça, o clássico diz ONDE é a borda
# -----------------------------------------------------------------------------
# F6.3. Modelo: MobileSAM (codificador de imagem + decodificador de máscara do SAM,
# exportados em ONNX por Acly/MobileSAM), rodando no `cv2.dnn` do OpenCV 5 (D7). Na
# F6.1 o MobileSAM foi o mais rápido (~0,5 s por foto no codificador, ~0,05 s por
# indicação) e o mais confiante; o EfficientSAM-Ti dava borda igual e o dobro do tempo.
#
# A peça é indicada por:
#   - CLIQUES (pontos em mm no canvas retificado, rótulo 1 = peça, 0 = não é peça) —
#     vários espalhados: 1 clique no centro pega só uma parte (o visor, no thermpro);
#   - ou, sem cliques, uma CAIXA automática: parte da segmentação clássica + AI_BOX_PAD_MM
#     e é refeita a partir da própria máscara do modelo até estabilizar. Medido nas 8
#     amostras: a trena (que a clássica nunca pegou inteira: o golden da v1 tinha só o
#     clipe, 25×35 mm) converge para a peça toda, ~60×59 mm, em 3 passos; as outras
#     estabilizam no 1º. Caixa fixa maior não serve: o multímetro engorda (39 → 57 mm).
#     RESGATE (F9.2): o modelo se prende à caixa e, numa peça com linha interna, para
#     nela — sem cliques, o multímetro claro saía só a metade de baixo e o zoerax sem a
#     cabeça (24 mm), porque a caixa nasce da clássica, que perde essas peças. Depois de
#     a caixa convergir, a região que DIFERE DO PAPEL na cor (`paper_difference`, Lab)
#     e toca a máscara do modelo é comparada com ela: o lado que essa região passa por
#     mais de AI_RESCUE_MM cresce até ela, uma vez, e a caixa converge de novo. Sombra
#     rente à peça passa menos que isso e não mexe na caixa (pi_down: 58,9 mm de altura;
#     a caixa tirada direto da diferença ao papel dava 60,1, com a sombra de baixo).
#     Medido no banco (bench/parts.json): multímetro 40 → 94,4 mm de altura, zoerax
#     123,8 → 140,2; as outras peças com o mesmo pocket.
#     APÊNDICES (F9.3): saliência fina que o modelo deixa de fora com a caixa (o gancho da
#     trena, 1,5 × 5 mm). Perto da máscara (até AI_PROBE_RING_MM), cada região MUITO
#     diferente do papel (`strong_difference`) é perguntada ao modelo com um ponto só, no
#     seu miolo; a resposta entra se for um objeto pequeno (≤ AI_PROBE_MAX_FRAC da peça),
#     quase todo fora da máscara e colado nela (≤ AI_PROBE_TOUCH_MM). Num ponto de sombra o
#     modelo devolve o papel inteiro ou a própria peça — as duas respostas ficam de fora; um
#     objeto solto perto da peça (marcador) também. Banco: só o gancho entra, nas 9 peças,
#     com limiar 25, 35 ou 45 e tamanho máximo 2 % ou 5 %. Só sem cliques: com cliques, a
#     máscara é o que o usuário apontou.
#
# A borda (F6.3, medida no thermpro contra o scan do traço): o modelo trabalha em 1024
# px no maior lado (~0,23 mm/px) e corta por DENTRO da borda arredondada — 0,3–0,5 mm
# por lado mais justo que a clássica, com a mesma fidelidade de forma (dispersão da
# distância ao traço 0,33–0,45 mm contra 0,38). O refino por gradiente (watershed numa
# faixa) não ganhou nada e, com faixa ≥ 1,5 mm, encolhia a altura. Ficou: o modelo
# decide QUAL região é a peça, e a segmentação clássica só pode CRESCER a borda dela até
# AI_BAND_MM (`grow_with_classic`) — nunca cortar. Onde a clássica acerta (thermpro) o
# resultado é a clássica; onde ela vaza (sombra) o vazamento fica limitado à faixa; onde
# ela não vê a peça (creme sobre papel branco, trena cinza) vale a borda do modelo.
# Nas amostras, a IA concorda com as correções à mão da v1: Raspberry Pi 90,25 mm (o
# projeto corrigido tem 90,53; a clássica, 88,25) e zoerax 139,75 (140,06; 142,38).
#
# Os modelos não vão no git nem no pacote: são baixados na 1ª vez que forem usados
# (conferidos pelo SHA-256) para `model_dir()` — `PTOO_MODEL_DIR` muda o lugar.
# =============================================================================

import hashlib
import os
import sys
import threading
import urllib.request

import cv2
import numpy as np

from ptoo import diag
from ptoo.rectify import GridDetectionError

MODEL_NAME = "MobileSAM"
MODELS = {
    "encoder": {"file": "mobile_sam_image_encoder.onnx", "size": 28157093,
                "sha256": "580f5fb648ea1062c0aabc26217aed56921985f03f0cbbd852bba81d760cc749",
                "url": "https://huggingface.co/Acly/MobileSAM/resolve/main/"
                       "mobile_sam_image_encoder.onnx"},
    "decoder": {"file": "sam_mask_decoder_single.onnx", "size": 16501323,
                "sha256": "93915fc7c993ab9d59ab8c9ccd3bce37f7509c81ab4150a74abd4d2abbd8570d",
                "url": "https://huggingface.co/Acly/MobileSAM/resolve/main/"
                       "sam_mask_decoder_single.onnx"},
}
ENCODER_SIDE = 1024          # o codificador do SAM vê a foto com o maior lado em 1024 px
AI_BOX_PAD_MM = 3.0          # folga da caixa automática em volta da máscara (F6.1/F6.3)
AI_BOX_ITERATIONS = 4        # a caixa é refeita da máscara do modelo até isto (trena: 3)
AI_BOX_STABLE_MM = 1.0       # caixa que mudou menos que isto em cada lado = estável
AI_BAND_MM = 1.5             # até onde a segmentação clássica pode crescer a borda do modelo
AI_EDGE_MM = 1.5             # F9.4: até onde a borda avança, pela normal, ao meio-contraste
AI_EDGE_MIN_CONTRAST = 25.0  # F9.4: peça − papel (distância Lab) abaixo disto: fica a do modelo
AI_EDGE_LEVEL = 0.5          # F8.7: onde, na rampa papel (0) → peça (1), a borda é cortada
AI_EDGE_SMOOTH_MM = 0.5      # F9.4: mediana do deslocamento ao longo da borda (±); 0,25 e 0,125
                             # não salvaram a ponta do dente (medidor: 0,37 mm)
AI_LOW_SCORE = 0.85          # confiança prevista pelo modelo abaixo disto → aviso
AI_PAPER_DIFF = 15.0         # F9.2: distância de cor (Lab de 8 bits) ao papel que conta como peça
AI_RESCUE_MM = 8.0           # F9.2: a região fora do papel passa a caixa por mais que isto → resgate
AI_PROBE_DIFF = 35.0         # F9.3: distância Lab ao papel de um candidato a apêndice (sombra fica abaixo)
AI_PROBE_RING_MM = 8.0       # F9.3: até onde, fora da máscara, se procuram apêndices
AI_PROBE_GAP_MM = 0.5        # F9.3: a faixa rente à máscara não é candidata (é a borda dela)
AI_PROBE_MIN_MM2 = 0.5       # F9.3: candidato menor que isto não é perguntado
AI_PROBE_MAX = 12            # F9.3: no máximo tantas perguntas (as maiores regiões primeiro)
AI_PROBE_MAX_FRAC = 0.02     # F9.3: resposta maior que esta fração da peça = papel ou a peça
AI_PROBE_NEW_FRAC = 0.5      # F9.3: ao menos esta fração da resposta fora da máscara
AI_PROBE_TOUCH_MM = 1.0      # F9.3: a resposta tem de chegar a tanto da máscara


class ModelUnavailableError(RuntimeError):
    """O modelo não está no disco e não pôde ser baixado (ou veio corrompido)."""


# -----------------------------------------------------------------------------
# Arquivos do modelo
# -----------------------------------------------------------------------------
def model_dir():
    """Onde os modelos ficam: `PTOO_MODEL_DIR`, senão a pasta de cache do usuário."""
    env = os.environ.get("PTOO_MODEL_DIR")
    if env:
        return env
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        base = os.environ["LOCALAPPDATA"]
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "ptoo", "models")


def _download(spec, dest, opener=urllib.request.urlopen):
    tmp = dest + ".part"
    h = hashlib.sha256()
    try:
        with opener(spec["url"], timeout=60) as resp, open(tmp, "wb") as out:
            for chunk in iter(lambda: resp.read(1 << 20), b""):
                h.update(chunk)
                out.write(chunk)
    except OSError as exc:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise ModelUnavailableError(
            f"could not download the {MODEL_NAME} model ({spec['file']}): {exc}") from None
    if h.hexdigest() != spec["sha256"]:
        os.remove(tmp)
        raise ModelUnavailableError(
            f"the downloaded {spec['file']} does not match its SHA-256 — not used")
    os.replace(tmp, dest)


def models_present(directory=None):
    d = directory or model_dir()
    return all(os.path.isfile(os.path.join(d, s["file"])) for s in MODELS.values())


def ensure_models(directory=None, download=True, opener=urllib.request.urlopen):
    """Caminhos dos arquivos do modelo, baixando os que faltam (conferidos pelo SHA-256)."""
    d = directory or model_dir()
    paths = {}
    for role, spec in MODELS.items():
        path = os.path.join(d, spec["file"])
        if not os.path.isfile(path):
            if not download:
                raise ModelUnavailableError(f"the {MODEL_NAME} model is not in {d}")
            os.makedirs(d, exist_ok=True)
            _download(spec, path, opener)
            diag.warn("ai_model_downloaded",
                      f"Downloaded the {MODEL_NAME} model file {spec['file']} "
                      f"({spec['size'] / 1e6:.0f} MB) to {d}.", file=spec["file"], dir=d)
        paths[role] = path
    return paths


# -----------------------------------------------------------------------------
# O modelo no cv2.dnn
# -----------------------------------------------------------------------------
class SamModel:
    """Codificador + decodificador carregados uma vez por processo. O `cv2.dnn.Net` não é
    thread-safe: cada chamada segura o lock.

    Uma Net do decodificador POR Nº DE PONTOS (F7.3): no OpenCV 5.1 a mesma Net morre
    com crash nativo (0xC0000409, sem exceção) quando o nº de pontos cresce de < 8 para
    ≥ 8 entre duas chamadas — 7 cliques depois de 5 derrubava o processo (app ou MCP).
    Com uma Net por tamanho a forma da entrada nunca muda; ler uma custa ~0,16 s e ficam
    no máximo DEC_NETS_KEPT (as usadas por último)."""

    DEC_NETS_KEPT = 4

    def __init__(self, paths):
        self._enc = cv2.dnn.readNetFromONNX(paths["encoder"], cv2.dnn.ENGINE_OPENCV)
        self._dec_path = paths["decoder"]
        self._decs = {}                       # nº de pontos → Net (ordem = uso)
        self._lock = threading.Lock()

    def _decoder(self, n_points):
        net = self._decs.pop(n_points, None)
        if net is None:
            net = cv2.dnn.readNetFromONNX(self._dec_path, cv2.dnn.ENGINE_OPENCV)
        self._decs[n_points] = net
        while len(self._decs) > self.DEC_NETS_KEPT:
            self._decs.pop(next(iter(self._decs)))
        return net

    @staticmethod
    def _forward(net, feeds):
        for k, v in feeds.items():
            net.setInput(v, k)
        names = list(net.getUnconnectedOutLayersNames())
        return dict(zip(names, net.forward(names)))

    def embed(self, rect_bgr):
        """Embedding da foto (o passo caro, ~0,5 s): {embedding, scale, size_hw}."""
        h, w = rect_bgr.shape[:2]
        s = ENCODER_SIDE / max(h, w)
        rgb = cv2.cvtColor(rect_bgr, cv2.COLOR_BGR2RGB)
        small = cv2.resize(rgb, (round(w * s), round(h * s)), interpolation=cv2.INTER_LINEAR)
        with self._lock:
            out = self._forward(self._enc, {"input_image": small.astype(np.float32)})
        return {"embedding": out["image_embeddings"], "scale": s, "size_hw": (h, w)}

    def predict(self, emb, points_px=(), labels=(), box_px=None):
        """Logits da máscara no tamanho da foto. Pontos em px do canvas (rótulo 1/0);
        `box_px` = (x0, y0, x1, y1). Devolve (logits float32 HxW, confiança prevista)."""
        s = emb["scale"]
        pts = [(x * s, y * s) for x, y in points_px]
        lab = [float(v) for v in labels]
        if box_px is not None:
            x0, y0, x1, y1 = box_px
            pts += [(x0 * s, y0 * s), (x1 * s, y1 * s)]
            lab += [2.0, 3.0]
        else:
            pts.append((0.0, 0.0))                  # ponto de enchimento do SAM sem caixa
            lab.append(-1.0)
        h, w = emb["size_hw"]
        feeds = {"image_embeddings": emb["embedding"],
                 "point_coords": np.array([pts], np.float32),
                 "point_labels": np.array([lab], np.float32),
                 "mask_input": np.zeros((1, 1, 256, 256), np.float32),
                 "has_mask_input": np.zeros(1, np.float32),
                 "orig_im_size": np.array([h, w], np.float32)}
        with self._lock:
            out = self._forward(self._decoder(len(pts)), feeds)
        return out["masks"][0, 0].astype(np.float32), float(np.ravel(out["iou_predictions"])[0])


_MODEL = None
_MODEL_LOCK = threading.Lock()


def get_model(directory=None):
    global _MODEL
    with _MODEL_LOCK:
        if _MODEL is None:
            _MODEL = SamModel(ensure_models(directory))
        return _MODEL


# -----------------------------------------------------------------------------
# Máscara
# -----------------------------------------------------------------------------
def _ellipse(mm, ppmm):
    d = max(3, int(round(2 * mm * ppmm)) | 1)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))


def clean_mask(mask):
    """Maior componente, sem buracos (o contorno da peça é cheio)."""
    m = (np.asarray(mask) > 0).astype(np.uint8) * 255
    n, labels, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 1:
        return m
    m = np.where(labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])), 255, 0).astype(np.uint8)
    h, w = m.shape
    ff = m.copy()
    cv2.floodFill(ff, np.zeros((h + 2, w + 2), np.uint8), (0, 0), 255)
    return cv2.bitwise_or(m, cv2.bitwise_not(ff))


def grow_with_classic(ai_mask, classic_mask, ppmm, band_mm=AI_BAND_MM):
    """O modelo decide a peça; a segmentação clássica só pode CRESCER a borda dele até
    `band_mm` (nunca cortar). Sem clássica ou com faixa 0: a máscara do modelo."""
    if classic_mask is None or band_mm <= 0:
        return ai_mask
    near = cv2.bitwise_and(classic_mask, cv2.dilate(ai_mask, _ellipse(band_mm, ppmm)))
    return clean_mask(cv2.bitwise_or(ai_mask, near))


def refine_edge(mask, dist, ppmm, band_mm=AI_EDGE_MM, min_contrast=AI_EDGE_MIN_CONTRAST,
                level=None):
    """F9.4: leva a borda da máscara ao NÍVEL `level` (padrão `AI_EDGE_LEVEL`; 0 = papel,
    1 = peça) entre peça e papel, pela normal de cada ponto, e só para FORA. `dist` = distância de cor ao papel (`paper_distance`). Em cada ponto,
    o perfil de `dist` vai de −`band_mm` a +`band_mm`; a peça é a mediana da metade de dentro
    mais funda (de −band a −band/2), o papel a da metade de fora mais longe; a borda é o
    cruzamento do meio dos dois mais perto do ponto. Onde peça e papel diferem menos que
    `min_contrast` (creme no branco) ou o cruzamento fica para dentro, vale a borda do modelo.
    Sombra suave fica de fora: ela é mais clara que a peça e puxa pouco o meio. O deslocamento
    é suavizado por mediana ao longo da borda (±0,5 mm)."""
    if band_mm <= 0 or mask is None or not mask.any():
        return mask
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cs, key=cv2.contourArea)[:, 0, :].astype(np.float32)
    n = len(c)
    if n < 20:
        return mask
    k = max(2, int(round(0.5 * ppmm)))
    t = np.roll(c, -k, 0) - np.roll(c, k, 0)
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-6)
    nrm = np.stack([t[:, 1], -t[:, 0]], 1)
    h, w = mask.shape
    probe = np.round(c + nrm * 2.0).astype(int)
    inside = mask[np.clip(probe[:, 1], 0, h - 1), np.clip(probe[:, 0], 0, w - 1)] > 0
    if inside.mean() > 0.5:                      # a normal tem de apontar para fora
        nrm = -nrm
    step = 0.25
    B = band_mm * ppmm
    s = np.arange(-B, B + 1e-6, step, dtype=np.float32)
    X = c[:, 0:1] + nrm[:, 0:1] * s[None, :]
    Y = c[:, 1:2] + nrm[:, 1:2] * s[None, :]
    prof = cv2.remap(np.asarray(dist, np.float32), X.astype(np.float32), Y.astype(np.float32),
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    din = np.median(prof[:, s <= -B / 2], 1)
    dout = np.median(prof[:, s >= B / 2], 1)
    lv = AI_EDGE_LEVEL if level is None else level
    half = dout + lv * (din - dout)
    above = prof >= half[:, None]
    zero = int(np.argmin(np.abs(s)))
    shift = np.zeros(n, np.float32)
    for i in np.nonzero(din - dout >= min_contrast)[0]:
        cross = np.nonzero(above[i, :-1] != above[i, 1:])[0]
        if len(cross) == 0:
            continue
        j = cross[np.argmin(np.abs(cross - zero))]
        a0, a1 = prof[i, j] - half[i], prof[i, j + 1] - half[i]
        shift[i] = s[j] + (a0 / (a0 - a1) if a0 != a1 else 0.5) * step
    r = max(1, int(round(AI_EDGE_SMOOTH_MM * ppmm)))
    idx = (np.arange(n)[:, None] + np.arange(-r, r + 1)[None, :]) % n
    # o contorno passa pelo CENTRO dos pixels da borda e o `fillPoly` pinta o pixel que a
    # linha toca: o polígono vai meio pixel para dentro, e um pixel novo só entra quando a
    # borda passa do centro dele (borda nítida de cena sintética: nada cresce)
    shift = np.median(shift[idx], 1) - 0.5
    if not (shift >= 0.5).any():
        return mask
    grown = np.zeros_like(mask)
    pts = c + nrm * np.maximum(shift, 0.0)[:, None]
    cv2.fillPoly(grown, [np.round(pts * 8).astype(np.int32)], 255, lineType=cv2.LINE_8, shift=3)
    return cv2.bitwise_or(mask, grown)


def _bbox(mask, pad_px):
    ys, xs = np.nonzero(mask)
    return (float(xs.min() - pad_px), float(ys.min() - pad_px),
            float(xs.max() + pad_px), float(ys.max() + pad_px))


def mm_to_px(points_mm, mmpp):
    """(x, y) em mm (Y p/ cima, o referencial do contorno) → px do canvas."""
    return [(x / mmpp, -y / mmpp) for x, y in points_mm]


def paper_distance(flat):
    """Distância Lab (8 bits) de cada pixel à mediana da foto, que é o papel."""
    lab = cv2.cvtColor(flat, cv2.COLOR_BGR2LAB).astype(np.float32)
    return np.linalg.norm(lab - np.median(lab.reshape(-1, 3), axis=0), axis=2)


def paper_difference(flat, ppmm, thr=AI_PAPER_DIFF, dist=None):
    """Máscara (0/255) do que difere do papel na COR (`paper_distance`), sem ruído fino e
    com as frestas fechadas. Vê peça clara que o limiar de brilho da clássica não vê
    (creme no branco); também vê sombra — por isso só serve para crescer a caixa do
    modelo (resgate), nunca como borda."""
    d = paper_distance(flat) if dist is None else dist
    m = (d > thr).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, _ellipse(0.6, ppmm))
    return cv2.morphologyEx(m, cv2.MORPH_CLOSE, _ellipse(2.0, ppmm))


def strong_difference(flat, ppmm, thr=AI_PROBE_DIFF, dist=None):
    """Máscara (0/255) do que difere MUITO do papel (latão, ponta escura) — a sombra suave
    fica abaixo do limiar. Candidatos a apêndice: o modelo decide se cada um é peça."""
    d = paper_distance(flat) if dist is None else dist
    m = (d > thr).astype(np.uint8) * 255
    return cv2.morphologyEx(m, cv2.MORPH_OPEN, _ellipse(0.3, ppmm))


def _probe_appendages(emb, model, mask, strong_mask, ppmm):
    """A máscara com os apêndices que o modelo confirma (ver o cabeçalho). Devolve
    (máscara, nº de apêndices)."""
    ring = cv2.bitwise_and(cv2.dilate(mask, _ellipse(AI_PROBE_RING_MM, ppmm)),
                           cv2.bitwise_not(cv2.dilate(mask, _ellipse(AI_PROBE_GAP_MM, ppmm))))
    cand = cv2.bitwise_and((np.asarray(strong_mask) > 0).astype(np.uint8), (ring > 0).astype(np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(cand, connectivity=8)
    part = np.count_nonzero(mask)
    near = cv2.dilate(mask, _ellipse(AI_PROBE_TOUCH_MM, ppmm)) > 0
    order = sorted((i for i in range(1, n) if stats[i, 4] >= AI_PROBE_MIN_MM2 * ppmm ** 2),
                   key=lambda i: -stats[i, 4])[:AI_PROBE_MAX]
    out, found = mask, 0
    for i in order:
        dt = cv2.distanceTransform((labels == i).astype(np.uint8), cv2.DIST_L2, 3)
        y, x = np.unravel_index(int(np.argmax(dt)), dt.shape)      # o miolo da região
        logits, score = model.predict(emb, [(float(x), float(y))], [1])
        m = clean_mask(logits > 0)
        area = np.count_nonzero(m)
        new = np.count_nonzero(cv2.bitwise_and(m, cv2.bitwise_not(mask)))
        if (area and score >= AI_LOW_SCORE and area <= AI_PROBE_MAX_FRAC * part
                and new >= AI_PROBE_NEW_FRAC * area and (near & (m > 0)).any()):
            out = cv2.bitwise_or(out, m)
            found += 1
    return (clean_mask(out) if found else mask), found


def _clip_box(box, hw):
    h, w = hw
    return (max(box[0], 0.0), max(box[1], 0.0), min(box[2], w - 1.0), min(box[3], h - 1.0))


def _converge(model, emb, box, pad, ppmm):
    """Pede a máscara com a caixa e refaz a caixa a partir dela até estabilizar.
    Devolve (máscara, confiança, passos, caixa)."""
    raw, score, steps = None, 0.0, 0
    for steps in range(1, AI_BOX_ITERATIONS + 1):
        logits, score = model.predict(emb, box_px=box)
        raw = clean_mask(logits > 0)
        if not raw.any():
            break
        new = _clip_box(_bbox(raw, pad), emb["size_hw"])
        if max(abs(a - b) for a, b in zip(new, box)) <= AI_BOX_STABLE_MM * ppmm:
            break
        box = new
    return raw, score, steps, box


def _rescue_box(raw, paper_mask, box, pad, ppmm):
    """A caixa crescida até a região fora do papel que toca a máscara, nos lados em que
    ela passa a caixa por mais de AI_RESCUE_MM. Devolve (caixa, lados) — lados = [] se não."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(
        (np.asarray(paper_mask) > 0).astype(np.uint8), connectivity=8)
    if n <= 1:
        return box, []
    touch = np.bincount(labels[raw > 0].ravel(), minlength=n)
    touch[0] = 0
    if not touch.any():
        return box, []
    x, y, bw, bh = stats[int(np.argmax(touch)), :4]
    far = (x - pad, y - pad, x + bw - 1 + pad, y + bh - 1 + pad)
    e = AI_RESCUE_MM * ppmm
    new, sides = list(box), []
    for k, side in ((0, "left"), (1, "top")):
        if far[k] < box[k] - e:
            new[k] = far[k]
            sides.append(side)
    for k, side in ((2, "right"), (3, "bottom")):
        if far[k] > box[k] + e:
            new[k] = far[k]
            sides.append(side)
    return tuple(new), sides


def segment_ai(emb, model, mmpp, points=(), classic_mask=None, band_mm=AI_BAND_MM,
               paper_mask=None, strong_mask=None, paper_dist=None, edge_mm=AI_EDGE_MM):
    """Máscara (0/255) da peça indicada por `points` [(x_mm, y_mm, rótulo)] ou, sem
    pontos, pela caixa automática a partir de `classic_mask`, resgatada por `paper_mask`
    (a região que difere do papel, F9.2) quando o modelo para dentro da peça e com os
    apêndices que o modelo confirma entre os candidatos de `strong_mask` (F9.3). Com
    `paper_dist` (`paper_distance`), a borda avança até `edge_mm` ao meio-contraste (F9.4).
    Devolve (máscara, relatório)."""
    ppmm = 1.0 / mmpp
    rescued = []
    if points:
        pts = mm_to_px([(p[0], p[1]) for p in points], mmpp)
        logits, score = model.predict(emb, pts, [1 if p[2] else 0 for p in points])
        raw = clean_mask(logits > 0)
        prompt, steps = "clicks", 1
    else:
        if classic_mask is None or not classic_mask.any():
            raise GridDetectionError(
                "AI segmentation: the photo segmentation found nothing to start from — "
                "click on the part")
        pad = AI_BOX_PAD_MM * ppmm
        box = _clip_box(_bbox(classic_mask, pad), emb["size_hw"])
        raw, score, steps, box = _converge(model, emb, box, pad, ppmm)
        if paper_mask is not None and raw is not None and raw.any():
            big, rescued = _rescue_box(raw, paper_mask, box, pad, ppmm)
            if rescued:
                raw2, score2, more, _ = _converge(model, emb, _clip_box(big, emb["size_hw"]),
                                                  pad, ppmm)
                steps += more
                if raw2 is not None and raw2.any():
                    raw, score = raw2, score2
                else:
                    rescued = []
        prompt = "box"
    if raw is None or not raw.any():
        raise GridDetectionError("AI segmentation found no part — click on the part")
    mask = grow_with_classic(raw, classic_mask, ppmm, band_mm)
    if paper_dist is not None and edge_mm > 0:   # F9.4: a borda ao meio-contraste
        mask = refine_edge(mask, paper_dist, ppmm, edge_mm)
    appendages = 0
    if prompt == "box" and strong_mask is not None:
        mask, appendages = _probe_appendages(emb, model, mask, strong_mask, ppmm)
    if score < AI_LOW_SCORE:
        diag.warn("ai_low_confidence",
                  f"AI segmentation is unsure of this part (score {score:.2f}); check the "
                  f"outline and click on the part (Alt+click: not part).",
                  score=round(score, 3), limit=AI_LOW_SCORE)
    return mask, {"score": round(score, 4), "prompt": prompt, "steps": steps,
                  "rescued": rescued, "appendages": appendages}
