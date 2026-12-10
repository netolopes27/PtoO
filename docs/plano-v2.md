# Plano da v2 — PtoO com a GUI como app principal

Status: **em implementação** (F0–F4 fechadas; F5 a seguir). Este documento é a fonte única do plano;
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

O mesmo motor atende mais duas portas de entrada: a **CLI de lote** (processar sem abrir o
app) e, no futuro, **agentes de IA via MCP** (F7). Nenhuma delas é a interface principal — o
app é. O objetivo final não muda: a cavidade (pocket) para gridfinity, e o fluxo termina no SVG
em mm.

## 3. Regras da reescrita

- **Independência total da v1.** A v2 roda sozinha; **nada** importa, lê ou referencia arquivos
  de `v1/` em tempo de execução ou de teste. O que a v2 precisar da v1 é **copiado** para a
  raiz (permissão temporária de duplicação, válida enquanto `v1/` existir). Apagar `v1/` não
  pode quebrar nada — isso vira uma checagem no fim de cada fase.
- **Copiar, depois mudar.** Código trazido da v1 entra primeiro como cópia fiel com os testes
  correspondentes verdes; só então é refatorado. Assim cada mudança de comportamento é
  visível contra uma referência que passava.
- **Paridade medida.** Antes de mexer no pipeline, a v1 é rodada nas imagens de amostra e as
  métricas (obj W×H, pocket W×H, contém, nº de Béziers) são gravadas como **dados** em
  `tests/golden/v1_metrics.json`, junto com os **parâmetros usados** em cada uma (ver F0). A v2
  é testada contra esses números com tolerância declarada; divergência intencional é registrada
  no commit com o porquê.
- **Convenções** (detalhe no [AGENTS.md](../AGENTS.md)): código em inglês; **todo texto que o
  usuário vê no app em inglês** (D3); docs e comentários em pt-BR (README em inglês); unidades
  em mm; TDD-first; deps só no `./.venv/`; nunca `cv2.imread`/`cv2.imwrite` (caminhos com
  acento); mensagens de commit com o porquê.
- **Sem dependência de runtime nova** além de `numpy` + `opencv-python`. Exceções só por decisão
  explícita: D7 (modelo de IA) e D8 (SDK do MCP), ambas em aberto. O Node da D4 é só de
  desenvolvimento (testes do JS); o app não precisa dele para rodar.

## 4. Arquitetura

### 4.1 Pastas

```
ptoo/                    pacote da v2
  __main__.py            `python -m ptoo` → subcomandos: gui | run | target | mcp
  imageio.py             load_image / write_image (unicode-safe, EXIF)
  target.py              layout da base ArUco (ex-calibration_target.py, puro)
  target_svg.py          renderiza base.svg (ex-make_calibration_target.py)
  rectify.py             detecção ArUco + homografia + recorte do miolo
  segment_photo.py       normalize_illumination + segment_tool (+ shadow remove/texture)
  segment_trace.py       segment_trace (scan do traço a caneta)
  segment_ai.py          (F6) segmentação por modelo: clique na peça + refino clássico
  maskops.py             level, symmetry, regularize, humble
  geom.py                geometria pura (cópia do geom.py da v1)
  fit/                   anchored.py, primitives.py, shapes.py, contained.py
  editcore.py            operações de edição de nós (núcleo puro da v1) — a referência
  svg.py                 emissão do SVG final e do overlay
  project.py             arquivo de projeto .ptoo.json (+ importador do .adjust.json da v1)
  pipeline.py            Params / Result + estágios com cache
  session.py             a ÚNICA API: abrir, rodar, editar, métricas, salvar (§4.5)
  server.py              adaptador HTTP local (stdlib) do app web
  mcp_server.py          (F7) adaptador MCP (stdio) para agentes de IA
  web/                   index.html, app.js, editor.js, style.css (sem build)
tests/
  fixtures/              thermpro.jpg, thermpro_traced.jpg, … (cópias)
  golden/                v1_metrics.json (+ vetores de teste compartilhados Python/JS)
  js/                    testes do editor.js (`node --test`, D4)
samples/                 itens de exemplo: fotos (F0) e seus projetos .ptoo.json (F4)
base.svg                 o alvo impresso — byte-compatível com o da v1
docs/                    design.md, manual.md, historico.md, este plano
```

### 4.2 Pipeline com estágios e cache

`Params` (dataclass, defaults = os da v1) substitui os ~30 kwargs; `Result` (dataclass) substitui
as tuplas variáveis. O pipeline é uma cadeia de estágios, cada um com cache pela fatia de
parâmetros (e de edições) que ele usa:

```
rectify(img, dict)            ← caro, 1× por imagem
  → segment(params.seg)       ← método: photo | trace | ai (F6)
  → mask_ops(params.mask)     ← level, symmetry, regularize, humble
  → orient(edits.rot)         ← giro manual: gira foto + máscara juntas
  → outline(edits.pins/segs)  ← pins e segmentos fixos deformam/costuram a silhueta
  → fit(params.fit)           ← min-dist, line/arc tol, shape…
  → metrics                   ← contém, folga, nós
```

Mudar `min-dist` refaz só `fit` + `metrics`; é isso que viabiliza a prévia ao vivo. O cache
vive no objeto de sessão — sem estado global.

### 4.3 Edições e reajuste

Na v1 o editor ficava **depois** do pipeline, então nunca houve conflito entre editar e mudar
parâmetro. No app os dois convivem, e a regra precisa ser explícita:

- O que o usuário faz no editor é guardado como **restrição** que sobrevive a um reajuste:
  **giro**, **pins** (todo nó reposicionado vira pin, como na v1) e **segmentos fixos** (trecho
  entre dois pins). Elas entram no pipeline nos estágios `orient`/`outline` acima.
- Mudar um parâmetro depois de editar **refaz o ajuste respeitando as restrições**; o que não é
  restrição (ex.: nó inserido e não movido) é recalculado. O app avisa antes quando houver
  edição livre que seria perdida.
- O que se salva é **exatamente a curva na tela** (WYSIWYG, como na v1); o projeto guarda as
  restrições para a próxima sessão poder reajustar.

Isso substitui o `pan_mm` da v1 (que comprovadamente não tinha efeito no SVG): o deslocamento
fino da v2 é uma restrição real ou não existe.

### 4.4 GUI: app web local (D1)

- `python -m ptoo gui [imagem|projeto]` sobe um `ThreadingHTTPServer` em `127.0.0.1` (porta
  livre) e abre o navegador. O front é HTML + JS (módulos ES) + SVG, sem npm/build.
- **API HTTP** (esboço, espelho da `session.py`): `open` (caminho ou upload) · `rectified`
  (imagem) · `run` (params → cúbicas + métricas + contorno da máscara) · `edit` (op de nó →
  curva + métricas) · `save` (SVG + projeto).
- **Layout:** painel lateral de parâmetros agrupados (Input · Segmentation · Shape/Symmetry ·
  Pocket) com **predefinições** desde a F2 (tiradas das receitas vencedoras da v1) e uma seção
  Advanced; área de desenho ocupando o resto; barra de métricas fixa; barra de ferramentas curta.
- **Desenho:** a foto é um `<img>` e o contorno um `<svg>` por cima, com zoom/pan por transform
  CSS (sem re-encode da imagem a cada frame, ao contrário do tkinter).
- **Editor:** ferramentas Select (V) · Insert node (P) · Measure (M); seleção por retângulo;
  alças de Bézier editáveis (não só nós on-curve); Ctrl+Z / Ctrl+Shift+Z, Del, Esc, espaço +
  arrastar para mover a vista, setas para nudge fino; fixar nó por botão/atalho explícito em
  vez de duplo-clique escondido; giro fino como campo numérico no inspetor; simetria e retas
  como na v1, com o estado sempre visível; aviso ao sair com alterações não salvas.
- **Onde mora a geometria da edição:** a **referência é o Python** (`editcore.py`, chamado pela
  `session.py`) — é ele que o MCP e a CLI também usam. O `editor.js` tem uma **cópia** do
  re-traçado (Catmull-Rom G1, cap de handles, de-loop) só para o arrastar responder na hora;
  ao soltar, o cliente manda a operação para a sessão e passa a exibir a curva que ela devolve.
  Assim a tela termina sempre na curva oficial (WYSIWYG) e as duas implementações são
  mantidas iguais por **vetores de teste compartilhados** em `tests/golden/`, rodados pelos
  testes Python e pelo `node --test` (D4).

Alternativa considerada: **Qt (PySide6)** — app desktop nativo, toda a geometria em Python, mas
+~200 MB de dependência. Plano B só se o app web esbarrar em algo.

### 4.5 Uma API, três adaptadores

`ptoo/session.py` expõe as operações como funções de Python comuns, com entrada e saída
**serializáveis em JSON** (parâmetros, restrições, cúbicas, métricas, avisos estruturados com
código — não só texto) e imagens como bytes PNG:

```
                 ┌── server.py      (app web: HTTP/JSON)       F2
session.py ──────┼── __main__ run   (CLI de lote)              F1
                 └── mcp_server.py  (agentes: MCP/stdio)       F7
```

Regra: nenhum adaptador tem lógica própria de pipeline nem de edição; se um precisar de algo
novo, a operação nasce em `session.py` e serve aos três. É isso que deixa a segmentação por IA
(F6) chegar ao app, à CLI e ao MCP de uma vez, como mais um valor do seletor de método. O app e
o MCP rodam em **processos separados**; o que um faz chega ao outro pelo arquivo de projeto.

### 4.6 Projeto em vez de sidecar

O `.adjust.json` da v1 guardava só o ajuste manual; os parâmetros viviam na linha de comando
(ou na memória da skill). A v2 grava `<nome>.ptoo.json` ao lado da imagem com **imagem +
método + parâmetros + restrições** (giro, pins, segmentos fixos) + versão do formato. Abrir o
projeto restaura a sessão inteira, no app, na CLI (`python -m ptoo run foo.ptoo.json`) ou no
MCP. Um importador lê o `.adjust.json` da v1 (o formato é copiado para o código da v2, não lido
de `v1/`).

## 5. O que copiar da v1 (inventário)

| Da v1 | Para a v2 | Observação |
|---|---|---|
| `base.svg`, `calibration_target.py`, `make_calibration_target.py` | `base.svg`, `ptoo/target.py`, `ptoo/target_svg.py` | contrato da base impressa — tem de continuar idêntico (bases já impressas seguem valendo) |
| `geom.py` | `ptoo/geom.py` | cópia fiel + testes nível A |
| `photo_to_outline.py` | dividido entre `rectify`, `segment_*`, `maskops`, `fit/`, `svg`, `project`, `pipeline` | cópia por função, testes junto |
| núcleo puro de `outline_editor.py` | `ptoo/editcore.py` (+ cópia do re-traçado em `editor.js`) | a view tkinter **não** é copiada |
| `tests/*` | `tests/*` | portados por módulo; contagem canônica nova |
| `thermpro.jpg`, `thermpro_traced.jpg` | `tests/fixtures/` | fixtures de teste |
| `images/*.jpg` (+ `.adjust.json`) | `samples/` | fotos na F0; projetos pelo importador na F4 (D6) |
| receitas vencedoras em `.claude/skills/ptoo/runs.tsv` | parâmetros do golden (F0) e predefinições (F2) | copiadas como dados |
| `requirements.txt` | `requirements.txt` | mesmas faixas (numpy 2.x, opencv 5.x) |
| conhecimento em `docs/design.md`, `manual.md`, `historico.md` | docs novos da v2 | reescritos; decisões e medições relevantes citadas, não coladas |

Não vão para a v2: a view tkinter; as flags `--edit` (o app é o editor), `--inkscape` (o overlay
editável vira opção do salvar) e `--polyline`; o `pan_mm` (§4.3); a skill `/ptoo` e seus
adaptadores (D5 — sucessor na F7).

## 6. Fases

Cada fase termina com suíte verde, commit(s) com o porquê e a checagem "v2 roda sem `v1/`".

### Núcleo e app (F0–F5)

- **F0 — Fundação.** Estrutura de pastas, `requirements.txt`, runner de testes, cópia dos
  fixtures e das fotos de `samples/`. **Golden:** rodar a v1 (de dentro de `v1/`) em cada
  amostra com a receita vencedora do `runs.tsv` — adaptada onde ela usava o `--in2`, removido
  na própria v1 — e **sem** o `.adjust.json` (o golden mede o pipeline; as restrições têm
  paridade própria na F4); gravar parâmetros + métricas em `tests/golden/v1_metrics.json`.
  Portar `geom` e `target` (+ `base.svg` byte-idêntico) com seus testes.
- **F1 — Pipeline e sessão.** Pacote `ptoo/` com os estágios copiados da v1, `Params`/`Result`,
  cache por estágio, sem estado global; `editcore.py`; `session.py` como a API única; CLI de
  lote `python -m ptoo run` sobre ela. Paridade com o golden.
- **F2 — App: visualizar e calibrar.** Servidor + front: abrir imagem, ver a retificação,
  painel de parâmetros com predefinições e prévia ao vivo, métricas, salvar SVG. Ainda sem
  edição de nós. **Fim da F2 = merge em `master`** (D2); até a F3, quem precisar editar nós
  ainda usa a v1 em `v1/`.
- **F3 — App: editor.** Ferramentas, seleção, alças, undo/redo, atalhos, medir, simetria,
  retas, fixar nós; restrições aplicadas ao reajuste **na sessão em memória** (§4.3);
  `editor.js` com seus testes e os vetores compartilhados.
- **F4 — Projeto e persistência.** `.ptoo.json` em disco (salvar/abrir em app, CLI e sessão),
  importador do `.adjust.json` da v1 com paridade medida contra a v1 **com** sidecar, migração
  dos itens de `samples/` (D6), overlay de conferência no salvar.
- **F5 — Acabamento.** README (inglês) e docs (pt-BR) da v2, `pyproject.toml`, revisão das
  predefinições com o uso real, e o que sobrar do roadmap herdado (abaixo).

### Depois da v2 utilizável (F6–F7)

- **F6 — Segmentação por IA.** Terceiro método ao lado de foto e traço: o usuário clica na peça
  (e, se precisar, num ponto de sombra como "não é peça") e um modelo do tipo SAM devolve a
  máscara. A IA decide **o que** é peça — o ponto fraco do pipeline clássico (sombra, reflexo,
  metal claro no papel branco) — e o refino clássico da v1 (watershed/gradiente numa faixa
  estreita) decide **onde** fica a borda, porque o modelo trabalha em ~1024 px (~0,2–0,5 mm
  por pixel no miolo). Bordas aprendidas (HED/PiDiNet) entram como reforço do "apoio visual" do
  `humble`. **1º passo: prova de viabilidade** — o modelo roda no `cv2.dnn` (sem dependência
  nova) ou exige `onnxruntime`? (D7). Modelo baixado na 1ª vez que for usado, fora do git;
  inferência uma vez por foto (cache do estágio). **Critério:** só vira padrão se medir melhor
  que a segmentação clássica, tendo como referência o **scan do traço a caneta** da mesma peça
  (sem sombra nem paralaxe) — o que pede mais pares foto + scan além do thermpro.
- **F7 — Servidor MCP** (`python -m ptoo mcp`, stdio, só local). Expõe a `session.py` como
  ferramentas para agentes (Claude Code, Gemini, …): abrir imagem ou projeto, ler/alterar
  parâmetros, rodar, ler métricas, **ver o overlay como imagem** (o agente enxerga o contorno
  sobre a foto), editar nós/pins, salvar SVG + projeto e processar uma pasta em lote. É o
  sucessor da skill `/ptoo` (D5): o laço "rodar → olhar → ajustar" vira um agente usando essas
  ferramentas, em vez de um procedimento que monta linhas de comando e lê stdout.

### Roadmap herdado da v1 (reavaliado na F5.4)

- **Peça clara/metálica no papel branco:** fica com a F6 — a v1 apontava uma base escura como
  saída; a segmentação por IA pode resolver sem trocar a base impressa. Decidir depois da
  medição da F6.
- **Aviso de contorno tocando a borda da imagem:** feito na F5.4 (`outline_at_image_edge`).
- **Variantes de segmentação do traço** (linha central da faixa, traço aberto): adiadas até
  haver mais scans de traço — hoje só o thermpro tem, e uma variante só entra medida contra o
  `segment_trace` atual. Os pares foto + scan que a F6 pede servem às duas.
- O `pan_mm` sem efeito já está resolvido pelo §4.3.

## 7. Decisões

### Fechadas (dez/2026)

- **D1 — Tecnologia da GUI: app web local** (stdlib `http.server` + HTML/JS/SVG, sem build e sem
  dependência Python nova). PySide6 fica como plano B.
- **D2 — Git:** a v2 é feita no branch `v2`; `master` segue com a v1 na raiz até o merge ao
  **fim da F2** (abrir foto, calibrar ao vivo e salvar o SVG).
- **D3 — Idioma: o app inteiro em inglês.** Todo texto que o usuário vê — interface, mensagens
  e avisos da CLI e do MCP, erros, rótulos e metadados dos arquivos gravados (SVG, projeto) —
  sai em inglês, como o código e o README. Documentação em `docs/` e comentários do código
  seguem em pt-BR.
- **D4 — Testes do JS do editor: sim, com `node --test`**, só em desenvolvimento, com vetores de
  teste compartilhados com o Python (§4.4).
- **D5 — Skill `/ptoo`: descontinuada na v2** (fica só em `v1/`). A calibração ao vivo no app faz
  o papel dela, e a automação por agente volta pela F7 (MCP), não como skill.
- **D6 — Itens já mapeados: migrados** para `samples/` — as fotos na F0 (alimentam o golden) e os
  `.adjust.json` viram projetos `.ptoo.json` pelo importador da F4.

### Em aberto (decidir quando a fase chegar)

- **D7 — Dependência da IA (F6).** Se o modelo não rodar no `cv2.dnn`, aceitar `onnxruntime`
  no venv (~20–50 MB) como primeira exceção à regra de dependências? E qual modelo (MobileSAM
  leve vs SAM 2 mais preciso) — decidido pela medição da prova de viabilidade.
- **D9 — Texto dentro do `base.svg`.** O comentário e o rodapé de impressão da base estão em
  pt-BR (sem acento), herdados da v1; D3 pede inglês, mas o contrato da F0.5 é o arquivo
  **byte-idêntico**. Traduzir não muda a geometria (as bases impressas seguem detectáveis), só
  o hash. Decidir: manter byte-idêntico ou traduzir e fixar o novo hash.
- **D8 — Implementação do MCP (F7).** Protocolo à mão sobre stdlib (JSON-RPC em stdio, sem
  dependência) ou o SDK oficial `mcp` para Python (menos código, +1 dependência).

## 8. Progressão da implantação

Rastreador vivo: marque `[x]` ao concluir cada item **no mesmo commit** que o conclui, e
atualize "Próximo passo". Fase só fecha com suíte verde e a checagem "v2 roda sem `v1/`".

**Como retomar com contexto limpo:** branch `v2` → ler [AGENTS.md](../AGENTS.md), este plano
(§3 regras, §4 arquitetura, §8 progresso) e `git log --oneline` do branch. A v1 de referência se
consulta em `v1/` (nunca importada).

**Próximo passo:** F5.1 — README (inglês) e `docs/` (pt-BR) da v2; plano esvaziado nos docs autoritativos.

### Planejamento — concluído

- [x] v1 congelada em `v1/` (commit `f291bc7`, tag `v1-final`; 302 testes verdes lá dentro)
- [x] Plano escrito, revisado e com D1–D6 fechadas (commits `8f5d3ba` … `1377917`)

### F0 — Fundação

- [x] F0.1 Esqueleto: `ptoo/__init__.py`, `ptoo/__main__.py` (subcomandos vazios),
  `tests/run_tests.py`, `requirements.txt` copiado, `.gitignore` revisado
- [x] F0.2 Fixtures: `thermpro.jpg`, `thermpro_traced.jpg` → `tests/fixtures/`; fotos de
  `v1/images/*.jpg` → `samples/` (os `.adjust.json` da v1 vieram junto, como dados para o
  importador da F4 — assim a F4 não depende de `v1/` ainda existir)
- [x] F0.3 Golden: script em `scratch/` roda a v1 (de dentro de `v1/`, sem sidecar) com a receita
  vencedora do `runs.tsv` por amostra; grava parâmetros + métricas em
  `tests/golden/v1_metrics.json` (11 casos; v1 determinística — duas rodadas idênticas)
- [x] F0.4 `ptoo/geom.py` (cópia fiel) + testes nível A portados (os que dependem de funções
  do pipeline — `enforce_min_radius`, `coverage`, `homography_from_corners` — vão com a F1)
- [x] F0.5 `ptoo/target.py` + `ptoo/target_svg.py` + `base.svg` byte-idêntico ao da v1 (teste) +
  `python -m ptoo target` (SHA-256 fixado no teste; `.gitattributes` mantém o `base.svg` em LF)
- [x] F0.6 Checagem "v2 sem `v1/`" automatizada (teste que falha se algo da v2 citar `v1/`):
  `tests/test_no_v1.py` varre código/dados da v2 e roda a suíte numa cópia da árvore sem `v1/`

### F1 — Pipeline e sessão

- [x] F1.1 `imageio.py` (unicode-safe, EXIF) + testes
- [x] F1.2 `rectify.py` + testes sintéticos ArUco
- [x] F1.3 `segment_photo.py` e `segment_trace.py` + testes
- [x] F1.4 `maskops.py` (level, symmetry, regularize, humble) + testes
- [x] F1.5 `fit/` (anchored, primitives, shapes, contained) + testes
- [x] F1.6 `svg.py` (SVG final + overlay)
  - Também vieram `contour.py` (extração, preparo p/ impressão, métricas), `constraints.py`
    (giro, pins, segmentos fixos) e `diag.py` (avisos com código). Cortes p/ evitar ciclos:
    `fit/anchors.py` (âncoras) separado de `fit/anchored.py`; `fit/symmetry.py` (simetria +
    utilidades de cúbica). Pendentes de portar (dependem do pipeline/editor): os testes da v1
    que usam `generate_outline`, `polygon_to_svg`, `_fit_for_output`, o cache do fit, o sidecar
    (`load/save_adjust` → F4) e `cubics_through_nodes` (F1.8).
- [x] F1.7 `pipeline.py`: `Params`/`Result`, estágios com cache, sem estado global
  - Fora dos `Params` por serem inertes no SVG ancorado (A/B na v1: `--clearance 2 --min-radius 4` deu SVG byte-idêntico): `clearance`, `min_radius`; também `pan_mm` (§4.3) e `--polyline` (§5). `Edits` = giro + pins + segmentos fixos.
- [x] F1.8 `editcore.py` (núcleo puro do editor da v1) + testes
- [x] F1.9 `session.py` (API única, JSON) + `python -m ptoo run`
- [x] F1.10 Paridade com o golden dentro da tolerância declarada
  - Resultado: **exata** nos 11 casos — métricas iguais às impressas pela v1 e o `d` do SVG byte-idêntico (SHA-256 gravado no golden como `svg_d_sha256`). Tolerância declarada em `tests/test_parity.py`. Os testes da v1 do sidecar (`load/save_adjust`) ficam para a F4.2; os de plumbing de kwargs viraram o teste dos defaults de `Params`.

### F2 — App: visualizar e calibrar

- [x] F2.1 `server.py` (127.0.0.1, porta livre, abre o navegador) sobre a `session.py`
- [x] F2.2 Front: abrir imagem, foto retificada, zoom/pan por CSS
- [x] F2.3 Painel de parâmetros com predefinições e prévia ao vivo; barra de métricas
- [x] F2.4 Salvar SVG
  - Conferido no navegador sobre o thermpro: a receita do golden no painel dá a mesma linha da v1 (24 Béziers, pocket 67.68 × 70.95, contém 0.9999, firme 95%) e o SVG salvo tem essa medida. Predefinições e campos do painel são dados em `ptoo/presets.py`. Imagem enviada pelo navegador não tem caminho: o SVG é baixado.
- [x] F2.5 Docs mínimos de uso; **merge `v2` → `master`** (D2)
  - README (inglês) da v2 escrito; `master` avançado até a v2 por fast-forward (local).

### F3 — App: editor

- [x] F3.1 `editor.js`: seleção (clique e retângulo), mover, inserir, excluir, alças de Bézier
- [x] F3.2 Undo/redo, atalhos, aviso de alterações não salvas
- [x] F3.3 Medir, simetria, retas, giro fino, fixar nós
- [x] F3.4 Restrições aplicadas ao reajuste na sessão (§4.3)
  — `run` sem `edits` reaplica giro + pins + segmentos fixos; nó movido vira pin, endireitar
  fixa as pontas, mexer numa alça fixa o nó e os vizinhos; o resto (inserir/excluir nó
  calculado, espelhar) conta em `free_edits`. Re-traçado LOCAL (`ptoo/editcurve.py`): fora
  dos vizinhos da edição a curva continua bit a bit a ajustada (na v1 a curva toda virava
  Catmull-Rom ao abrir); numa curva Catmull-Rom o resultado é idêntico ao da v1 (teste).
  Desfazer/refazer na sessão; `rotate(deg)` gira pins e segmentos junto.
- [x] F3.5 Testes `node --test` + vetores compartilhados Python/JS
  — `tests/golden/editcurve_vectors.json` (11 casos: mover, emenda, inserir, excluir,
  endireitar, vizinho de reta, alças, de-loop) gerado por `tests/test_editcurve.py
  --write-vectors`; o Python confere que o arquivo ainda é a sua saída, `node --test tests/js/`
  confere o `curve.js`, e `tests/test_js.py` roda o node dentro da suíte (pula sem node).
  Editor conferido no navegador (thermpro): mover, alça, desfazer/refazer, inserir, excluir,
  medir, reajuste mantendo pins, giro de ±1,5°, simetria em par, reta em par.

### F4 — Projeto e persistência

- [x] F4.1 `project.py`: `.ptoo.json` (salvar/abrir em app, CLI e sessão)
  — formato `ptoo-project` v1: imagem (caminho relativo), `Params` completos, restrições,
  curva editada (com as edições livres) + nº de edições livres, SVG e métricas; versão mais
  nova é recusada, gravação atômica. Reabrir devolve a curva bit a bit. App: Save grava SVG +
  projeto; abrir uma imagem com projeto ao lado abre o projeto. CLI: `run x.ptoo.json` (flags
  mudam só aqueles parâmetros e reaplicam as restrições); `run foto.jpg` grava o projeto mas
  nunca sobrescreve um existente (`--no-project` pula).
- [x] F4.2 Importador do `.adjust.json` da v1 + paridade com a v1 **com** sidecar
  — `project.edits_from_v1_adjust` / `import_v1_adjust` (`pan_mm` descartado com aviso: não
  chegava ao SVG da v1). Golden `tests/golden/v1_sidecar_metrics.json` (v1 rodada com o
  sidecar ao lado da foto; o conteúdo do sidecar vai dentro do golden), gerado por
  `scratch/make_golden_sidecar.py`. Paridade **exata** em one_blade, pi_up e zoerax: métricas
  e `d` do SVG byte a byte, pelo `Pipeline`, pela sessão e pela CLI. Abrir uma imagem com
  sidecar e sem projeto aplica o sidecar no 1º run (como a v1), com aviso. Correção da F3.4
  achada aqui: a curva que nasce de um run com restrições não é mais re-traçada (pins e retas
  só são marcados) e, sem edição, as restrições reaplicadas são as do run — antes o SVG da
  sessão divergia da saída do ajuste. Pin que não cai num nó vira marcador (`extra_pins`).
  Os testes de leitura do sidecar da v1 têm equivalentes no importador; os de ida-e-volta não
  se aplicam (a v2 grava projetos).
- [x] F4.3 Migração dos itens de `samples/` para projetos (D6)
  — 8 fotos → 8 projetos (receita do golden; case_usb com a genérica vencedora, a variante
  rect fica só no golden), por `scratch/migrate_samples.py`. Os 3 `.adjust.json` viraram as
  restrições dos projetos de one_blade, pi_up e zoerax e saíram de `samples/` (o conteúdo
  original está no golden com sidecar). O projeto só grava a curva quando ela foi editada:
  sem edição, reabrir segue o pipeline. `tests/test_samples.py` amarra projetos, receitas e
  sidecars.
- [x] F4.4 Overlay de conferência no salvar
  — `svg.render_check_overlay`: a curva GRAVADA (ciano sobre halo escuro, como no app) +
  o contorno da máscara (vermelho fino) + trechos incertos (laranja) sobre a foto retificada.
  O Save do app grava `_overlay_<nome>.png` ao lado do SVG (também para imagem enviada pelo
  navegador quando há destino); a CLI usa o mesmo overlay. O "Mask overlay" do app segue só
  com a máscara. Conferido no navegador: projeto da zoerax reaberto com receita, giro −1,9°,
  18 pins e as métricas da v1 com sidecar; Save numa cópia do thermpro editada gravou SVG +
  overlay (mostrando a edição) + projeto, e `ptoo run` desse projeto regravou o SVG idêntico.

### F5 — Acabamento

- [ ] F5.1 README (inglês) e `docs/` (pt-BR) da v2; plano esvaziado nos docs autoritativos
- [x] F5.2 `pyproject.toml`
  — setuptools, versão lida de `ptoo.__version__`, comando `ptoo`, `ptoo/web` como dado do
  pacote, Python ≥ 3.11 (piso do numpy 2.5; testado só em 3.14). O `requirements.txt` pedia
  `opencv-python>=5.0`, mas o venv em que a suíte passa tem a 4.13.0.92: as duas faixas viram
  `>=4.13,<6`. `tests/test_packaging.py` confere tudo lendo o pyproject (sem setuptools no venv,
  nada é baixado para construir o pacote).
- [x] F5.3 Revisão das predefinições com o uso real
  — as 5 predefinições de foto rodaram nas 8 amostras (com limiar, eixo e raio de cada peça).
  Os defaults puros deixam o pocket menor que a peça em 5 de 8 (até −1,08 mm na trena, que não
  tinha receita vencedora na v1); `photo_tight` e `photo_rect` caem para contém ≈ 0,98 nos Pi;
  `photo_fine` segura todas mas com até 118 nós; `photo_detailed` segura todas (contém
  ≥ 0,998, folga ≥ −0,26 mm) com menos nós e é a vencedora da v1 em 4. Ela vira a
  predefinição INICIAL do app ("Photo · general", 1ª da lista; thermpro: folga −0,22/+0,18 →
  0/+0,03 mm); os defaults puros viram "Plain defaults", no fim. `ptoo run` sem flags segue
  nos defaults (paridade com a v1) e ganha `--preset`. `tests/test_presets_real.py` segura a
  escolha (~11 s).
- [x] F5.4 Roadmap herdado (§6) reavaliado
  — aviso `outline_at_image_edge` quando a máscara encosta na borda da área branca (≥ 0,5 mm
  por lado, com o comprimento em mm): medido nas 8 amostras e nos 2 fixtures, só a zoerax
  encosta (~21 mm na borda de baixo; folga mínima das outras ≥ 19,9 mm). É só aviso — as
  métricas e o SVG não mudam. Peça clara/metálica fica com a F6; variantes do traço esperam
  mais scans (§6).

### F6 — Segmentação por IA

- [ ] F6.1 Prova de viabilidade: `cv2.dnn` vs `onnxruntime` → decidir D7
- [ ] F6.2 Mais pares foto + scan do traço como referência de medição
- [ ] F6.3 `segment_ai.py` (cliques + refino clássico) no seletor de método
- [ ] F6.4 Medição contra a segmentação clássica; decidir se vira padrão

### F7 — Servidor MCP

- [ ] F7.1 Decidir D8 (stdlib vs SDK `mcp`)
- [ ] F7.2 `mcp_server.py` sobre a `session.py` (inclui overlay como imagem e lote)
- [ ] F7.3 Teste de ponta a ponta com um agente real
