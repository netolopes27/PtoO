# Design — arquitetura do PtoO v2

Documento autoritativo da arquitetura, das regras e das decisões da v2. O uso está em
[manual.md](manual.md); a evolução (e as medições que decidiram cada fase) em
[historico.md](historico.md); o que ainda está por fazer (F6, F8, F9 e decisões em aberto) em
[plano-v2.md](plano-v2.md).

## O quê

Foto (ou scan do traço a caneta) de uma peça sobre a base ArUco impressa → **SVG em mm** do
**pocket**: a cavidade que **contém** a peça, para um bin gridfinity. O fluxo termina no SVG.

A v2 é um **app local** (a interface principal) sobre **uma API única** (`session.py`), que
também serve a CLI de lote e um servidor MCP para agentes:

```
abrir imagem → foto retificada → parâmetros com prévia ao vivo → métricas sempre visíveis
  → editar nós → salvar SVG + imagem de conferência + projeto
```

## Regras

- **Independência da v1.** `v1/` (tag `v1-final`) é só referência: nada da v2 importa, lê ou
  cita `v1/`. O que a v2 precisou foi **copiado** ("copiar, depois mudar": cópia fiel com os
  testes verdes, só então refatorada). `tests/test_no_v1.py` varre o código e os dados da v2 e
  roda a suíte inteira numa cópia da árvore sem `v1/`.
- **Paridade medida.** O pipeline da v2 reproduz a v1 **exatamente** (métricas e o `d` do SVG
  byte a byte) nas amostras, com e sem o sidecar da v1 (ver [Testes](#testes)). Divergência
  intencional entra com o porquê no commit.
- **Idioma (D3).** Código em inglês; docs e comentários em pt-BR; README em inglês. **Todo
  texto que o usuário vê** — app, mensagens e avisos da CLI, erros, rótulos e metadados dos
  arquivos gravados — em inglês, inclusive o texto dentro do `base.svg` (D9).
- **Dependências.** Runtime só `numpy` + `opencv-python` (venv local `./.venv/`); o resto é
  stdlib. Node é só de desenvolvimento (testes do JS). Nenhuma dependência nova sem decisão
  explícita (D7, D8).
- **I/O de imagem** só por `ptoo/imageio.py` — nunca `cv2.imread`/`cv2.imwrite`, que falham sem
  exceção em caminhos com acento no Windows.

## Pacote

```
ptoo/
  __main__.py        `python -m ptoo` → gui | run | target | mcp
  session.py         a ÚNICA API: abrir, rodar, editar, métricas, salvar
  server.py          adaptador HTTP local do app (stdlib)
  web/               index.html, app.js, editor.js, curve.js, style.css (sem build)
  presets.py         painel do app como DADOS: grupos, campos, predefinições
  pipeline.py        Params / Edits / Result + estágios com cache
  project.py         projeto .ptoo.json (+ importador do .adjust.json da v1)
  diag.py            avisos estruturados (código + texto + dados)
  imageio.py         load/write/encode de imagem (unicode-safe, EXIF)
  target.py          layout da base ArUco (puro) — fonte única
  target_svg.py      renderiza o base.svg
  rectify.py         ArUco + homografia + recorte do miolo branco
  segment_photo.py   normalização de luz + segmentação da foto (sombra off/remove/texture)
  segment_trace.py   segmentação do scan do traço a caneta
  segment_ai.py      segmentação por IA: modelo (baixado e conferido), cliques/caixa, borda
  maskops.py         level, symmetry, regularize, humble (agem na máscara)
  contour.py         máscara → polígono em mm; métricas (coverage = "contains")
  constraints.py     giro, pins, segmentos fixos (aplicados à silhueta e às cúbicas)
  geom.py            geometria pura (polígonos, Schneider, homografia) — base do pacote
  fit/               anchored (o fit do pocket), anchors, contained, primitives, shapes, symmetry
  editcore.py        núcleo puro do editor (operações de nó, Catmull-Rom G1, medir)
  editcurve.py       curva editável com re-traçado LOCAL (espelhada em web/curve.js)
  svg.py             SVG final, overlay da máscara e overlay de conferência
tests/               unittest (`tests/run_tests.py`); fixtures/, golden/, js/
samples/             fotos de exemplo e seus projetos .ptoo.json
base.svg             a base impressa — geometria byte a byte a da v1
```

Camadas: `geom` não importa nada de `ptoo`; `target` é puro (sem OpenCV); `fit/` não conhece o
pipeline; `pipeline` não conhece a sessão; os adaptadores (`server`, `__main__`) só falam com a
`session`.

## Base de calibração

`target.py` descreve onde cada marcador fica (mm, folha A4, moldura de marcadores
`DICT_4X4_50` + miolo branco). É a fonte única: `target_svg.py` desenha a partir dela e
`rectify.py` monta as correspondências da homografia a partir dela — o que se imprime é o que o
detector assume. **Contrato:** com o layout padrão, a geometria do `base.svg` que `ptoo target`
gera é byte a byte a da v1 (SHA-256 do arquivo sem as duas linhas de texto, fixado em teste),
para que bases já impressas sigam valendo. O texto embutido — o comentário e o rodapé de
impressão — está em inglês e ASCII (D9); o arquivo inteiro também tem o SHA-256 fixado, e o
`.gitattributes` o mantém em LF.

## Pipeline

`Params` (dataclass; defaults = os da v1) substitui os ~30 kwargs do `generate_outline` da v1;
`Edits` guarda as restrições do editor; `Result` substitui as tuplas variáveis. O `Pipeline` de
uma imagem é uma cadeia de estágios, cada um **memoizado** pela fatia de parâmetros (e de
restrições) que usa mais a chave do estágio anterior:

```
rectify(img, dict)            ← caro, 1× por imagem
  → embed                     ← só no método ai: o codificador do modelo, 1× por foto
  → segment(method, …)        ← photo: normalize_illumination + segment_tool; trace: segment_trace;
                                 ai: modelo (cliques ou caixa automática) + borda crescida pela clássica
  → mask(level, symmetry, mask_smooth, humble)
  → orient(edits.rot)         ← giro manual: foto + máscaras giram juntas
  → outline(edits.pins/segs)  ← extract_outline + pins + segmentos fixos; aviso de borda
  → fit(min_dist, smooth, eps, line/arc tol, shape, …)
  → metrics                   ← contém, corte máximo, folga, Béziers, firmeza, flags
```

A simetria da máscara é imposta no `mask`, **antes** do giro manual; por isso o espelho das
Béziers no `fit` usa o eixo da peça girado junto (`symmetrize_part`, com `symmetry_turn_deg` =
o giro: desfaz o giro, espelha, refaz). Girar não muda o formato do pocket. O eixo do editor
(*Mirror* e edição espelhada) também gira: 90° troca vertical ↔ horizontal, e fora dos
múltiplos de 90° o eixo fica oblíquo e o editor fica sem eixo.

Mudar `min_dist_mm` refaz só `fit` + `metrics`; é o que viabiliza a prévia ao vivo. O cache vive
no objeto (sem estado global) e guarda também os avisos de cada estágio, reemitidos quando o
estágio vem do cache. Mesma ordem e mesmos números da v1 em cada estágio — o detalhe de cada
algoritmo está nos cabeçalhos dos módulos.

### Segmentação por IA (F6.3)

`segment_ai.py`: MobileSAM (codificador + decodificador do SAM em ONNX, exportados por
Acly/MobileSAM) no `cv2.dnn` do OpenCV 5 (D7). Os arquivos não vão no git nem no pacote: são
baixados na 1ª vez que a IA é usada, conferidos pelo SHA-256 fixado no código, para a pasta de
cache do usuário (`PTOO_MODEL_DIR` muda). O estágio `embed` (o codificador, ~0,5 s) é
memoizado pela chave da retificação: cliques e parâmetros não rodam o modelo de novo; só o
decodificador (~0,05 s por indicação). O decodificador tem uma `Net` **por nº de pontos**
(as 4 últimas ficam): no OpenCV 5.1 a mesma `Net` morre com crash nativo quando o nº de
pontos cresce de < 8 para ≥ 8 (F7.3).

- **Indicação:** `Params.ai_points` = cliques `(x_mm, y_mm, 1 peça | 0 não é peça)` no
  referencial da **segmentação** (antes de nível e giro). Sem cliques, uma caixa automática que
  parte da segmentação clássica (+3 mm) e é refeita da máscara do modelo até estabilizar.
  **Resgate (F9.2):** o modelo se prende à caixa e para numa linha interna da peça; depois de a
  caixa convergir, a região que difere do papel na cor (`paper_difference`: distância Lab à
  mediana da foto > 15, aberta 0,6 mm e fechada 2 mm) e toca a máscara é comparada com a
  caixa — o lado que ela passa por mais de `AI_RESCUE_MM` (8 mm) cresce até ela, uma vez, e a
  caixa converge de novo (`ai_report["rescued"]` e o bloco `ai` do resumo do MCP dizem os
  lados). Sombra rente à peça passa menos
  que isso e não mexe na caixa; a diferença ao papel nunca vira borda.
- **Apêndices (F9.3):** sem cliques, cada região muito diferente do papel (`strong_difference`:
  distância Lab > 35, aberta 0,3 mm) de 0,5 a 8 mm da máscara é perguntada ao modelo com um
  ponto só, no miolo dela (até 12 regiões, as maiores primeiro). A resposta entra se for pequena
  (≤ 2 % da peça), ao menos metade fora da máscara e colada nela (≤ 1 mm), com confiança ≥ 0,85.
  Na sombra o modelo devolve o papel inteiro ou a própria peça, e as duas respostas ficam de
  fora; um objeto solto (marcador) também. `ai_report["appendages"]` e o bloco `ai` do resumo
  do MCP contam os apêndices.
- **Borda:** o modelo decide a região; a segmentação clássica (com `shadow`/`val_frac`) só pode
  **crescer** a borda dele até `ai_band_mm` (1,5 mm), nunca cortar. Na IA, `humble` `auto`
  fica desligado (F9.3): as cordas trocavam a borda do modelo onde o cinza não tem contraste
  (bege no branco) e cortavam a peça; `on` explícito ainda vale.
- **Tela ↔ segmentação:** `Result.display_affine` (nível ∘ giro, px → px) leva os cliques da
  tela para `ai_points` e de volta (`Session.set_ai_points`, `/api/ai_points`).

Medições (F6.3; números no [histórico](historico.md#f63--segmentação-por-ia-no-app)):

| Medição | Resultado |
|---|---|
| Borda do modelo puro, thermpro, contra o scan do traço | 0,3–0,5 mm por lado mais justa que a clássica; mesma fidelidade de forma |
| Refino por gradiente (watershed numa faixa) | não ganhou nada; com faixa ≥ 1,5 mm encolhia a peça — descartado |
| Modelo + clássica crescendo a borda, thermpro | igual à clássica (5 px de diferença) |
| Trena (a clássica nunca a pegou: golden da v1 = só o clipe) | inteira, 60 × 59 mm, em 3 passos da caixa |
| Raspberry Pi, zoerax | 90,25 / 139,75 mm — perto das correções à mão da v1 (90,53 / 140,06), longe da clássica (88,25 / 142,38) |

Ficaram **fora** dos `Params` por serem inertes no SVG ancorado (A/B na v1:
`--clearance 2 --min-radius 4` dava SVG byte-idêntico): `clearance` e `min_radius`. Também
ficaram fora o `pan_mm` (ver [Edições e reajuste](#edições-e-reajuste)), o `--polyline` e os
modos `--edit`/`--inkscape` (o app é o editor).

### Métricas

- **contain** (`Contains`): fração da silhueta de referência coberta pelo pocket
  (`contour.coverage`, tolerância `CONTAIN_TOL_MM`). Limite **`CONTAIN_COVERAGE = 0,99`**: abaixo
  dele, aviso `pocket_undercontained`. A referência é a silhueta **antes** da regularização
  (medir contra a regularizada esconderia uma saliência comida) e **depois** do contorno humilde
  (a anterior é sabidamente errada nos vãos incertos).
- **max_cut_mm / max_cut_at_mm** (`Max cut`, F8.1): profundidade (mm) do ponto da peça mais
  longe do pocket entre os que ficam fora dele, e onde (`contour.max_cut`). O *contain* é fração
  de área e quase não vê um corte raso e comprido — no thermpro o `photo_tight` sem
  `keep_bumps` comia 0,56 mm de um degrau com *contain* 0,9999. A referência é a silhueta
  **vista** (`Result.silhouette_seen`): depois do nível, antes da simetria e da regularização
  (ou a pós-humilde, quando o humilde a reescreve); sem simetria é a mesma do *contain*. Com
  simetria, o corte é o quanto o contorno espelhado se afasta da foto — às vezes de propósito
  (a foto engana pela perspectiva), por isso o aviso diz. A referência é **aberta** por
  `MAX_CUT_OPEN_MM` (0,25 mm) antes: espinho da segmentação mais estreito que 0,5 mm é ruído.
  Acima de **`MAX_CUT_WARN_MM` = 0,3 mm** (a profundidade que o *contain* já perdoa), aviso
  `pocket_cuts_part`. Medido: resultados bons dão 0,06–0,14 mm; as amostras com segmentação
  ruim (multímetro, Pi, trena) dão 0,7–1,5 mm na predefinição inicial — o aviso aponta onde.
  Só no modo pocket.
- **obj_mm / pocket_mm / clearance_mm**: tamanhos da peça e do pocket e a folga por eixo
  (pocket − peça). Folga negativa = o pocket é menor que a peça naquele eixo.
- **beziers**, **firm_frac** (fração da borda com apoio visual), **flags** (trechos incertos do
  contorno humilde, com posição e comprimento), **shape** (com `shape="rect"`).

As métricas são medidas nas cúbicas que vão para o SVG (`Result.cubics`), e o width/height do
SVG é a bbox delas.

### Avisos

`diag.warn(code, message, **data)` substitui o `print` no stderr da v1. A sessão abre um
coletor por operação e devolve `[{code, message, data}]` em JSON; sem coletor, o aviso vai para
o stderr. O coletor é um `ContextVar` (isolado por thread). O código é estável (o app o mostra ao
lado da mensagem; agentes podem agir por ele). A lista de códigos e o que fazer com cada um
está no [manual](manual.md#avisos).

`outline_at_image_edge` (F5.4) é o único aviso novo da v2 sobre o pipeline: comprimento (mm) da
máscara na 1ª/última linha e coluna do canvas retificado, por lado, a partir de
`EDGE_CONTACT_MIN_MM = 0,5`. Só avisa; não muda métrica nem SVG. `pocket_cuts_part` (F8.1)
acompanha o corte máximo (ver [Métricas](#métricas)); a sessão o refaz na curva editada, como o
`pocket_undercontained`.

## Sessão

`ptoo/session.py` é a **única API**. Entradas e saídas serializáveis em JSON; imagens como bytes
PNG; erros como `SessionError(code, message)` com código estável (os adaptadores mapeiam para
HTTP, exit code ou MCP).

```
                 ┌── server.py      (app web: HTTP/JSON)
session.py ──────┼── __main__ run   (CLI de lote)
                 └── mcp_server.py  (agentes: MCP/stdio)
```

Regra: nenhum adaptador tem lógica própria de pipeline ou de edição; operação nova nasce na
sessão e serve a todos. O app e o MCP rodam em processos separados; o que um faz chega ao outro
pelo arquivo de projeto.

Principais operações: `open(path)` / `open_bytes` / `open_path` (imagem ou projeto; imagem com
projeto ao lado abre o projeto) / `open_project`; `run(params, edits=None)`; `edit(op)`
(move, move_selection, align, insert, delete, straighten, toggle_pin, handle, mirror, reset,
undo, redo); `rotate(deg)`; `clear_constraints()`; `state()` (parâmetros, métricas, cúbicas,
nós, pins, retas, simetria, avisos, desfazer/refazer, projeto); `rectified_png`, `overlay_png`,
`check_overlay_png`; `svg`, `save_svg`, `save_overlay`, `save_project`, `save`.

### Edições e reajuste

Na v1 o editor ficava depois do pipeline. No app os dois convivem, com esta regra:

- O que o usuário faz vira **restrição** sempre que possível: **giro**, **pins** (todo nó movido
  vira pin, como na v1; mexer numa alça fixa o nó e os vizinhos) e **segmentos fixos** (trecho
  entre dois pins, ex.: uma reta). As restrições entram no pipeline nos estágios `orient` e
  `outline` e são emitidas literais nas cúbicas: o segmento fixo pela costura
  (`splice_fixed_cubics`), o pin solto como **nó exato** (`emit_lone_pins`: a cúbica mais
  próxima é cortada no ponto mais perto do pin, ou o nó a ≤ 0,5 mm vai até ele). O ajuste em
  si não conhece pins — sem o encaixe, a curva passava a 0,1–1,3 mm deles (F7.3).
- `run` **sem** `edits` reaplica as restrições correntes (`edits={}` = nenhuma). O que não é
  restrição (nó só inserido/excluído, espelhamento) conta em `free_edits` e se perde no
  reajuste — o app pergunta antes.
- A curva que nasce de um run é `from_cubics(result.cubics)`: **não** é re-traçada, só marca
  pins (pin a ≤ 1e-6 de um nó) e retas. Enquanto ela não é editada, as restrições reaplicadas
  são as do run (`_run_curve`), o que mantém o SVG da sessão idêntico ao do ajuste. Pin que não
  cai num nó (com o encaixe acima, só num caso degenerado) vira `extra_pins` (losango no app)
  e continua valendo.
- **WYSIWYG:** o SVG salvo é exatamente a curva corrente.
- Desfazer/refazer: pilhas na sessão (até `HISTORY_MAX = 200`).
- O `pan_mm` da v1 não existe: ele comprovadamente não chegava ao SVG da v1; o deslocamento
  fino da v2 é uma restrição real (pins) ou não existe.

### Curva editável

`editcurve.EditCurve` guarda nós, uma **tangente por nó**, as cúbicas, as retas, os pins e as
alças definidas pelo usuário. O re-traçado é **local**: nó movido ou novo recalcula a tangente
dele e dos dois vizinhos; adjacência nova (exclusão, endireitar) recalcula as duas pontas; só os
trechos com tangente recalculada são refeitos; alça do usuário mantém a direção. Depois, o
mesmo teto de alças e o mesmo de-loop da v1. Numa curva toda Catmull-Rom o resultado é idêntico
ao `editcore.cubics_through_nodes` da v1 (teste) — a diferença é que fora da edição a curva
continua bit a bit a ajustada (na v1 a curva inteira virava Catmull-Rom ao abrir o editor).

A referência é o Python. `web/curve.js` é uma **cópia** para o arrastar responder na hora; ao
soltar, o front manda a operação para a sessão e passa a exibir a curva que ela devolve. As duas
implementações são mantidas iguais por **vetores compartilhados**
(`tests/golden/editcurve_vectors.json`, gerado por `tests/test_editcurve.py --write-vectors`),
conferidos pelo Python e por `node --test tests/js/` (D4).

## App web

`python -m ptoo gui [imagem|projeto]` sobe um `ThreadingHTTPServer` em `127.0.0.1` (porta livre)
e abre o navegador. Front em HTML + JS (módulos ES) + SVG, sem npm/build. A foto é um `<img>` e
o contorno um `<svg>` por cima; zoom/pan por transform CSS.

API HTTP (espelho da sessão; detalhe no cabeçalho de `server.py`): `GET /api/ui`,
`GET /api/state`, `POST /api/open`, `/api/upload`, `/api/run`, `/api/edit`, `/api/rotate`,
`/api/ai_points`, `/api/clear_constraints`, `/api/save`, `GET /api/rectified.png`, `/api/overlay.png`,
`/api/outline.svg`. Só aceita o próprio `Host` (contra DNS rebinding).

O painel é montado de `presets.ui_spec()`: nenhum parâmetro é escrito à mão no JS; todo campo é
um campo de `Params` (teste), e todo parâmetro é campo menos `ai_points`, que vem da ferramenta
**AI clicks** do editor (clique = peça, Alt+clique = não é peça, clique num ponto o remove). `editor.js` implementa ferramentas, seleção, arrasto com prévia,
alças, medir e atalhos; `app.js` liga painel, prévia ao vivo (com debounce), métricas, avisos e
salvar (com aviso de alterações não salvas).

### Predefinições

Receitas vencedoras da v1 (as do golden), sem o que é de uma peça (limiar de brilho, eixo de
simetria, raio de canto). Revisadas com o uso real na F5.3 rodando cada uma nas 8 amostras com
os valores de cada peça; números refeitos no OpenCV 5.1 (D7; os do 4.13 estão no histórico):

| Predefinição | Contains mínimo | Folga mínima | Observação |
|---|---|---|---|
| defaults puros | 0,9950 | −1,11 mm | pocket menor que a peça (folga < −0,25 mm) em 6 das 8 |
| `photo_tight` | 0,9986 | −0,40 mm | com `keep_bumps` desde a F8.1; sem ele, 0,9783 e corte de 17,7 mm (perdia o conector do Pi) |
| `photo_rect` | 0,9798 | — | idem |
| `photo_fine` | 0,9997 | −0,40 mm | segura todas, até 114 nós |
| **`photo_detailed`** | **0,9991** | **−0,33 mm** | segura todas com menos nós; vencedora da v1 em 4 |

Por isso `photo_detailed` ("Photo · general") foi a predefinição inicial do app até a F9.5.
Os defaults puros ficam por último ("Plain defaults"). `ptoo run` sem opções continua nos
defaults puros (paridade com a v1) e aceita `--preset`.

**F9.5 — a IA como padrão.** **`START_PRESET = "ai"`** ("AI · general", a 1ª da lista) é a
`photo_detailed` com `method: ai`. Medido contra as medidas reais (banco, `bench/parts.json`):
a IA sem cliques acerta as **9** peças, a foto acerta **1** (o thermpro). Nas 8 amostras,
contra a própria segmentação, a IA contém 1,0000 com corte máximo ≤ 0,40 mm e menos nós (a
foto: contém ≥ 0,9991, corte até 1,51 mm). A foto fica como **comparação e reserva**
(`FALLBACK_PRESET = "photo_detailed"`): abrir uma imagem nova sem o modelo disponível (sem
rede na 1ª vez) roda a foto com aviso — no app (`fallback_preset` no `ui_spec`, quando a 1ª
execução falha com `ai_model_unavailable` na predefinição inicial) e no MCP (`ptoo_open` e
`ptoo_batch` sem preset: aviso `ai_fallback`). Pedir a IA de propósito sem o modelo continua
sendo erro. `tests/test_presets_real.py` segura as duas: a foto nas amostras como antes e a IA
nas amostras com o modelo de verdade.

## CLI

`python -m ptoo run <imagem|projeto>`: abre, roda, grava o SVG, a imagem de conferência
(`_overlay_<nome>.png`) e o projeto, e imprime uma linha de métricas (ou o JSON com `--json`).
As flags são geradas a partir de `Params` (fonte única dos defaults e das escolhas). Com um
projeto, as flags mudam só aqueles parâmetros e as restrições são reaplicadas; sem flags, a
curva salva é usada como está. `run imagem` nunca sobrescreve um projeto existente. Exit codes:
`0` ok, `2` uso/entrada, `3` base não encontrada, `4` nenhum contorno.

`python -m ptoo target` gera o `base.svg`. A saída força UTF-8 no console do Windows.

## Servidor MCP

`python -m ptoo mcp` (`mcp_server.py`, F7) expõe a sessão a agentes de IA (Claude Code, Gemini
CLI, …) como ferramentas MCP, em **stdio**: JSON-RPC 2.0, uma mensagem por linha, escrito à mão
sobre a stdlib (D8). Métodos: `initialize` (negocia a versão do protocolo; manda instruções de
uso para o agente), `ping`, `tools/list`, `tools/call`; notificações são ignoradas. O stdout é
só do protocolo: durante o serviço `sys.stdout` aponta para o stderr. Erro de protocolo vira
erro JSON-RPC; erro de uma ferramenta (`SessionError`, argumento ruim) vira resultado com
`isError` e `código: mensagem`, que o agente lê e corrige. O servidor guarda, ao subir, o
`(caminho, mtime, tamanho)` de cada `.py` do pacote (`code_fingerprint`); se mudar, toda
resposta de ferramenta ganha um texto a mais, `stale_code: …`, pedindo para reconectar
(F9.4: editar `ptoo/` não muda o servidor que já está rodando, e o agente testava o código
velho sem saber).

O desenho segue de quem usa: um agente com contexto caro, que precisa **ver** para julgar.

- **Rodar e editar devolvem um resumo em texto**, não o estado inteiro: parâmetros diferentes
  dos defaults, métricas arredondadas com `contains_ok`, o retângulo da peça (`bbox_mm`) e os
  avisos, cada um com uma dica do que fazer (`HINTS`; teste: toda dica é de um código real).
  O corte máximo vem como `max_cut_mm` e `cut_ok` (F8.1). As instruções mandam o agente
  perguntar antes do trabalho pesado (peça fabricada? simétrica? medidas de paquímetro?) e
  conferir os dois lados na foto crua com simetria ligada.
  Pins e retas são os da curva **corrente** (um `move` conta na hora; pin fora de nó também);
  os cliques da IA vêm só no bloco `ai`, no referencial da tela. Uma edição que muda o nº de
  nós (`insert`, `delete`, `straighten`) avisa em `note` que os números mudaram (`insert` dá
  o `new_node`).
- **Ver é uma ferramenta à parte** (`ptoo_view`), em JPEG: enquadra a peça por padrão (ou a
  foto inteira, ou uma região em mm com zoom de até 8× o pixel), com grade em mm e os nós
  numerados (os números são o `i` de `ptoo_edit`; rótulo sem espaço fica só o ponto). A curva,
  a segmentação e os trechos laranja são desenhados **depois** do zoom, com traço fino, na
  mesma convenção de centro de pixel do `cv2.resize`; o texto devolve o mapeamento px ↔ mm
  (teste: o ciano está onde o mapeamento diz) e a região em `[x0, y0, x1, y1]`, y0 < y1, como
  o `bbox_mm`. Com o método IA, os cliques aparecem (+ verde = peça, × magenta = não é peça).
- **Parâmetros descritos pelo painel** (`ptoo_describe_params` = `presets.ui_spec()`); `ptoo_run`
  recebe parâmetros parciais.
- **Salvar é explícito** (`ptoo_save`, ou `save=true` no lote). `ptoo_batch` roda uma pasta (ou
  uma lista com curingas) numa sessão por arquivo, sem mexer na aberta, e devolve uma linha por
  imagem e a lista das que pedem atenção (com `folder`, a pasta vai uma vez e cada linha leva
  só o nome do arquivo; com `save=true`, `saved` é o caminho do SVG).

Ferramentas: `ptoo_open`, `ptoo_describe_params`, `ptoo_status` (com a lista de nós),
`ptoo_run`, `ptoo_view`, `ptoo_edit`, `ptoo_rotate`, `ptoo_ai_points`, `ptoo_clear_constraints`,
`ptoo_save`, `ptoo_batch`. Coordenadas = as do contorno: mm, Y para cima, referencial da tela.

## Projeto

`<nome>.ptoo.json` ao lado da imagem (formato `ptoo-project`, versão 1):

- `image` — caminho **relativo** ao projeto (a pasta pode mudar de lugar inteira);
- `name`, `params` (os `Params` completos), `edits` (`rot_deg`, `center`, `pins`, `segments`);
- `curve` — a curva editada, **só** quando ela difere da do run (inclui as edições livres, mais
  `free_edits`); sem edição, reabrir segue o pipeline;
- `svg` e `metrics` — o SVG gravado junto e as métricas dele (para quem só lê o arquivo).

Projeto de versão mais nova é recusado ("made by a newer PtoO"); a gravação é atômica (`.tmp` +
`os.replace`). Reabrir devolve a curva bit a bit. Erros: `project_not_found`, `bad_project`,
`write_failed`.

**Importador da v1** (`edits_from_v1_adjust` / `import_v1_adjust`): lê o sidecar
`<foto>.adjust.json` da v1 (formato copiado no código, sem ler `v1/`). Giro sem centro e
segmento com cúbica malformada são `bad_project`; o `pan_mm` é descartado com nota. A sessão
aplica o sidecar no primeiro run de uma foto que o tem e não tem projeto, com aviso
`v1_adjust_imported`.

### Imagem de conferência

`svg.render_check_overlay`: a curva **gravada** (ciano sobre halo escuro, a mesma cor do app),
o contorno da máscara (vermelho fino — o que a segmentação viu) e os trechos incertos (laranja)
sobre a foto retificada. O Save do app a grava ao lado do SVG, e a CLI usa a mesma. O "Mask
overlay" do app (`overlay_png`) continua só com a máscara. O overlay da v1 mostrava só a
máscara, sem a curva que ia para o SVG.

## Testes

`.venv/Scripts/python tests/run_tests.py` (`-q` = resumo). Verde = exit 0. Partes:

- **Unidade por módulo** (`test_geom`, `test_target`, `test_rectify`, `test_segment`,
  `test_maskops`, `test_fit`, `test_contour`, `test_constraints`, `test_editcore`,
  `test_editcurve`, `test_imageio`, `test_diag`, `test_svg`) — os da v1 portados com o código.
- **Pipeline, sessão, CLI, servidor, projeto, IA, MCP** (`test_pipeline`, `test_session`,
  `test_cli`, `test_server`, `test_project`, `test_packaging`, `test_segment_ai`, `test_mcp`;
  o `test_mcp` inclui `python -m ptoo mcp` num subprocesso com uma amostra real).
- **Paridade com a v1:** `tests/golden/v1_metrics.json` (11 casos, a v1 rodada nas amostras com
  a receita vencedora e sem sidecar) e `tests/golden/v1_sidecar_metrics.json` (3 casos, com o
  sidecar ao lado da foto; o conteúdo do sidecar vai no golden). Métricas e o SHA-256 do `d` do
  SVG — paridade **exata** (`test_golden`, `test_parity`, `test_parity_sidecar`). A v1 rodou no
  OpenCV 4.13; no 5.x a comparação usa os warps da v1 (`tests/v1_warps.py`: a homografia que a
  v1 achou em cada foto, em `tests/golden/v1_homographies.json`, e o `warpPerspective`/
  `warpAffine` do 4.x reproduzidos em numpy, conferidos byte a byte contra o 4.13; D7).
- **Golden da v2:** `tests/golden/v2_metrics.json` — o pipeline de verdade no OpenCV 5.x com as
  mesmas 14 receitas, métricas e `d` exatos (`test_parity`). Mudança deliberada de algoritmo
  regrava com `.venv/Scripts/python -m tests.test_parity --write-v2-golden`, com a medição no
  commit.
- **Amostras e predefinições:** `test_samples` (cada foto tem projeto com a receita do golden),
  `test_presets_real` (a foto e, com o modelo, a IA seguram as 8 amostras).
- **Banco de testes da IA (F9.1):** `bench/parts.json` + `tests/aibench.py`. Mede a IA **sem
  cliques** (preset inicial + método `ai`) contra a peça de verdade, não contra a própria
  segmentação: por peça, pontos que o pocket tem que conter (`point`), regiões (`rrect`: a placa
  do Pi pelo desenho oficial, posta pelos furos) e faixas de medida (`size`), no referencial da
  segmentação (mm, Y para cima, antes de nível e giro), cada uma com sua tolerância (padrão
  0,3 mm, o limite do aviso de corte). Cada peça registra `expect` (`pass`/`fail`, a falha com
  `note`). `test_aibench` testa a pontuação e os dados sem modelo e, com o modelo local (como
  `test_segment_ai`), confere a expectativa de cada peça: uma peça que muda de resultado faz o
  teste falhar até a expectativa ser atualizada, no commit da mudança.
  `.venv/Scripts/python tests/aibench.py [peça …] [--view]` imprime a tabela e grava a imagem
  de cada peça (pocket e referências) em `scratch/aibench/out/`.
- **JS:** `tests/js/*.test.mjs` com `node --test`, chamado por `test_js` (pula sem node).
- **Sem v1:** `test_no_v1` (ver [Regras](#regras)).

## Decisões

- **D1 — GUI: app web local** (stdlib `http.server` + HTML/JS/SVG, sem build, sem dependência
  Python nova). Qt (PySide6) seria +~200 MB; ficou como plano B e não foi preciso.
- **D2 — Git:** a v2 foi feita no branch `v2`; `master` avançou por fast-forward ao fim de cada
  fase, com o OK do usuário.
- **D3 — Idioma:** o app inteiro em inglês (ver [Regras](#regras)).
- **D4 — Testes do JS com `node --test`**, só em desenvolvimento, com vetores compartilhados.
- **D5 — Skill `/ptoo` descontinuada** na v2 (fica em `v1/`); o laço "rodar → olhar → ajustar"
  é o próprio app, e a automação por agente volta pela F7 (MCP).
- **D6 — Itens já mapeados migrados** para `samples/`: as fotos na F0 (alimentam o golden) e os
  `.adjust.json` virando projetos na F4.
- **Empacotamento (F5.2):** `pyproject.toml` com setuptools, versão de `ptoo.__version__`,
  comando `ptoo`, `ptoo/web` como dado do pacote, Python ≥ 3.11 (piso do numpy 2.5; testado em
  3.14). Faixas: `numpy>=2.5,<3`, `opencv-python>=5.1,<6` (D7; a suíte passa com a 5.1.0.95).
- **Predefinição inicial:** `photo_detailed` na F5.3; desde a F9.5, `ai` (a mesma com a IA),
  com a foto como comparação e reserva sem o modelo (ver [Predefinições](#predefinições)).
- **D7 — IA no `cv2.dnn` do OpenCV 5.1, sem dependência nova (F6.1).** O OpenCV 4.13 não
  carrega os modelos do tipo SAM (o importador antigo recusa entradas de tamanho dinâmico); o
  motor novo de DNN do 5.1 carrega EfficientSAM-Ti e MobileSAM com o mesmo resultado do
  `onnxruntime` (0–3 pixels de diferença na máscara) e tempo igual ou menor (codificador por
  foto ~0,5 s no MobileSAM, ~1,2 s no EfficientSAM-Ti). Por isso o projeto subiu para o
  OpenCV 5.1 em vez de aceitar o `onnxruntime`. Preço: o resultado muda um pouco, porque o
  5.1 faz os warps de outro jeito — o `warpPerspective` interpola com mais precisão (erro
  máximo 0,50 nível de cinza contra 2,25 do 4.13, medido contra a bilinear exata) e o
  `warpAffine` arredonda a coordenada de outro jeito. Nada mais no pipeline muda: com os warps
  do 4.x emulados, a v2 no 5.1 dá o golden da v1 byte a byte (ver [Testes](#testes)).
- **D8 — MCP à mão sobre a stdlib (F7.1).** O SDK oficial `mcp` (2.3) traz ~15 dependências
  diretas (pydantic, starlette, uvicorn, httpx, cryptography via pyjwt, pywin32…), quase todas
  para transportes HTTP e autenticação que um servidor local em stdio não usa. Em stdio o MCP é
  JSON-RPC linha a linha: ~250 linhas de protocolo, testáveis sem rede, no estilo do
  `server.py`. O que importa ao agente — ferramentas com esquema, texto e imagem, erros
  legíveis — é igual nos dois; o custo é acompanhar o protocolo à mão (a F7.3 confere com um
  agente real).
- **D9 — Texto do `base.svg` em inglês.** O comentário e o rodapé de impressão vinham da v1
  em pt-BR sem acento, e o contrato da F0.5 era o arquivo byte-idêntico. Traduzir não toca a
  geometria — marcadores, marcas de canto e anel-guia ficam com os mesmos bytes, e o rodapé
  continua na margem, fora do miolo — então as bases já impressas seguem valendo. O contrato
  passou a ser a geometria idêntica à da v1, mais o hash do arquivo novo.
