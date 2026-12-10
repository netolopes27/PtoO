# AGENTS.md

> **v1 CONGELADA (dez/2026) — só referência.** Nada aqui é editado nem importado pela v2 (raiz do repo); esta pasta pode ser apagada a qualquer momento. Estado idêntico à tag `v1-final`. Para rodar: `cd v1` e use `../.venv/Scripts/python` nos comandos abaixo.

**Guia ÚNICO para agentes de código** (Claude Code, Gemini CLI, ZCode, …) neste repositório.
[CLAUDE.md](CLAUDE.md) e [GEMINI.md](GEMINI.md) são stubs que importam este arquivo e guardam
apenas o que é específico de cada ferramenta — **conteúdo de comportamento entra AQUI** (ou nos
docs autoritativos abaixo), nunca duplicado nos stubs.

## Docs autoritativos (leia antes de tocar em áreas sensíveis)

Cada assunto tem um dono; não duplique conteúdo entre eles:

- [README.md](README.md) — guia de uso dos CLIs (em **inglês**, voltado a repo público).
- [docs/design.md](docs/design.md) — arquitetura, API, pipeline, **constantes-chave**, decisões,
  testes (contagem canônica).
- [docs/manual.md](docs/manual.md) — referência operacional de **cada flag** (o que faz, default,
  quando mexer, interações).
- [docs/historico.md](docs/historico.md) — evolução e roadmap.
- `docs/melhorias/` — **staging transitório** de planos ainda NÃO implementados (um `v0.NN.md` por
  versão). Não é doc autoritativa: ao implementar, a essência migra p/ historico+design e o plano
  é **removido**. Hoje: **vazio** (v0.20 e v0.21 foram fechados na v0.22 — ver
  [historico.md](docs/historico.md)); a pasta só volta a existir quando houver plano novo.

## O que é

**PtoO** (Photo to Outline) converte a **foto** de um objeto apoiado numa **base de calibração
impressa** (moldura de marcadores ArUco + miolo branco, `base.svg`) num **SVG em mm** com o
**contorno externo** da peça — corrigido de perspectiva/inclinação pelos marcadores, na **escala
real** e suavizado para impressão 3D. Objetivo final: a **cavidade (pocket) de encaixe** onde a
peça repousa (gridfinity personalizável). **O fluxo termina no SVG**; levar para OpenSCAD é
trabalho de um exportador externo.

## Convenções obrigatórias

- **Idioma:** *código* (identificadores, arquivos) em **inglês**; *documentação* (comentários,
  docs em `docs/`, este arquivo) em **português do Brasil** — exceto o **README, em inglês**.
  Unidades sempre **mm**.
- **TDD-first:** ao mudar comportamento, ajuste o teste **antes**. "Concluído" = suíte verde.
  Parâmetros novos nascem com *default* (os testes chamam sem os args novos).
- **Sem pip global:** `numpy` + `opencv-python` vivem **só** no venv `./.venv/`; o resto é stdlib.
  **Sempre** rode a tool e os testes com o Python do venv.
- **Caminhos fixos:** `photo_to_outline.py`, `geom.py`, `calibration_target.py`,
  `make_calibration_target.py`, `outline_editor.py` e `thermpro.jpg` ficam na **raiz**; os testes
  em `tests/`. Não mova — os testes resolvem paths relativos.
- **Imagens dos itens → `images/`:** as **fotos de entrada** dos itens mapeados e suas **saídas**
  (o `<name>.svg` entregue e os rascunhos `_overlay_*`) vivem em **`images/`**, mantendo a raiz
  limpa conforme o mapa cresce. A CLI deriva `<out>.svg` **ao lado da entrada**, então
  `--in images/foo.jpg` grava `images/foo.svg` e `images/_overlay_foo.*` sem `--out` explícito.
  **Exceções que ficam na raiz:** o alvo de calibração `base.svg` (infra impressa, não é um item)
  e as duas fixtures dos testes, de caminho fixo: `thermpro.jpg` e `thermpro_traced.jpg` (o scan
  do mesmo item contornado a caneta, entrada do `--traced`).

## Comandos

```bash
# Setup (uma vez) — requer Python 3.14 (wheel abi3 do opencv cobre 3.14)
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows; Linux/Mac: .venv/bin/python

# Suíte completa (deve ficar 100% verde; contagem canônica em docs/design.md §Testes)
.venv/Scripts/python tests/run_image_tests.py

# Um único teste (sempre com o venv)
.venv/Scripts/python -m unittest tests.test_photo_to_outline.TestAnchoredFit -v

# Gerar a base de calibração (imprimir em A4 a 100%, sem "fit to page")
.venv/Scripts/python make_calibration_target.py --out base.svg

# Rodar a tool (comando de referência)
.venv/Scripts/python photo_to_outline.py --in thermpro.jpg --out thermpro.svg \
    --shadow remove --min-dist 0.6 --smooth-mm 2 --inkscape --symmetry vertical
```

## Arquitetura e limites de camada

Cinco módulos na raiz (detalhe em [docs/design.md](docs/design.md)):

- **`calibration_target.py`** — layout do alvo, **PURO (sem OpenCV)**, fonte única do layout.
  `homography_correspondences()` é o **contrato consumido** por `photo_to_outline.py`. Mudar o
  layout aqui muda tanto o que se imprime quanto o que o detector assume — mantenha-os casados.
- **`make_calibration_target.py`** — CLI que renderiza o layout num `base.svg` impressível.
- **`geom.py`** — geometria **PURA (sem OpenCV, sem disco)**: polígono em mm, escala/homografia
  e ajuste de Béziers (Schneider). É o nível A da suíte. `photo_to_outline.py` **reexporta**
  tudo daqui, então `P.chaikin(...)` segue valendo — não importe `geom` direto no resto do
  código, e **não** faça `geom` depender de nada de cima (viraria import circular).
- **`photo_to_outline.py`** — a tool: todo o pipeline de visão **e** o CLI. Constantes-chave no
  topo do arquivo (documentadas em [docs/design.md](docs/design.md) §Constantes); as três da
  geometria pura moram em `geom.py`.
- **`outline_editor.py`** — editor de nós opcional (`--edit`), em **duas camadas**: **núcleo puro**
  (geometria, testável) + **view tkinter** (glue fino, **não** unit-testada — a view não é
  instanciada no runner headless). WYSIWYG: Finalize grava exatamente a curva exibida.

**Pipeline (entrada → SVG):** retificar por homografia ArUco (sai a dimensão real) → **segmentar**
→ *(opcionais: `--level auto`; `--symmetry`; `--humble`)* →
extrair contorno → suavizar p/ impressão → ajustar Béziers + emitir SVG. A segmentação tem **dois
algoritmos** conforme a entrada declarada (v0.22): sem flag, `--in` é a **foto** (normalizar luz +
`segment_tool`); com **`--traced`**, `--in` é o **scan do traço a caneta** (`segment_trace`: o
miolo que a tinta cerca — sem sombra, sem paralaxe). **Uma imagem por execução nos dois casos**;
do contorno em diante o caminho é o mesmo. **Modo
padrão = POCKET de encaixe** (cavidade que **contém** a peça, ≥ objeto, não busca fidelidade):
a justeza é a alavanca **`--min-dist`** (menor = mais âncoras = mais justo, **sem teto de nós**);
**`--faithful`** = modo fiel (bbox = objeto); geometria **declarada** pelo usuário vira prior
(`--shape rect`/`--corner-radius`, v0.13). Todos os nós são suaves (G1). Estágios completos em
[docs/design.md](docs/design.md) §Pipeline.

## Testes

Suíte `unittest` em `tests/`, descoberta por `tests/run_image_tests.py` (precisa do venv).
Níveis (A–F), contagem canônica e o detalhe de cada classe: [docs/design.md](docs/design.md)
§Testes — não replique a contagem em outro doc (os guias só dizem "verde").

## Saídas e git

Cada execução emite o entregável `<out>.svg` **e** um overlay `_overlay_<out>.png` (contorno em
vermelho sobre a foto retificada) — **olhe o PNG antes de aceitar o SVG**. Ambos saem **ao lado da
entrada**, isto é, em `images/` para itens mapeados (foto em `images/`). O prefixo `_` marca
rascunhos ignorados pelo git (`.gitignore`: `_overlay_*`, `_debug/`, `.venv/`, `__pycache__/`) —
o padrão `_overlay_*` casa por basename em qualquer nível, então `images/_overlay_*` também é
ignorado; o entregável `images/<name>.svg` é versionado normalmente. Os overlays em `images/`, ainda
que gitignored, são **preservados no disco** como registro visual do item — não os apague (só
`_debug/` e os tiles de zoom são transitórios). O ajuste manual do `--edit` — Rotate/Pan **e os pins**
(nós reposicionados = pontos fixos que corrigem a segmentação, v0.15) — fica num sidecar
`images/<name>.adjust.json` (**versionado** — é calibração da entrada, como o `.svg`) e é
**reaplicado automaticamente** em toda execução da CLI sobre a mesma imagem. Ele mora sempre ao
lado do `--in`, que é a **fonte da geometria** nos dois modos — com `--traced`, ao lado do scan;
os pins valem p/ a silhueta que os produziu, e as duas fontes nunca se misturam.

**Rascunhos:** `scratch/` é área de trabalho **ignorada pelo git** — scripts de uma vez, recortes,
experimentos. Nada de lá é fonte; se virar código de verdade, promova p/ a raiz ou `tests/`.

**Mensagem de commit:** assunto no imperativo dizendo *o que muda* (em pt-BR, como os docs), e
corpo com o **porquê** — a evidência que motivou (medição, comando A/B, teste que falhava).
`git log` é a primeira coisa que se lê ao voltar a um trecho: um assunto como "Update" joga esse
custo para quem vem depois, e este repo já mantém o *como* em `docs/`.

## Gotchas

- **`--dict`** do `photo_to_outline.py` **tem que casar** com o dicionário usado em
  `make_calibration_target.py` (padrão `DICT_4X4_50`) — senão a homografia falha.
- O console do Windows é cp1252; os scripts **forçam UTF-8** em `sys.stdout/stderr` (setas, `·`,
  acentos). Preserve isso se tocar I/O.
- **Nunca use `cv2.imread`/`cv2.imwrite`**: eles resolvem o caminho pela locale ANSI e falham em
  **qualquer caminho com acento** (`images/peça.jpg`) — o read devolvendo `None`, o write
  devolvendo `False` **sem exceção**. Toda imagem entra e sai por `load_image`/`write_image`
  (detalhe em [docs/design.md](docs/design.md) §API — pipeline (I/O)); o `zoom.py` da skill tem
  o par local `imread_u`/`imwrite_u` pelo mesmo motivo.
- Limite físico que **nenhuma** base corrige **na foto**: a altura do objeto gera paralaxe (o topo
  flutua sobre o papel). Só se mitiga fotografando perto do nadir; o tool **mede e avisa** a
  inclinação. O `--traced` (v0.19/v0.22) contorna o problema não fotografando a borda: o scan do
  traço a caneta é ortográfico. **Escaneie a folha inteira** — sem os marcadores ArUco no scan não
  há homografia e a CLI sai com exit 3.
- **`--traced` é qualificador de `--in`, não uma segunda imagem** (v0.22): a CLI recebe **uma**
  imagem por execução nos dois modos. Foi isso que permitiu deletar o registro rígido inteiro
  (`fuse_masks`/`_register_masks`/`align_photo_to_trace`) junto com o `--in2` — se algum dia
  voltar a existir um par de imagens a casar, o problema do giro de 180° indecidível volta junto.
- **Calibrador `/ptoo`** (`.claude/skills/ptoo/`, `SKILL.md` + `memory.md` + `runs.tsv`):
  workflow iterativo que dirige a CLI rumo a um pocket justo, inspecionando o contorno com zoom;
  o campo `--describe "texto"` converte conhecimento do usuário em priors de geometria
  (SKILL.md §Análise da descrição) e `--traced` roda o laço sobre o scan do traço a caneta
  (SKILL.md §Modo traço). **Não altera a CLI** — o `--debug` só *propõe* mudanças
  (planos em `docs/melhorias/`). A
  memória (`memory.md`) e o log de treino (`runs.tsv`, 1 linha por passe;
  `.claude/skills/ptoo/scripts/derive_start.py` agrega por forma × tamanho) são compartilhados entre as integrações
  Claude (Skill tool), Gemini CLI (`.gemini/commands/ptoo.toml`) e Antigravity
  (`.agent/workflows/ptoo.md`) — os três são só adaptadores; o procedimento vive no `SKILL.md`.
  **[ANTIGRAVITY TRIGGER]** Se você (Antigravity) receber uma mensagem iniciando com `/ptoo`,
  você DEVE imediatamente ler e seguir o arquivo `.agent/workflows/ptoo.md` à risca.
