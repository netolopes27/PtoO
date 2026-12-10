# Plano da v2 — PtoO com a GUI como app principal

Status: **planejamento** (nada implementado ainda). Este documento é a fonte única do plano;
quando uma fase fechar, o que ela decidiu migra para os docs autoritativos da v2 (`design.md`,
`manual.md`) e sai daqui.

## 1. Por que uma v2

A v1 (congelada em [`v1/`](../v1/), tag `v1-final`) tem um núcleo de visão sólido e medido —
302 testes verdes — mas a **experiência de uso** é o gargalo:

- O fluxo é **CLI-first**: ~25 flags interdependentes, e a única forma de ver o efeito de uma
  delas é rodar de novo e abrir o overlay. A skill `/ptoo` existe para automatizar esse vaivém —
  sinal de que ele deveria ser a própria interface.
- O **editor de nós** (tkinter, `--edit`) é um passo no fim do pipeline, sem acesso aos
  parâmetros, com gestos escondidos (duplo-clique fixa, Shift seleciona, clique com seleção
  teleporta o grupo), sem atalhos de teclado (nem Ctrl+Z), sem confirmação ao fechar, sem
  métricas ao vivo, barra de status de uma linha só que transborda, foto que não enquadra na
  janela e redesenho total a cada movimento do mouse.
- A **estrutura** cresceu por acréscimo: `photo_to_outline.py` com 3.552 linhas (visão +
  ajuste + sidecar + CLI), `generate_outline` com ~30 kwargs e 4 flags `return_*` que mudam o
  formato da tupla, cache global (`_ANCHORED_CACHE`), help da CLI citando flags removidas.

## 2. Objetivo

Um **app local** em que o usuário abre a foto (ou o scan do traço) e sai com o SVG do pocket,
vendo tudo ao vivo:

```
abrir imagem → foto retificada → parâmetros ao lado com prévia ao vivo
  → métricas sempre visíveis (contém, folga, nº de nós) → editar nós → exportar SVG
```

A CLI continua existindo, mas como **front-end de lote** sobre o mesmo pipeline — não mais
como a interface principal. O objetivo final não muda: a cavidade (pocket) para gridfinity, e o
fluxo termina no SVG em mm.

## 3. Regras da reescrita

- **Independência total da v1.** A v2 roda sozinha; **nada** importa, lê ou referencia arquivos
  de `v1/` em tempo de execução ou de teste. O que a v2 precisar da v1 é **copiado** para a
  raiz (permissão temporária de duplicação, válida enquanto `v1/` existir). Apagar `v1/` não
  pode quebrar nada — isso vira um teste/checagem no fim de cada fase.
- **Copiar, depois mudar.** Código trazido da v1 entra primeiro como cópia fiel com os testes
  correspondentes verdes; só então é refatorado. Assim cada mudança de comportamento é
  visível contra uma referência que passava.
- **Paridade medida.** Antes de mexer no pipeline, as métricas da v1 nas imagens de amostra
  (obj W×H, pocket W×H, contém, nº de Béziers) são gravadas como **dados** em
  `tests/golden/v1_metrics.json`. A v2 é testada contra esses números com tolerância declarada;
  divergência intencional é registrada no commit com o porquê.
- **Convenções mantidas da v1:** código em inglês, docs em pt-BR (README em inglês) — e, novo na
  v2, **todo texto do app em inglês** (D3) —, unidades em
  mm, TDD-first, deps só no `./.venv/`, nunca `cv2.imread`/`cv2.imwrite` (caminhos com acento),
  mensagens de commit com o porquê.
- **Sem dependência Python nova** além de `numpy` + `opencv-python`, salvo decisão explícita
  (ver D1).

## 4. Arquitetura proposta

### 4.1 Pastas

```
ptoo/                    pacote da v2
  __main__.py            `python -m ptoo` → subcomandos: gui | run | target
  imageio.py             load_image / write_image (unicode-safe, EXIF)
  target.py              layout da base ArUco (ex-calibration_target.py, puro)
  target_svg.py          renderiza base.svg (ex-make_calibration_target.py)
  rectify.py             detecção ArUco + homografia + recorte do miolo
  segment_photo.py       normalize_illumination + segment_tool (+ shadow remove/texture)
  segment_trace.py       segment_trace (scan do traço a caneta)
  maskops.py             level, symmetry, regularize, humble
  geom.py                geometria pura (cópia do geom.py da v1)
  fit/                   anchored.py, primitives.py, shapes.py, contained.py
  svg.py                 emissão do SVG final e do overlay
  project.py             arquivo de projeto .ptoo.json (+ importador do .adjust.json da v1)
  pipeline.py            Params / Result + estágios com cache
  server.py              servidor HTTP local (stdlib) + API JSON
  web/                   index.html, app.js, editor.js, style.css (sem build)
tests/
  fixtures/              thermpro.jpg, thermpro_traced.jpg, … (cópias)
  golden/                v1_metrics.json
samples/                 fotos de itens de exemplo (ex-images/ da v1)
base.svg                 o alvo impresso — byte-compatível com o da v1
docs/                    design.md, manual.md, historico.md, este plano
```

### 4.2 Pipeline com estágios e cache

`Params` (dataclass, defaults = os da v1) substitui os ~30 kwargs; `Result` (dataclass) substitui
as tuplas variáveis. O pipeline é uma cadeia de estágios, cada um com cache pela fatia de
parâmetros que ele usa:

```
rectify(img, dict)          ← caro, 1× por imagem
  → segment(params.seg)     ← photo ou trace
  → mask_ops(params.mask)   ← level, symmetry, regularize, humble
  → outline + edits         ← pins/segmentos fixos do projeto
  → fit(params.fit)         ← min-dist, line/arc tol, shape…
  → metrics                 ← contém, folga, nós
```

Mudar `--min-dist` refaz só `fit` + `metrics`; é isso que viabiliza a prévia ao vivo. O cache
vive no objeto de sessão — sem estado global.

### 4.3 GUI: app web local (D1)

- `python -m ptoo gui [imagem]` sobe um `ThreadingHTTPServer` em `127.0.0.1` (porta livre) e
  abre o navegador. Sem dependência nova; o front é HTML + JS (módulos ES) + SVG, sem npm/build.
- **API JSON** (esboço): `POST /api/open` (caminho ou upload) · `GET /api/rectified` (imagem) ·
  `POST /api/run` (params → cúbicas + métricas + contorno da máscara) · `POST /api/metrics`
  (cúbicas editadas → contém/folga) · `POST /api/save` (SVG + projeto).
- **Layout:** painel lateral de parâmetros agrupados (Entrada · Segmentação · Forma/Simetria ·
  Pocket) com predefinições ("peça escura/cromática", "corpo cinza", "traço a caneta") e uma
  seção Avançado; área de desenho ocupando o resto; barra de métricas fixa; barra de
  ferramentas curta.
- **Desenho:** a foto é um `<img>` e o contorno um `<svg>` por cima, com zoom/pan por transform
  CSS (sem re-encode da imagem a cada frame, ao contrário do tkinter).
- **Editor:** ferramentas Selecionar (V) · Inserir nó (P) · Medir (M); seleção por retângulo;
  alças de Bézier editáveis (não só nós on-curve); Ctrl+Z / Ctrl+Shift+Z, Del, Esc, espaço +
  arrastar para mover a vista, setas para nudge fino; fixar nó por botão/atalho explícito em
  vez de duplo-clique escondido; giro e deslocamento finos como campos numéricos no inspetor;
  simetria e retas como na v1, com o estado sempre visível; aviso ao sair com alterações não
  salvas.
- **Onde mora a geometria da edição:** arrastar precisa de resposta imediata, então o
  re-traçado (Catmull-Rom G1, cap de handles, de-loop) é portado para JS no cliente; o servidor
  recalcula as métricas ao soltar. O núcleo Python equivalente continua testado (D4 decide se
  o JS também ganha testes).

Alternativa considerada: **Qt (PySide6)** — app desktop nativo com `QGraphicsView`, toda a
geometria em Python, mas +~200 MB de dependência. Fica como plano B se o app web esbarrar em
algo (ex.: integração com o sistema de arquivos).

### 4.4 Projeto em vez de sidecar

O `.adjust.json` da v1 guardava só o ajuste manual; os parâmetros viviam na linha de comando
(ou na memória da skill). A v2 grava `<nome>.ptoo.json` ao lado da imagem com **imagem +
parâmetros + edições** (giro, pins, segmentos fixos) + versão do formato. Abrir o projeto
restaura a sessão inteira; a CLI aceita o projeto (`python -m ptoo run foo.ptoo.json`). Um
importador lê o `.adjust.json` da v1 (o formato é copiado para o código da v2, não lido de
`v1/`).

## 5. O que copiar da v1 (inventário)

| Da v1 | Para a v2 | Observação |
|---|---|---|
| `base.svg`, `calibration_target.py`, `make_calibration_target.py` | `base.svg`, `ptoo/target.py`, `ptoo/target_svg.py` | contrato da base impressa — tem de continuar idêntico (bases já impressas seguem valendo) |
| `geom.py` | `ptoo/geom.py` | cópia fiel + testes nível A |
| `photo_to_outline.py` | dividido entre `rectify`, `segment_*`, `maskops`, `fit/`, `svg`, `pipeline` | cópia por função, testes junto |
| núcleo puro de `outline_editor.py` | `ptoo/editcore.py` + port JS | a view tkinter **não** é copiada |
| `tests/*` | `tests/*` | portados por módulo; contagem canônica nova |
| `thermpro.jpg`, `thermpro_traced.jpg`, `images/*` | `tests/fixtures/`, `samples/` | fixtures e amostras |
| `requirements.txt` | `requirements.txt` | mesmas faixas (numpy 2.x, opencv 5.x) |
| conhecimento em `docs/design.md`, `manual.md`, `historico.md` | docs novos da v2 | reescritos; decisões e medições relevantes citadas, não coladas |

Não vão para a v2: a view tkinter, as flags `--edit`/`--inkscape`/`--polyline` como estão (o
app cobre edição; export de overlay vira opção do salvar), a skill `/ptoo` e seus adaptadores
(ver D5).

## 6. Fases

Cada fase termina com suíte verde, commit(s) com o porquê e a checagem "v2 roda sem `v1/`".

- **F0 — Fundação.** Estrutura de pastas, `requirements.txt`, guias da raiz, cópia dos
  fixtures, `tests/golden/v1_metrics.json` gerado rodando a v1 nas amostras, runner de testes.
  Porta `geom` e `target` (+ `base.svg` byte-idêntico) com seus testes.
- **F1 — Pipeline.** Pacote `ptoo/` com os estágios copiados da v1, `Params`/`Result`, cache por
  estágio, sem estado global; CLI de lote `python -m ptoo run`. Paridade com o golden.
- **F2 — App: visualizar e calibrar.** Servidor + front: abrir imagem, ver a retificação,
  painel de parâmetros com prévia ao vivo, métricas, salvar SVG. Ainda sem edição de nós.
- **F3 — App: editor.** Ferramentas, seleção, alças, undo/redo, atalhos, medir, simetria,
  retas, fixar nós.
- **F4 — Projeto e persistência.** `.ptoo.json`, pins/segmentos fixos reaplicados, importador
  do `.adjust.json` da v1, overlay de conferência no salvar.
- **F5 — Acabamento.** README (inglês) e docs (pt-BR) da v2, `pyproject.toml`, predefinições,
  e o que sobrar do roadmap da v1 (abaixo) que fizer sentido.

Pendências herdadas do roadmap da v1 para reavaliar na v2: base escura (peça clara/metálica),
`pan_mm` que hoje não tem efeito no SVG (virar efeito real ou sair), aviso de contorno tocando a
borda da imagem, variantes de segmentação do traço.

## 7. Decisões (fechadas em dez/2026)

- **D1 — Tecnologia da GUI: app web local** (stdlib `http.server` + HTML/JS/SVG, sem build e sem
  dependência Python nova). PySide6 fica como plano B, só se o app web esbarrar em algo.
- **D2 — Git:** a v2 é feita no branch `v2`; `master` segue com a v1 na raiz. Merge em `master`
  ao **fim da F2** (abrir foto, calibrar ao vivo e salvar o SVG — o primeiro ponto em que a v2
  substitui a v1 no uso real).
- **D3 — Idioma: o app inteiro em inglês.** Todo texto que o usuário vê — interface, mensagens
  e avisos da CLI, erros, rótulos e metadados dos arquivos gravados (SVG, projeto) — sai em
  inglês, como o código e o README. Documentação em `docs/` e comentários do código seguem em
  pt-BR (convenção herdada).
- **D4 — Testes do JS do editor: sim, com `node --test`** (Node já instalado; dependência só de
  desenvolvimento, o app não precisa dele para rodar). O arrastar de nós roda no navegador e é a
  lógica mais fácil de quebrar sem perceber.
- **D5 — Skill `/ptoo`: descontinuada na v2.** A calibração ao vivo no app faz o papel dela; fica
  só em `v1/`. Se fizer falta, é reescrita depois sobre `python -m ptoo run`.
- **D6 — Itens já mapeados: migrados** (fotos + `.adjust.json` → projetos `.ptoo.json` em
  `samples/`, pelo importador da F4). As mesmas fotos alimentam o golden de paridade da F0.
