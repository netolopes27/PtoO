# Manual — como usar o PtoO v2

Referência de uso em português. O [README](../README.md) (em inglês) é o guia curto; a
arquitetura está em [design.md](design.md). Tudo o que o app e a CLI mostram está em inglês (é
a regra do projeto); aqui os nomes de botões e campos aparecem como na tela.

## Visão rápida

```
imprimir a base → apoiar a peça e fotografar (ou contornar a caneta e escanear)
  → abrir no app → ajustar parâmetros vendo o contorno → editar nós se precisar
  → Save SVG  (grava o SVG, a imagem de conferência e o projeto)
```

O resultado é o **pocket**: a cavidade que **contém** a peça, para um bin gridfinity. Não é o
contorno fiel da peça (isso é o modo *Faithful outline*, ver [Parâmetros](#parâmetros)).
Unidades sempre em mm.

## Instalação

Python ≥ 3.11 (testado em 3.14, Windows), com `numpy` e `opencv-python` num venv local. O app
usa só a biblioteca padrão além desses dois.

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt     # Linux/macOS: .venv/bin/python
```

Há também um `pyproject.toml` (`pip install .` instala o comando `ptoo`), mas o fluxo do projeto
é rodar de dentro do repositório com `.venv/Scripts/python -m ptoo`.

## 1. A base de calibração

```bash
.venv/Scripts/python -m ptoo target --out base.svg
```

Imprima o `base.svg` em A4 **a 100%** (sem "ajustar à página"). A moldura de marcadores ArUco dá
a escala e corrige a perspectiva; a peça vai no **miolo branco**. O arquivo é byte a byte o da
v1: bases já impressas continuam valendo. Se você imprimiu com outro dicionário ArUco, informe-o
em *ArUco dictionary* (`--dict` na CLI).

## 2. A foto (ou o scan)

- **De cima, o mais perpendicular possível.** Peça alta tem paralaxe: a base de calibração
  corrige a perspectiva só no plano do papel, e o que fica acima dele projeta **para fora** —
  mais no lado longe da câmera —, então o contorno sai **maior** e uma peça simétrica pode
  parecer torta. Com o celular a ~18 cm do papel, uma borda a 10 mm de altura já desloca
  ~2 mm. O app mede a inclinação e avisa (`photo_tilted`); para peça fabricada, ligue a
  simetria e confira com uma medida de paquímetro.
- **A folha inteira no quadro**, todos os marcadores visíveis, luz uniforme.
- **Peça no centro do miolo branco**, sem encostar na borda dele. Se encostar, o contorno é
  cortado ali e o app avisa (`outline_at_image_edge`, com o lado e o comprimento do contato).
- **Melhor precisão: o traço a caneta.** Contorne a peça a caneta sobre a base, tire a peça e
  escaneie a folha inteira. O scan não tem sombra nem paralaxe. No app escolha a predefinição
  *Pen trace* (ou *Image → Pen trace scan*); na CLI, `--method trace`.
- **Peça que a segmentação não pega** (creme ou metal claro sobre o papel branco, corpo cinza,
  só um pedaço da peça vira contorno): use a **IA** — ver [Segmentação por IA](#segmentação-por-ia).

## 3. O app

```bash
.venv/Scripts/python -m ptoo gui [foto.jpg | foto.ptoo.json]
```

Abre no navegador, só neste computador (`http://127.0.0.1:<porta>`). *Open image…* (ou arrastar
um arquivo para a área de desenho) abre uma foto, um scan ou um projeto.

- **Predefinições.** Uma foto nova começa em **AI · general**: a IA acha a peça inteira sem
  cliques (acertou as 9 peças de teste contra as medidas reais; ver
  [design.md §Predefinições](design.md#predefinições)). Sem o modelo — sem rede na primeira
  vez —, o app cai em **Photo · general** (a segmentação da foto, que segura as peças das
  fotos de exemplo com poucos nós) e avisa; escolha *AI · general* de novo quando o modelo
  puder ser baixado. As outras:
  *Photo · tight pocket* (peças arredondadas simples), *Photo · fine detail* (peças pequenas com
  detalhe fino; mais nós), *Photo · rounded rectangle* (caixas: informe o raio de canto medido),
  *Pen trace* (scan do traço) e *Plain defaults* (os defaults puros, iguais aos da CLI sem
  opções — costumam deixar o pocket menor que a peça). Campos alterados em relação à
  predefinição ficam marcados no painel.
- **Prévia ao vivo.** Cada mudança de parâmetro roda de novo só o que depende dele (o resto vem
  do cache) e redesenha o contorno (ciano) sobre a foto retificada. A linha tracejada magenta é
  a silhueta em que o pocket foi ajustado; *Mask overlay* mostra a segmentação crua.
- **Barra de métricas** (embaixo): nº de Béziers, tamanho da peça e do pocket, a **folga**
  (pocket − peça, em largura e altura), **Contains** — a fração da peça dentro do pocket; abaixo
  de **0,99** fica vermelho e há aviso — e **Max cut**: o quanto o pocket corta a peça, em mm,
  no ponto mais fundo, medido contra a peça como a foto a mostra (antes da simetria). Acima de
  **0,3 mm** fica vermelho e há aviso (`pocket_cuts_part`, com o lugar). O *Contains* é fração
  de área e quase não vê um corte raso e comprido: no thermpro, um degrau lateral comido em
  0,56 mm deu *Contains* 0,9999. *Firm edge* é a fração da borda com apoio visual.
- **Avisos** do último run ficam atrás do botão **⚠ N warnings** (ver [Avisos](#avisos)).
- **Vista:** roda do mouse = zoom; espaço + arrastar (ou botão do meio) = mover; duplo-clique
  num ponto vazio (ou *Fit*, ou `F`) = enquadrar.
- **Save SVG** (Ctrl+S) grava, ao lado da foto:
  - `<foto>.svg` — o pocket, exatamente a curva da tela;
  - `_overlay_<foto>.png` — a **imagem de conferência**: a curva salva (ciano) sobre a foto
    retificada, com a segmentação em vermelho fino e os trechos incertos em laranja. Olhe-a
    antes de confiar no SVG;
  - `<foto>.ptoo.json` — o **projeto** (ver [Projetos](#projetos)).

  Imagem enviada pelo navegador (sem caminho em disco) não tem projeto: o SVG é baixado.
  *Download SVG* baixa só o SVG.

### Segmentação por IA

*Image → Photo · AI (click the part)* (na CLI, `--method ai`). Um modelo (MobileSAM) decide
**qual** região da foto é a peça; a segmentação da foto só pode **crescer** a borda dele até
*Edge growth* (1,5 mm; nunca corta), porque o modelo trabalha em resolução menor e corta por
dentro de bordas arredondadas. Os campos *Shadow* e *Brightness threshold* continuam valendo
para essa parte.

- **Sem cliques**, a IA parte de uma caixa em volta da segmentação da foto e a refaz a partir da
  própria máscara até estabilizar — a trena, que a segmentação da foto nunca pegou, sai inteira.
  Quando a segmentação da foto pega só um pedaço e o modelo para dentro dele (peça clara no
  papel branco, peça com uma linha interna), a caixa cresce até a região que difere do papel na
  cor: o multímetro claro e o zoerax saem inteiros sem cliques. Uma saliência fina que o modelo
  deixa de fora (o gancho da trena) é perguntada a ele com um ponto só e entra quando ele a
  reconhece como um objeto pequeno, colado na peça.
- **Cliques:** ao escolher a IA, a ferramenta **AI clicks** (`A`) fica ativa na barra de
  edição. Clique em **vários pontos espalhados** da peça (verde) — um clique só no centro pode
  pegar só uma parte dela, como o visor. **Alt+clique** marca um ponto que **não** é peça
  (vermelho), por exemplo uma sombra ou um gancho que não deve entrar. Clicar num ponto o
  remove; *Clear clicks* volta à caixa automática. A barra de status mostra se a IA usou a
  caixa ou os cliques e a confiança do modelo.
- Os cliques ficam no projeto (`ai_points`) e acompanham o giro (*Rotate*) e o nível.
- **O modelo** (~45 MB, dois arquivos `.onnx`) é baixado na primeira vez que a IA é usada,
  conferido pelo SHA-256, para a pasta de cache do usuário (`%LOCALAPPDATA%\ptoo\models` no
  Windows, `~/.cache/ptoo/models` nos outros). `PTOO_MODEL_DIR` muda a pasta (por exemplo, para
  usar arquivos já baixados, sem internet). Sem internet e sem o modelo, o run dá o erro
  `ai_model_unavailable` (exit 2 na CLI). A primeira foto leva ~1–2 s a mais (carregar o modelo e codificar a
  foto); depois, mudar parâmetros não roda o modelo de novo.

### Editar o contorno

Os nós aparecem sobre o contorno; o que se vê é o que o Save grava.

| Ferramenta / tecla | O que faz |
|---|---|
| **Select** (V) | Clique num nó; Shift+clique soma; arrastar no vazio seleciona por retângulo. Arraste nós para movê-los; arraste as alças redondas de um nó selecionado para curvar. Setas: 0,1 mm (Shift: 1 mm). Ctrl+A seleciona tudo. |
| **Insert** (P) | Clique no contorno para inserir um nó. |
| **Measure** (M) | Arraste entre dois pontos; gruda nos nós (Ctrl = ponto livre). |
| **Pin** (K, ou duplo-clique no nó) | Fixa/solta os nós selecionados. |
| **Line** (L) | Reta entre os dois nós selecionados. |
| **Align \|** / **Align —** | Põe os nós selecionados numa vertical / horizontal. |
| **Mirror** | Com eixo de simetria definido, refaz um lado como espelho do outro; enquanto o contorno é simétrico, as edições valem para os dois lados. O eixo gira com a peça em *Rotate*: com 90° troca de vertical para horizontal; fora dos múltiplos de 90° o *Mirror* some (o eixo fica oblíquo), mas o pocket continua simétrico. |
| **Rotate** | Giro fino da foto junto com a peça, em graus. |
| Del, Ctrl+Z, Ctrl+Shift+Z (Ctrl+Y), Esc | Excluir, desfazer, refazer, cancelar / limpar a seleção. |

Uma edição muda só a curva perto dela; o resto continua como foi detectado. Nó movido, reta e
alça mexida viram **restrições** (pins, em laranja; segmentos fixos): ao mudar um parâmetro, a
detecção roda de novo e as **mantém**. O que não é restrição (nó só inserido ou excluído,
espelhamento) é recalculado — o app pergunta antes de perder essas edições. *Release pins* solta
todos os pins; *Reset edits* volta ao último run. Um pin que não cai num nó do contorno
recalculado aparece como losango laranja: ele continua puxando a silhueta.

## 4. A linha de comando

```bash
.venv/Scripts/python -m ptoo run foto.jpg --preset photo_detailed
.venv/Scripts/python -m ptoo run foto.jpg --shadow remove --min-dist 4 --symmetry vertical
.venv/Scripts/python -m ptoo run foto.ptoo.json
```

Grava `foto.svg`, `_overlay_foto.png` (a mesma imagem de conferência do app) e o projeto
`foto.ptoo.json`, e imprime uma linha de métricas:

```
POCKET 24 beziers | obj 67.62x70.88 | pocket 67.68x70.95 (clearance +0.05/+0.07) | contains 0.9999 | firm 95%
```

- **Sem opções**, `run` usa os defaults puros dos parâmetros (iguais aos da v1, para paridade).
  `--preset NOME` parte de uma predefinição do app (`photo_detailed` = *Photo · general*);
  as outras opções valem por cima dela.
- `--out`, `--name` (nome gravado no SVG), `--no-overlay`, `--no-project`, `--json` (o
  resultado completo em JSON). `run --help` lista todos os parâmetros e predefinições.
- **Avisos** saem no stderr como `WARNING: …`.
- **Códigos de saída:** `0` ok · `2` entrada ou parâmetro inválido · `3` base de calibração não
  encontrada na imagem · `4` nenhum contorno detectado (o overlay é gravado mesmo assim).

## 5. Agentes de IA (MCP)

```bash
.venv/Scripts/python -m ptoo mcp
```

Serve o PtoO a um agente de IA (Claude Code, Gemini CLI, …) como ferramentas MCP, em stdio: o
agente abre a foto, lê as métricas, **olha** o contorno sobre a foto, ajusta parâmetros, edita
nós e salva — o mesmo laço do app. Registre-o no agente como servidor stdio, com caminhos
absolutos (o `PYTHONPATH` aponta para a pasta do PtoO, que não é instalado no venv).

**No Claude Code (app desktop ou CLI):** crie um `.mcp.json` na raiz do PtoO. Ele vale só para
este projeto:

```json
{
  "mcpServers": {
    "ptoo": {
      "type": "stdio",
      "command": "C:/caminho/PtoO/.venv/Scripts/python.exe",
      "args": ["-m", "ptoo", "mcp"],
      "env": { "PYTHONPATH": "C:/caminho/PtoO" }
    }
  }
}
```

- O servidor aparece na **próxima sessão** aberta no projeto; ao iniciar, o Claude Code pede
  que você aprove os servidores do `.mcp.json`.
- O arquivo tem caminhos desta máquina: deixe-o fora do git sem mudar o repositório,
  acrescentando a linha `.mcp.json` em `.git/info/exclude`.
- Com a CLI `claude` instalada, o mesmo registro (sem arquivo no projeto) é:

```bash
claude mcp add --transport stdio --env PYTHONPATH=C:/caminho/PtoO ptoo -- C:/caminho/PtoO/.venv/Scripts/python.exe -m ptoo mcp
```

**Outros agentes:** o mesmo comando, argumentos e `PYTHONPATH` na configuração de servidores
MCP de cada um.

O servidor roda o código que carregou ao subir. Se o código do PtoO mudar depois disso, toda
resposta traz um aviso `stale_code`: reconecte o servidor (no Claude Code, `/mcp` →
*Reconnect*) antes de confiar no resultado.

| Ferramenta | O que faz |
|---|---|
| `ptoo_open` | abre uma imagem ou um projeto e roda (imagem nova: predefinição inicial, a IA; sem o modelo, a foto com o aviso `ai_fallback`) |
| `ptoo_describe_params` | os parâmetros e as predefinições, como no painel |
| `ptoo_status` | o resumo; `nodes=true` lista os nós (índice, posição, pin, reta) |
| `ptoo_run` | roda de novo com parâmetros parciais ou outra predefinição |
| `ptoo_view` | a imagem: a peça enquadrada com grade em mm e nós numerados; zoom por região em mm; a segmentação crua ou a foto |
| `ptoo_edit` | as operações do editor (mover, inserir, excluir, endireitar, pin, alça, alinhar, espelhar, desfazer) |
| `ptoo_rotate` / `ptoo_clear_constraints` | giro manual / soltar pins e segmentos fixos |
| `ptoo_ai_points` | método IA guiado por pontos (1 = peça, 0 = não é peça) |
| `ptoo_save` | grava SVG, imagem de conferência e projeto (nada é gravado antes) |
| `ptoo_batch` | roda uma pasta, sem mexer na sessão aberta: uma linha por imagem e as que pedem atenção; `save=true` grava |

Cada resposta traz um resumo curto: tamanho da peça e do pocket, folga, *Contains*, corte
máximo (`max_cut_mm`, com `cut_ok`), nº de Béziers, pins e retas, e os avisos com o código e o que fazer. Coordenadas em mm com Y para
cima, como no SVG. Depois de inserir, excluir ou endireitar, a resposta avisa que os números
dos nós mudaram: olhe de novo antes da próxima edição por número.

*Contains* é medido contra a peça **segmentada**: se a segmentação perdeu um pedaço (conector
brilhante, lado claro, gancho fino), ele continua bom. Na sessão de teste com um agente real
(F7.3), a clássica perdeu o HDMI do Raspberry Pi e o corpo da trena sem nenhum aviso — o
agente só achou olhando, e a IA (`ptoo_ai_points`, primeiro `[]`, depois cliques espalhados)
resolveu as quatro peças. Na vista, os cliques aparecem como + verde (peça) e × magenta (não
é peça).

As instruções do servidor mandam o agente **perguntar antes do trabalho pesado** numa peça
nova: se é fabricada e simétrica (em que eixo), com raios iguais, e pedir medidas de
paquímetro (largura, comprimento, altura e a altura da parte mais larga). Com simetria
ligada, o agente confere os dois lados na foto crua: o contorno espelhado pode cortar um lado
da foto, e esse corte só fica se uma medida concordar.

## Projetos

O projeto `<foto>.ptoo.json` (ao lado da foto) guarda tudo para chegar ao mesmo contorno de
novo: a imagem (caminho **relativo** — a pasta pode mudar de lugar inteira), todos os
parâmetros, as restrições (giro, pins, segmentos fixos), a curva editada quando houver, e o
SVG/métricas da última gravação.

- `ptoo gui foto.ptoo.json` — ou só `gui foto.jpg`, se o projeto existe — reabre o app
  exatamente onde parou (a curva bit a bit).
- `ptoo run foto.ptoo.json` regrava o SVG da curva salva. Opções de parâmetro (ou `--preset`)
  mudam só aqueles parâmetros e rodam a detecção de novo **mantendo** as restrições. O projeto
  em si **não** muda (avisa); `--save-project` grava nele os parâmetros novos.
- `ptoo run foto.jpg` grava o projeto, mas **nunca** sobrescreve um existente (avisa:
  rode o projeto para usá-lo); `--no-project` não grava.
- Projeto de versão mais nova que o programa é recusado com mensagem clara.

**Vindo da v1:** uma foto com o sidecar `<foto>.adjust.json` da v1 e sem projeto abre com o
ajuste dele aplicado (giro, pins, segmentos fixos), com aviso `v1_adjust_imported`. O `pan_mm`
da v1 é descartado (`v1_pan_ignored`): ele nunca mudava o SVG da v1. Salve para gravar o projeto.

## Parâmetros

Os mesmos no painel do app e na CLI. Default = o valor dos defaults puros.

| App | CLI | Default | Efeito / quando mexer |
|---|---|---|---|
| Image | `--method photo\|trace\|ai` | photo | foto (segmentação), scan do traço a caneta ou foto com IA |
| Edge growth | `--ai-band MM` | 1,5 | IA: até onde a segmentação da foto cresce a borda do modelo (0 = só o modelo) |
| Shadow | `--shadow off\|remove\|texture` | off | `remove`: peça colorida, recupera a borda arredondada e para na sombra cinza de contato. `texture`: corpo cinza sem cor com sombra projetada (recorta a sombra lisa). |
| Brightness threshold | `--val-frac F` | 0,30 | pixel é peça se o brilho ≤ F × papel. **Suba** (~0,68–0,8) para corpo cinza de pouco contraste que sai pequeno; cuidado com a sombra vazando. |
| Unsupported edges | `--humble auto\|on\|off` | auto | troca trechos de borda sem apoio visual por cordas e os marca em laranja. `auto` só liga com menos de 50% da borda firme; na IA, `auto` = desligado (só `on` liga). Ignorado no modo fiel e no traço. |
| Pen line cleanup | `--trace-smooth-mm MM` | 0,5 | traço: limpa hachura e tremido da linha de caneta |
| Auto-level | `--level auto\|off` | auto no traço, off na foto | endireita peça apoiada levemente torta (0,5–5°) |
| Symmetry | `--symmetry none\|vertical\|horizontal\|both` | none | espelha a silhueta no eixo pelo centro (peça simétrica com borda ruidosa) |
| Silhouette smoothing | `--mask-smooth-mm MM` | 0 | suaviza a silhueta antes do ajuste (~2 limpa borda preta ondulada) |
| Keep convex bumps | `--mask-smooth-keep-bumps` | não | a suavização só tira reentrâncias; preserva abas e botões. Use quando aparecer `mask_smooth_removed_bump`. |
| Declared shape | `--shape off\|rect` | off | `rect`: pocket construído como retângulo arredondado exato |
| Corner radius | `--corner-radius MM` | 0 | raio medido dos cantos (0 = detectar) |
| Anchor spacing | `--min-dist MM` | 10 | **alavanca principal**: menor = mais âncoras = pocket mais justo e que contém mais (Béziers longas arqueiam para dentro e cortam a peça) |
| Outline smoothing | `--smooth-mm MM` | 8 | low-pass do contorno; baixar (~2–2,5) sobe o *Contains*, subir tira serrilhado |
| Allowed penetration | `--pocket-eps MM` | 0,5 | quanto o pocket pode cortar a peça; 0 = nunca |
| Straight-run tolerance | `--line-tol MM` | 0,3 | detecção de retas (0 = desliga) |
| Arc tolerance | `--arc-tol MM` | 0,3 | detecção de arcos (0 = desliga) |
| Faithful outline | `--faithful` | não | contorno fiel (bbox = peça) em vez de pocket |
| Hull simplification | `--simplify MM` | 2 | só no modo fiel: densidade das âncoras do fecho convexo |
| ArUco dictionary | `--dict NOME` | DICT_4X4_50 | tem de casar com o da base impressa |

### Sintoma → o que fazer

| Sintoma | Ação |
|---|---|
| *Contains* abaixo de 0,99 | baixe *Anchor spacing*; depois *Outline smoothing*; depois *Allowed penetration* |
| *Max cut* acima de 0,3 mm | olhe o lugar do aviso: se a peça está lá, *Keep convex bumps*, *Anchor spacing* menor ou mova o nó para fora; com simetria, a foto pode enganar (perspectiva): confira com o paquímetro |
| pocket folgado demais | baixe *Anchor spacing* (contraintuitivo, mas é o espaçamento grande que arqueia) |
| contorno serrilhado | suba *Outline smoothing* (+1..2) ou use *Silhouette smoothing* ~2 |
| a segmentação "come" a borda arredondada de peça colorida | *Shadow → Remove* |
| corpo cinza com sombra projetada inflando um lado | *Shadow → Remove (texture)* |
| corpo cinza sem sombra sai pequeno (só um pedaço) | suba *Brightness threshold* |
| a suavização arredondou uma aba real | *Keep convex bumps* |
| peça apoiada levemente torta | *Auto-level → On*; ajuste fino em *Rotate* |
| erro localizado que volta a cada ajuste | mova o nó até a borda certa (vira pin) |
| trecho complexo que o ajuste nunca acerta | edite os nós e fixe as pontas com *Line*/pins: o trecho fica literal |
| a peça é um retângulo arredondado | *Photo · rounded rectangle* + raio medido |
| peça clara/cinza/metálica que a segmentação não pega inteira | *Photo · AI* (e cliques na peça) |
| a IA pegou só uma parte da peça | mais cliques espalhados na peça |
| a IA incluiu algo que não é peça (sombra, gancho, cabo) | Alt+clique nele |
| sombra dura, peça alta | o traço a caneta (*Pen trace*) |
| "calibration base not found" (exit 3) | base impressa a 100%, todos os marcadores na foto, dicionário certo |

## Avisos

Cada aviso tem um **código** estável (aparece ao lado da mensagem no app e no JSON da CLI).

| Código | Significado | O que fazer |
|---|---|---|
| `pocket_undercontained` | *Contains* < 0,99 | ver a tabela de sintomas |
| `pocket_cuts_part` | o pocket corta a peça mais de 0,3 mm (profundidade e lugar na mensagem; com simetria, contra a foto antes do espelhamento) | ver a tabela de sintomas |
| `outline_at_image_edge` | a peça encosta na borda do miolo branco; o contorno é cortado ali | centralize a peça e fotografe de novo |
| `photo_tilted` | a foto foi tirada inclinada (paralaxe) | fotografe mais de cima, ou use o traço |
| `humble_active` / `humble_flag` | pouca borda com apoio visual, cordas aplicadas / um trecho incerto (laranja, com posição e comprimento) | confira os trechos laranja; edite se precisar |
| `humble_note` | o contorno humilde não se aplicou (o motivo vem na mensagem) | — |
| `humble_ignored` | *Always chord* pedido no modo fiel ou no traço | — |
| `mask_smooth_removed_bump` | a suavização tirou uma saliência real | *Keep convex bumps* ou menos suavização |
| `level_applied` / `level_skipped` / `level_out_of_range` | auto-nível aplicado / não aplicável / ângulo fora da faixa | ajuste fino em *Rotate* |
| `shape_fallback` | a silhueta não bate com o retângulo declarado; foi usado o caminho genérico | confira a segmentação e o raio |
| `trace_ambiguous` | o traço fecha uma segunda região além da maior (que foi usada) | confira o scan: traço fechado, sem rabiscos fechados |
| `bezier_symmetry_skipped` | o contorno cruza o eixo mais de duas vezes: a curva não foi espelhada (a simetria da silhueta vale) | confira o eixo |
| `fixed_segment_ignored` / `_not_spliced` / `_not_emitted` | um segmento fixo não pôde ser aplicado (pontas no mesmo vértice, ou o contorno novo se afastou demais dele) | refaça o trecho no editor |
| `ai_low_confidence` | o modelo não tem certeza da peça (confiança < 0,85) | confira o contorno; clique em vários pontos da peça |
| `ai_model_downloaded` | o modelo da IA foi baixado agora (arquivo e pasta na mensagem) | — |
| `ai_fallback` | (MCP; no app, uma nota) o modelo não pôde ser carregado ao abrir uma imagem nova, então rodou a foto | confira se faltou pedaço; com o modelo de volta, rode a IA |
| `v1_adjust_imported` / `v1_pan_ignored` / `v1_adjust_unreadable` | sidecar da v1 aplicado / pan descartado / sidecar ilegível | salve para gravar o projeto |
