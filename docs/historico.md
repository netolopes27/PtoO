# Histórico — da v1 à v2

**Arquivo.** Como a v2 chegou ao estado atual, fase a fase, com as medições que decidiram cada
passo. Não precisa ser lido para trabalhar: a arquitetura vigente está em [design.md](design.md)
e o que falta em [plano-v2.md](plano-v2.md). Os caminhos citados abaixo (`v1/`, `presets.py`,
`docs/manual.md`, os goldens de paridade) saíram na simplificação de 2026-12-15 (fim do
arquivo); a v1 inteira segue na tag `v1-final`.

## Por que uma v2

A v1 (congelada em `v1/`, tag `v1-final`, 302 testes verdes) tinha um núcleo de visão sólido e
medido, mas a **experiência de uso** era o gargalo:

- **CLI-first:** ~25 flags interdependentes, e a única forma de ver o efeito de uma delas era
  rodar de novo e abrir o overlay. A skill `/ptoo` existia para automatizar esse vaivém — sinal
  de que ele deveria ser a própria interface.
- **Editor de nós** (tkinter, `--edit`) no fim do pipeline, sem acesso aos parâmetros, com gestos
  escondidos, sem atalhos (nem Ctrl+Z), sem confirmação ao fechar, sem métricas ao vivo e com
  redesenho total a cada movimento do mouse.
- **Estrutura** crescida por acréscimo: `photo_to_outline.py` com 3.552 linhas, o
  `generate_outline` com ~30 kwargs e 4 flags `return_*` que mudavam o formato da tupla, cache
  global, help da CLI citando flags removidas.

O objetivo da v2: um **app local** em que se abre a foto e se sai com o SVG vendo tudo ao vivo,
sobre um motor que também serve a CLI de lote e, no futuro, agentes via MCP.

## Como a reescrita foi feita

- `v1/` congelada e **nunca** importada; o que a v2 precisou foi copiado ("copiar, depois
  mudar"), com a checagem automática "a v2 roda sem `v1/`" no fim de cada fase.
- Antes de mexer no pipeline, a v1 foi rodada nas amostras e as métricas gravadas como dados
  (golden). A v2 foi testada contra elas.
- Branch `v2`; `master` avançado por fast-forward ao fim das fases, só localmente.

### O que veio da v1 e o que ficou

| Da v1 | Na v2 |
|---|---|
| `base.svg`, `calibration_target.py`, `make_calibration_target.py` | `base.svg` (byte a byte), `ptoo/target.py`, `ptoo/target_svg.py` |
| `geom.py` | `ptoo/geom.py` (cópia fiel) |
| `photo_to_outline.py` | dividido em `imageio`, `rectify`, `segment_*`, `maskops`, `contour`, `constraints`, `fit/`, `svg`, `pipeline`, `project` |
| núcleo puro do `outline_editor.py` | `ptoo/editcore.py` (+ `editcurve.py` e a cópia em `web/curve.js`) |
| testes | portados por módulo |
| `thermpro.jpg`, `thermpro_traced.jpg`, `images/*.jpg` (+ `.adjust.json`) | `tests/fixtures/`, `samples/` |
| receitas vencedoras do `runs.tsv` da skill | parâmetros do golden e predefinições do app |

Não vieram: a view tkinter; `--edit` (o app é o editor), `--inkscape`, `--polyline`; o
`pan_mm`; `--clearance` e `--min-radius` (inertes no SVG ancorado); a skill `/ptoo` (D5).

## F0 — Fundação

- Esqueleto do pacote `ptoo/`, `python -m ptoo` com subcomandos, runner de testes.
- Fixtures e as 8 fotos de amostra copiadas; os `.adjust.json` da v1 vieram como dados (para a
  F4 não depender de `v1/`).
- **Golden** (`tests/golden/v1_metrics.json`): a v1 rodada de dentro de `v1/`, **sem** sidecar,
  com a receita vencedora do `runs.tsv` de cada amostra (adaptada onde usava o `--in2`, removido
  na própria v1). 11 casos; a v1 é determinística (duas rodadas idênticas).
- `geom.py` e a base de calibração portados; `base.svg` byte-idêntico (SHA-256 em teste).
- `tests/test_no_v1.py`: falha se o código ou os dados da v2 citarem `v1/` e roda a suíte numa
  cópia da árvore sem `v1/`.

## F1 — Pipeline e sessão

- Os estágios copiados da v1 em módulos próprios; `diag.py` com avisos estruturados no lugar
  dos `print` no stderr; mensagens em inglês.
- `pipeline.py`: `Params`/`Edits`/`Result` e cache por estágio, sem estado global.
- `editcore.py` (núcleo puro do editor), `session.py` (API única em JSON) e `ptoo run`.
- **Paridade exata** nos 11 casos do golden: métricas iguais às impressas pela v1 e o `d` do SVG
  byte a byte (SHA-256 gravado no golden).

## F2 — App: visualizar e calibrar

- `server.py` (127.0.0.1, porta livre) e o front sem build: abrir imagem, foto retificada,
  zoom/pan por CSS, painel de parâmetros montado de `presets.py`, prévia ao vivo, métricas,
  salvar SVG (imagem enviada pelo navegador: o SVG é baixado).
- Conferido no navegador com a receita do golden no thermpro: a mesma linha da v1 (24 Béziers,
  pocket 67,68 × 70,95, contém 0,9999, firme 95%).
- README da v2 e primeiro avanço do `master` (D2).

## F3 — App: editor

- `editor.js`: seleção (clique e retângulo), mover, inserir, excluir, alças de Bézier,
  desfazer/refazer, atalhos, aviso de alterações não salvas, medir, simetria, retas, giro fino,
  fixar nós.
- **Restrições no reajuste:** `run` sem `edits` reaplica giro + pins + segmentos fixos; nó movido
  vira pin, endireitar fixa as pontas, mexer numa alça fixa o nó e os vizinhos; o resto conta em
  `free_edits`.
- **Re-traçado local** (`editcurve.py`): fora dos vizinhos da edição a curva continua bit a bit a
  ajustada — na v1 a curva toda virava Catmull-Rom ao abrir o editor. Numa curva Catmull-Rom o
  resultado é idêntico ao da v1 (teste).
- Vetores compartilhados Python/JS (11 casos) e `node --test`.
- Conferido no navegador (thermpro): mover, alça, desfazer/refazer, inserir, excluir, medir,
  reajuste mantendo pins, giro de ±1,5° (pins girados com erro 7e-15), simetria e reta em par.

## F4 — Projeto e persistência

- **`.ptoo.json`**: imagem relativa, `Params` completos, restrições, curva editada, SVG e
  métricas; versão mais nova recusada; gravação atômica; reabrir devolve a curva bit a bit. No
  app, Save grava SVG + projeto e abrir uma imagem com projeto abre o projeto; na CLI,
  `run x.ptoo.json` e `run foto.jpg` (que nunca sobrescreve um projeto).
- **Importador do `.adjust.json` da v1** e um segundo golden, `v1_sidecar_metrics.json` (a v1
  rodada com o sidecar ao lado da foto). Paridade **exata** em one_blade, pi_up e zoerax pelo
  `Pipeline`, pela sessão e pela CLI. O `pan_mm` é descartado com aviso.
- **Bug da F3 achado pela paridade:** depois de um reajuste com pins, a sessão re-traçava os
  trechos marcados como retas, trocando as cúbicas literais do ajuste — o SVG da sessão divergia
  do da v1 em pi_up e zoerax. Correção: a curva de um run não é re-traçada (pins e retas só são
  marcados) e, sem edição, as restrições reaplicadas são as do run. Pins fora de nó viraram
  `extra_pins`.
- **Amostras migradas (D6):** 8 fotos → 8 projetos com a receita do golden; os 3 `.adjust.json`
  viraram as restrições dos projetos e saíram de `samples/` (o conteúdo está no golden com
  sidecar).
- **Imagem de conferência:** o overlay da v1 mostrava só a máscara; o da v2 mostra a curva
  gravada sobre a foto, e o Save do app passa a gravá-lo. Conferido: projeto da zoerax reaberto
  com giro −1,9° e 18 pins; Save de uma cópia editada do thermpro e `ptoo run` do projeto
  regravando o SVG idêntico.

## F5 — Acabamento

- **`pyproject.toml`.** O `requirements.txt` pedia `opencv-python>=5.0`, mas o venv em que a
  suíte passa tem a 4.13.0.92 — as faixas viraram `>=4.13,<6`. Python ≥ 3.11 (piso do numpy
  2.5); só 3.14 testado.
- **Roadmap herdado da v1 reavaliado.** Feito o aviso de peça encostando na borda do miolo
  branco: medido nas 8 amostras e nos 2 fixtures, só a zoerax encosta (~21 mm na borda de baixo;
  as outras têm folga mínima de 19,9 mm). Peça clara/metálica no papel branco ficou com a F6;
  variantes da segmentação do traço esperam mais scans.
- **Predefinições revisadas com o uso real.** As 5 predefinições de foto rodaram nas 8 amostras
  (com limiar, eixo e raio de cada peça). Os defaults puros, onde o app começava, deixavam o
  pocket menor que a peça em 5 das 8 (até −1,08 mm na trena, que não tinha receita vencedora na
  v1). `photo_detailed` segurou todas (contém ≥ 0,998, folga ≥ −0,26 mm) com poucos nós e virou
  a predefinição inicial do app; no thermpro a folga foi de −0,22/+0,18 para 0/+0,03 mm. A CLI
  sem opções ficou nos defaults (paridade) e ganhou `--preset`.
- **Docs:** README revisto; `design.md`, `manual.md` e este histórico escritos; o plano ficou só
  com o que falta.

## F6.1 — Prova de viabilidade da IA e OpenCV 5.1 (D7)

- **Os modelos:** EfficientSAM-Ti e MobileSAM, só `.onnx` (fora do git). O OpenCV 4.13 não
  carrega nenhum; o 5.1 carrega os dois com o resultado do `onnxruntime` 1.32. No thermpro a
  máscara do modelo (~0,23 mm/px) não ganha da clássica (borda média a 1,06–1,14 mm do traço,
  contra 0,77 mm) — o refino clássico da borda continua necessário. 1 clique no centro pega só o
  visor; 5 cliques espalhados ou uma caixa pegam a peça inteira.
- **A diferença do OpenCV 5.1, investigada passo a passo:** decodificação, cinza e cantos ArUco
  idênticos; homografia ~4e-7 diferente (4e-6 mm no canvas). O que muda é o `warpPerspective`
  (±1 nível de cinza em 3% dos valores da foto retificada; o 5.1 é o mais preciso) e, nos
  projetos com giro, o `warpAffine` (±1–2 níveis e poucos pixels de borda na máscara). O ajuste
  é sensível a isso: até 7 Béziers a menos (pi_up 91 → 84), contém ±0,0005, folga ±0,07 mm,
  sem tendência.
- **Subida para o 5.1:** a paridade com a v1 continua exata emulando os dois warps do 4.x
  (`tests/v1_warps.py`); o golden da v2 guarda a saída real no 5.1. A predefinição inicial
  continua a `photo_detailed` (pior contém 0,9991; pior folga −0,327 mm no multímetro, a mesma
  da receita vencedora da v1 no 5.1); o limite do teste passou de −0,30 para −0,35 mm. Números
  no 4.13, para referência: contém ≥ 0,9983, folga ≥ −0,26 mm.

## F6.3 — Segmentação por IA no app

- **Modelo:** MobileSAM no `cv2.dnn` (D7), baixado na 1ª vez, conferido pelo SHA-256. O
  codificador (~0,5 s) roda 1× por foto (estágio `embed` em cache); cada clique custa só o
  decodificador (~0,05 s).
- **A borda, medida no thermpro contra o scan do traço** (viés = deslocamento médio da borda;
  dispersão = desvio-padrão da distância, a fidelidade da forma; o traço fica ~1 mm por lado
  para fora da peça):

  | Máscara | Tamanho (mm) | Viés | Dispersão |
  |---|---|---|---|
  | clássica (`shadow remove`) | 68,12 × 71,25 | −0,91 | 0,38 |
  | modelo, caixa automática | 67,50 × 70,12 | −1,40 | 0,40 |
  | modelo, 6 cliques | 67,62 × 70,38 | −1,26 | 0,34 |
  | modelo + watershed numa faixa de 1–3 mm | 67,6 × 69,75–70,5 | −1,19…−1,27 | 0,33–0,48 |
  | modelo + clássica (faixa ≥ 1 mm) | 68,12 × 71,25 | −0,91 | 0,38 |

  O modelo corta por dentro da borda arredondada; o refino por gradiente, que o plano previa,
  não ajudou. Ficou: o modelo decide a peça e a clássica só pode crescer a borda até 1,5 mm.
- **Nas 8 amostras** (predefinição inicial), a IA muda o resultado onde a clássica falha:
  - **Trena:** a clássica pega só o clipe (golden da v1: 25 × 35 mm); a IA pega a peça inteira,
    60 × 59 mm (*Contains* 1,0, 32 Béziers).
  - **Multímetro:** a clássica serrilha por dentro do corpo creme e perde a alavanca azul; a IA
    segue a borda externa e inclui a alavanca (72,6 mm de largura contra 69,4).
  - **Raspberry Pi e zoerax:** 90,25 e 139,75 mm, perto das correções feitas à mão na v1
    (90,53 e 140,06) e longe da clássica (88,25 e 142,38).
- **Caixa automática iterativa:** caixa fixa não serve para todas (com folga de 10–20 mm a trena
  sai inteira, mas o multímetro engorda de 39 para 57 mm). Refazer a caixa da própria máscara
  até estabilizar resolve as duas (trena em 3 passos, as outras no 1º).
- **No app:** método *Photo · AI*, ferramenta **AI clicks** (clique = peça, Alt+clique = não é
  peça, clique num ponto o remove, *Clear clicks*). Os cliques ficam no projeto em
  coordenadas da segmentação e acompanham giro e nível. Conferido no app com a trena: cliques,
  Alt+clique no gancho da fita e giro de 5° com os pontos acompanhando a foto.

## F7.1–F7.2 — Servidor MCP

- **D8:** à mão sobre a stdlib. O SDK oficial `mcp` 2.3 traria ~15 dependências diretas para
  transportes HTTP e autenticação que o stdio local não usa.
- **Desenho pelo uso:** quem usa é um agente com contexto caro. Rodar e editar devolvem um
  resumo curto (métricas, `bbox_mm`, avisos com o que fazer); a imagem só vem em `ptoo_view`.
- **A vista, ajustada olhando o que o agente recebe** (Raspberry Pi):
  - a 1ª versão mostrava a foto inteira (a peça ocupava ~⅓) e um zoom pedido às cegas caiu no
    papel vazio — o resumo passou a dar o `bbox_mm` e a vista enquadra a peça, com grade em mm;
  - rótulos de nós encavalados nos cantos — passaram a procurar lugar livre;
  - no zoom, o traço de 2 px da foto virava uma faixa grossa que escondia a borda — curva,
    segmentação e trechos laranja agora são desenhados depois do zoom, com traço fino, na
    convenção de centro de pixel do `cv2.resize` (sem ela, 3,5 px de erro no zoom de 8×).
- **Testes:** `test_mcp` (27): protocolo, cada ferramenta na cena sintética, o mapeamento
  px ↔ mm contra o desenho e `python -m ptoo mcp` num subprocesso com uma amostra real.

## F7.3 — O servidor MCP usado por um agente real

Claude Code com o `.mcp.json` local fez o laço inteiro (abrir → resumo → ver → `ptoo_run` →
`ptoo_edit` com os números da vista → `ptoo_rotate` → `ptoo_ai_points` → salvar → lote) em
quatro cópias das amostras: Raspberry Pi, multímetro, trena e caixa USB.

- **O que a sessão real mostrou sobre as peças:**
  - **Raspberry Pi:** a clássica deixa o HDMI e o micro-USB (metal brilhante) fora do pocket com
    *Contains* 0,9991 — o número é medido contra a peça **segmentada**. Seis cliques da IA
    resolvem (90,4 × 59,3 mm, 46 Béziers).
  - **Multímetro:** a clássica (e o projeto de `samples/`) fica com 69 mm de largura, contra
    72,3 mm da peça; o único sinal era o `humble_active`. A IA com 8 cliques acerta.
  - **Trena:** a clássica pega só o miolo da fita **sem aviso nenhum** (`firm_edge` 0,87). A
    caixa automática da IA pega o corpo, mas deixa fora o gancho da fita; um clique nele resolve.
  - **Caixa USB:** o preset `photo_rect` cai no `shape_fallback` (a lateral iluminada some); a
    caixa automática da IA dá o retângulo exato (122,75 × 77,62 mm, 8 Béziers).
- **Crash nativo da IA:** o 2º `ptoo_ai_points` (8 cliques depois de 5) derrubou o servidor
  ("Connection closed"). No OpenCV 5.1 a mesma `Net` do decodificador morre (0xC0000409, sem
  exceção) quando o nº de pontos cresce de < 8 para ≥ 8 entre duas chamadas; o app também
  cairia no 7º clique. Agora há uma `Net` por nº de pontos (lida sob demanda, ~0,16 s; ficam as
  4 últimas) — os escores saem idênticos aos de uma `Net` nova.
- **O que atrapalhou o agente, e mudou no servidor:**
  - o pin de um `move` só aparecia no resumo depois de um re-run; retas e `can_redo` não
    apareciam — o resumo conta agora os pins e as retas da curva corrente e diz `can_redo`;
  - os cliques da IA vinham duas vezes (em `params`, sem o giro e ainda presentes depois de
    voltar ao método foto) — ficam só no bloco `ai`, no referencial da tela, e a vista os
    desenha (+ verde = peça, × magenta = não é peça);
  - `insert`, `delete` e `straighten` renumeram os nós sem avisar — a resposta traz
    `note` (e `new_node` no `insert`);
  - `region_mm` da vista vinha como `[x0, y_topo, x1, y_base]`, ao contrário do `bbox_mm` e da
    própria entrada — agora `[x0, y0, x1, y1]` com y0 < y1;
  - o `shape` do resumo saía sem arredondar (`infl` 4,55e-06);
  - o lote repetia a pasta em cada linha, com `/` e `\` misturados, e o bloco `saved` inteiro —
    com `folder`, a pasta vai uma vez e a linha leva o nome; `saved` é o caminho do SVG
    (resposta de 4 linhas: ~2,2 → ~1,1 mil caracteres);
  - a dica do `humble_active` e as instruções do servidor passaram a dizer que *Contains* é
    medido contra a peça segmentada e a apontar a IA quando falta um pedaço.
- **Pins soltos se perdiam no re-run** (achado aqui, corrigido no pipeline):
  - o ajuste não conhece pins: `apply_pins` só faz a silhueta passar pelo pin, e a suavização
    e o pocket por cima levam a curva para longe. Só a ponta de um segmento fixo voltava a ser
    nó exato (pela costura) — e todos os pins das amostras eram pontas de segmento, por isso a
    F4.2 concluiu que pin fora de nó "não acontece". Um `move` isolado é um pin solto;
  - medido com nós puxados 0,5 / 1 / 3 mm para fora em 7 pontos do thermpro, do Pi e da zoerax
    e um re-run: **0 de 63** pins num nó; curva a 0,07–0,33 mm do pin em média e até 1,0–1,3
    mm no pior caso (a correção sumia inteira; na zoerax, 0,5 mm para fora virou 0,5 para
    dentro);
  - `constraints.emit_lone_pins`, depois da costura: o nó da curva a ≤ 0,5 mm vai até o pin;
    mais longe, a cúbica é cortada no ponto mais próximo e o nó novo vai ao pin. Resultado:
    curva a 0,000 mm, todo pin num nó, *Contains* igual e no máximo +1 Bézier. As amostras e a
    paridade com a v1 não mudam (lá todo pin é ponta de segmento).
- **Ficou de fora:**
  - **falha sem aviso** da clássica (trena, HDMI do Pi): nenhum número do resumo acusa; o
    remédio continua sendo olhar;
  - o enquadramento padrão da vista segue o contorno, então uma peça mal segmentada sai
    cortada — `whole=true` (agora citado na dica do `humble_active`) mostra o resto.
- **Testes:** `test_mcp` (32) e `test_segment_ai` com o crash reproduzido num subprocesso (o
  modelo de verdade) e uma `Net` falsa que confere uma `Net` por nº de pontos; pins soltos em
  `test_constraints` (cortar, mover o nó vizinho, deixar pontas de segmento), no thermpro
  (`test_pipeline`: três pins, dois `min_dist`) e na sessão (o pin volta como nó, não como
  `extra_pins`).

## D9 — Texto do `base.svg` em inglês

- O comentário e o rodapé de impressão do `base.svg` passaram do pt-BR sem acento da v1 para o
  inglês (D3), em ASCII. Só essas duas linhas mudaram: o SHA-256 do arquivo sem elas é o da v1
  (fixado em `test_target`), e o hash do arquivo inteiro passou de `615ccdc3…` para `c1b0cabf…`.
  Bases impressas com a v1 seguem valendo.

## F8.1 — Corte máximo e os aprendizados do thermpro

O thermpro rodado pela IA com simetria vertical foi aprovado pelo usuário (2026-12-14). No
caminho, duas falhas apareceram, e elas viraram padrão:

- **Métrica de corte máximo** (`max_cut_mm`, *Max cut*, aviso `pocket_cuts_part` acima de
  0,3 mm). O *Contains* (fração de área, com 0,3 mm de tolerância) deu 0,9999 com o
  `photo_tight` comendo o degrau lateral do thermpro; a profundidade dá 0,56 mm no degrau
  esquerdo. Medido contra a peça vista (antes da simetria), aberta por 0,25 mm contra o
  ruído:

  | Caso | Corte máximo |
  |---|---|
  | thermpro, resultados bons (geral, tight + `keep_bumps`) | 0,12–0,13 mm |
  | thermpro, `photo_tight` sem `keep_bumps` | 0,56 mm (degrau esquerdo) |
  | thermpro aprovado (IA, simetria) contra a foto antes do espelhamento | 0,34 mm (curva de baixo à direita); contra a silhueta espelhada, 0,06 |
  | amostras com segmentação ruim, predefinição inicial | 0,7–1,5 mm (multímetro, Pi, trena) — olhado: o corte cai onde a segmentação erra (sombra, conector brilhante) |

  Sem a abertura, a serrilha da segmentação dava até 0,45 mm num resultado bom (case_usb).
- **`photo_tight` com `mask_smooth_keep_bumps`** (8 amostras + thermpro, com os parâmetros de
  cada peça):

  | | sem `keep_bumps` | com |
  |---|---|---|
  | *Contains* mínimo | 0,9783 (trena) | 0,9986 (trena) |
  | corte máximo | 17,66 mm (pi_down: o conector inteiro) | 0,92 mm (trena) |
  | folga mínima | +0,04 mm | −0,40 mm (multímetro) |

  Piora só no multímetro (corte de 0,20 para 0,81–0,88 mm), de segmentação já ruim. Custa
  mais nós (Pi 68 → 105).
- **Agente:** as instruções do MCP mandam perguntar antes (fabricada? simétrica? medidas de
  paquímetro?) e conferir os dois lados na foto crua com simetria; a dica do `photo_tilted` e o
  manual diziam que a paralaxe deixa o contorno menor — ela o deixa **maior** (o que fica acima
  do papel projeta para fora).
- **Achado, fora do escopo:** simetria + giro manual cortam a peça. No thermpro com simetria
  vertical, 2° de giro dão *Contains* 0,9927 e corte de 1,7 mm, mesmo contra a silhueta
  espelhada (sem simetria: 0,12 mm); 90° dão 0,73 mm. A simetria das Béziers no `fit` usa o
  eixo do quadro girado. Anotado no plano.
- **Correção do achado:** a máscara é espelhada no `mask`, antes do giro; o espelho das Béziers
  era feito num eixo vertical do quadro já girado. Confirmado desligando só o espelho das
  Béziers: o corte voltou ao ruído em todos os ângulos. Agora o eixo das Béziers gira com a peça
  (`symmetrize_part`: desfaz o giro, espelha, refaz), e o eixo do editor também (90° troca
  vertical ↔ horizontal; fora dos múltiplos de 90°, sem eixo). Thermpro, simetria vertical,
  corte contra a silhueta espelhada / *Contains*:

  | Giro | antes | depois |
  |---|---|---|
  | 0° | 0,06 mm / 1,0000 | 0,06 mm / 1,0000 |
  | 2° | 1,69 mm / 0,9927 | 0,13 mm / 1,0000 |
  | 90° | 0,73 mm / 0,9983 | 0,06 mm / 1,0000 |
  | −30° | 7,83 mm / 0,9475 | 0,09 mm / 1,0000 |

  Contra a foto antes da simetria, o corte fica em 0,32–0,40 mm em todos os ângulos, como sem
  giro (0,34 mm). Teste em `TestMaxCut` (contém, corte e pocket simétrico em torno do eixo
  girado) e em `test_session` (eixo do editor).
- **Testes:** `max_cut` em `test_contour` (sintético: corte raso e comprido, degrau, espinho
  de ruído); `TestMaxCut` em `test_pipeline` (thermpro: degrau comido, simetria contra a foto,
  giro, modo fiel); curva editada em `test_session`; resumo e dica em `test_mcp`; limite no
  `ui_spec`; `photo_tight` nas amostras em `test_presets_real`.

## F9.1 — Banco de testes da IA

Rumo dado pelo usuário em 2026-12-14: a nova versão usa **só a IA**, e quem opera o PtoO é o
agente (F9 no plano). Para afiar a IA é preciso medi-la contra a peça de verdade: o *Contains*
e o corte máximo são medidos contra a própria segmentação e não veem o que ela perdeu. Caso que
motivou: o pi_down clássico cortava ~3 mm dos USB e do Ethernet com *Contains* 0,9998 e nenhum
aviso.

- **Referências:** o Pi pelo desenho mecânico oficial do Pi 3 B (mesma placa do Pi 2 B: 85 ×
  56 mm, raio 3, furos 58 × 49 a 3,5 mm das bordas), posto pelos 4 furos achados na foto
  (medidos 58,0–58,1 × 49,25–49,4; ~0,3 mm de incerteza na posição, daí tolerância 0,7 mm na
  placa); o thermpro pelo traço a caneta (faixa de medida); as outras peças por pontos lidos na
  foto retificada com grade em mm, ~1 mm para dentro da borda. Duas leituras minhas estavam
  erradas e o próprio banco mostrou (o canto da trena caía na sombra; a cabeça do barbeador tem
  32,7 mm, não 33,2): olhar a imagem do `--view` antes de registrar uma falha.
- **Resultado** (preset inicial + `ai`, sem cliques):

  | Peça | Resultado | Pior desvio |
  |---|---|---|
  | case_usb, multi_tester_down, thermpro | passa | — |
  | pi_down, pi_up | passa | placa 0,50–0,53 mm (cantos arredondados pelo fit) |
  | multi_tester_up | falha | só a metade de baixo (52,9 mm de altura a menos) |
  | zoerax | falha | a cabeça inteira acima da mandíbula fica de fora (24 mm); a clássica, de onde sai a caixa inicial, perde 35 mm; o projeto da amostra (receita da v1) acha |
  | trena | falha | o gancho da fita (4,7 mm) |
  | one_blade | falha | o topo da cabeça (~1,5 mm; cordas do `humble` com 37% de apoio) |

  O mesmo banco com o método clássico no pi_down: placa cortada 8,5 mm, conectores 7–8 mm,
  *Contains* 0,9998.
- **Testes:** `test_aibench` (pontuação sintética, dados do banco e, com o modelo local, a
  expectativa de cada peça: ~16 s).

## F9.2 — Ponto de partida da IA sem cliques

Sem cliques, a caixa que alimenta o modelo nascia da segmentação clássica; o modelo se prende à
caixa e, numa peça com linha interna, para nela. O multímetro claro (a clássica acha a metade
de baixo) saía com 40 mm de altura em vez de 94; o zoerax (a clássica perde 35 mm da cabeça),
sem a cabeça. Variantes medidas no banco (scratch, `start_ab*.py`):

| Ponto de partida | multi_tester_up | zoerax | pi_down (altura) | efeito colateral |
|---|---|---|---|---|
| caixa da clássica (antes) | 40 mm | sem a cabeça | 58,9 | — |
| + crescer o lado que a máscara toca | 40 mm (o modelo para antes da borda da caixa) | inteiro | 58,9 | — |
| caixa do canvas inteiro | o papel todo | — | — | o modelo devolve o papel |
| caixa da diferença ao papel (Lab > 10/15/20) | 94,4 | inteiro | 59,3–60,1 | a sombra de baixo entra |
| clássica + resgate a cada passo | 94,4 | inteiro | 59,7 | oscila (a caixa encolhe e cresce) |
| **clássica + resgate único, > 8 mm** | **94,4** | **inteiro** | **58,9** | nenhum (com 5 mm, a sombra de baixo do pi_down resgatava: 60,1) |

Ficou a última: a caixa converge pela clássica como antes; a região que difere do papel na cor
(distância Lab de 8 bits à mediana da foto > 15) e toca a máscara do modelo, se passar a caixa
por mais de 8 mm num lado, faz esse lado crescer até ela, uma vez. A diferença ao papel vê peça
clara no branco e também sombra — por isso só cresce a caixa, nunca é borda. Banco: 6 de 9
(zoerax passa). O multi_tester_up sai inteiro, mas o modelo deixa de fora a faixa bege da
lateral direita (~2,5 mm do corpo): borda, F9.3. Testes: modelo falso que para numa linha
interna (`StallingModel`), resgate pela região que toca a máscara, sombra rente sem resgate e
`paper_difference` vendo creme no branco, em `test_segment_ai`.

## F9.3 — Bordas que a IA deixava de fora

Depois da F9.2, três peças falhavam no banco. Olhando máscara por máscara (modelo, clássica,
diferença ao papel), duas das falhas não eram do modelo:

- **multi_tester_up** (faixa bege da lateral direita, 1,5 mm) e **one_blade** (topo da cabeça
  verde, 0,8 mm): a máscara do modelo tinha a peça inteira; quem cortava era o `humble` (`auto`),
  que troca por cordas a borda sem contraste em **cinza** — bege no branco e verde-claro na
  sombra quase não têm. Com `humble` desligado na IA, as duas passam e nenhuma outra muda além
  de décimos (multi_tester_down 72,70 → 73,04 mm de largura, dentro da faixa).
- **trena** (gancho da fita, 4,7 mm para fora, 1,5 mm de largura): o modelo, com a caixa,
  deixa o gancho de fora.

Para o gancho, medido no banco:

| Variante | trena | outras peças |
|---|---|---|
| crescer pela **cor** (croma Lab > 12/20, até 6 mm, ligada à máscara) | o gancho continua fora; +4,8 mm de largura | one_blade +860 mm² (a sombra é colorida no papel azulado) |
| **perguntar ao modelo** com um ponto só em cada região muito diferente do papel (Lab > 35) perto da máscara; aceitar objeto pequeno (≤ 2 % da peça), novo e colado | gancho inteiro (13,3 mm², confiança 0,90); 65,0 mm de altura | nada entra |

Na sombra, o modelo devolve o papel inteiro (34 018 mm²) ou a própria peça — as duas respostas
ficam de fora pelo tamanho. O resultado não muda com limiar 25, 35 ou 45 nem com tamanho
máximo de 2 % ou 5 %: em todos, só o gancho entra. Banco: **9 de 9**. Com a faixa de
crescimento em 0, a sondagem acha uma lasca da borda preta do thermpro (6,7 mm², peça de
verdade); o teste do modelo puro a desliga para medir só o modelo. Testes: `HookModel`
(modelo falso que deixa o gancho fora da caixa) com o gancho, a sombra, a própria peça, o
marcador solto, os candidatos longe/pequenos e os cliques, em `test_segment_ai`.

## F9.4 — Atritos do agente

Dois atritos do agente ao operar o PtoO, vistos no mesmo dia da F9.1:

- **`ptoo run` num projeto regravava o projeto.** Rodar um projeto de `samples/` só para olhar o
  resultado mexeu nele duas vezes (desfeito com `git checkout`). Agora o projeto de entrada
  fica como está, com um aviso; `--save-project` grava nele os parâmetros novos (e só vale com
  um projeto de entrada). O SVG e o overlay continuam sendo gravados, que é o que `run` faz.
- **O servidor MCP rodava código velho sem avisar.** Ele importa `ptoo/` ao subir; depois de
  editar o código, as ferramentas seguiam com o antigo e o agente achava que testava o novo.
  Agora o servidor guarda o `(caminho, mtime, tamanho)` de cada `.py` do pacote (30 arquivos,
  ~1 ms por conferência) e, se mudar, toda resposta ganha um texto `stale_code` pedindo para
  reconectar — inclusive as de erro.

O terceiro item, "o resumo do MCP mostra pocket − referência", precisa de uma referência
guardada no projeto: passou para a F8.2, que cria os campos de medida.

## F9.5 — A IA como padrão

Com o banco verde nas 9 peças, a predefinição inicial passou a ser **AI · general** (`ai`): a
`photo_detailed` com `method: ai`. Medido antes da troca:

| | banco (medidas reais) | amostras: contém | amostras: corte máximo | amostras: nós |
|---|---|---|---|---|
| Photo · general (foto) | 1 de 9 (só o thermpro) | 0,9991–1,0000 | até 1,51 mm (multi_tester_down) | 17–98 |
| AI · general (IA, sem cliques) | **9 de 9** | **1,0000** nas 8 | **≤ 0,40 mm** (pi_down) | 17–80 |

As colunas das amostras são contra a própria segmentação; o banco é contra a peça de verdade —
por isso a foto parece boa nas amostras e erra 8 das 9 peças no banco (metade do multímetro,
a trena sem 25 mm, o zoerax sem a cabeça).

**O que sobra da foto:** comparação e reserva. Sem o modelo (sem rede na primeira vez), abrir
uma imagem nova roda a foto com aviso em vez de falhar: no app, quando a primeira execução
falha com `ai_model_unavailable` na predefinição inicial (conferido no navegador, com o modelo
fora e a rede bloqueada); no MCP, `ptoo_open`/`ptoo_batch` sem preset devolvem o aviso
`ai_fallback`. Pedir a IA de propósito sem o modelo continua sendo erro. A IA ainda usa a foto
por dentro (a caixa nasce dela e a borda cresce por ela). A CLI sem `--preset` segue nos
defaults puros da foto (paridade com a v1, D6). Testes: a IA nas 8 amostras com o modelo de
verdade (contém ≥ 0,9999, corte ≤ 0,45 mm, folga ≥ −0,15 mm), a foto nas amostras como
reserva, a reserva no MCP com um modelo que falha, e o MCP abrindo com um modelo falso.

## Simplificação (2026-12-15, D10)

Antes da F8.2, o projeto tinha acumulado camadas que serviam à transição e não ao objetivo
(acertar o contorno com o mínimo de interação, operado por um agente):

- **v1 apagada** da árvore (fica na tag `v1-final`), com tudo que existia por ela: paridade
  (`test_parity*`, os goldens da v1 e os warps do OpenCV 4 emulados em numpy), o importador do
  `.adjust.json`, `test_no_v1`. A referência de regressão virou `tests/golden/golden.json`
  (14 receitas, métricas e hash do `d` exatos), gerado com o pipeline de antes da limpeza: o
  golden passou idêntico depois dela, ou seja, a saída não mudou.
- **Um modo, uma receita.** Saíram o modo fiel (`faithful`, `simplify_mm` e o fit "contained"
  que só ele usava) e as predefinições; os defaults de `Params` viraram a receita da IA
  (antes `ai`/`photo_detailed`), e a reserva sem modelo virou regra da sessão (`ai_fallback`),
  igual no app, na CLI e no MCP. `ptoo run` sem flags passou a rodar a IA.
- **Código morto** que só os testes usavam (Schneider antigo, Chaikin, DP/fecho do modo fiel,
  medidas do editor da v1, `process_for_print`…) saiu com os testes dele.
- **MCP de 11 para 7 ferramentas**: `ptoo_describe_params`, `ptoo_rotate`, `ptoo_ai_points` e
  `ptoo_clear_constraints` viraram o esquema e os argumentos do `ptoo_run`; o resumo ficou
  plano; a dica de cada aviso só vem na 1ª vez por conexão; a legenda da vista só na 1ª vista.
  Custo fixo por conexão (ferramentas 2 010 + instruções 644 + descrição dos parâmetros 1 821
  tokens estimados) caiu de ~4 500 para ~2 200 (ferramentas 1 915 + instruções 306).
- **Docs:** o manual entrou no README (inglês) e o design ficou com o que vale hoje; este
  histórico virou arquivo.

## F8.2 — Medidas da peça (2026-12-15)

- **Referência:** o desenho mecânico oficial do Raspberry Pi 3 B (RP-008335-DS-1) no lugar das
  medidas de paquímetro: placa 85 × 56 (r 3), furos 58 × 49, centro e altura de cada conector
  (USB 16, Ethernet 13,5, GPIO 8,5, HDMI 6,5, áudio 6). As cotas foram lidas desenhando os
  vetores do PDF; as alturas vêm do texto dele.
- **Medidas como `Params`** (`part_length_mm`, `part_width_mm`, `part_height_mm`; 0 = não
  medida) no grupo *Measurements*: app, CLI e esquema do `ptoo_run` saem do painel sem código
  novo. Não refazem estágio nenhum (só as métricas).
- **pocket − medida** no retângulo mínimo do pocket; aviso `pocket_smaller_than_measured` (e
  `ok` falso) quando um lado fica mais de 0,3 mm abaixo. Com a placa como medida, os projetos
  do Pi dão +5,5/+3,0 mm (`pi_up`) e +1,8/+2,4 mm (`pi_down`): o que passa da placa mais a
  paralaxe.
- **Banco:** os conectores dos dois Pi levam `z_board_mm` (altura acima da placa) para a F8.3.
  As duas fotos do Pi foram recortadas (EXIF 12000 × 5400): a F8.3 pede uma foto nova, inteira.

## HD de 2,5" pela norma SFF-8201 (2026-12-15)

- **Norma:** SFF-8201 Rev 3.3, tabela 3-1 e figura 3-1: 69,85 × 100,20 mm (máx. 70,10 ×
  100,45), furos M3 de baixo a 4,07 das laterais (61,72 entre centros) e a 14,00 e 90,60 da
  ponta do conector (76,60); a norma não dá raio de canto.
- **Furos na foto** (detecção de círculo na foto retificada; Ø 2,4–2,75 mm): 77,63 / 77,50 mm
  ao longo e 62,75 / 62,63 na largura — 1,3–1,6 % a mais que a norma, a paralaxe da face de
  cima (o HD está de costas). Eles põem o retângulo da norma na foto (giro −0,32°).
- **Pocket contra a norma:** a IA livre corta o retângulo em **1,0 mm** na lateral direita
  (a faixa de metal cinza-claro do HD, parecida com o papel, fica fora da segmentação — as
  métricas dizem contém 1,0000, corte 0,14); a foto clássica corta 4,2 mm; dois cliques da IA
  pioram (11,6 mm, perde a etiqueta). **IA + `shape=rect`** (r 1,5 lido na foto) contém o
  retângulo inteiro: 8 Béziers, contém 1,0000, corte 0,06, pocket − norma +1,36 / +0,42 mm;
  pelo ponto mais interno de cada lado, folga de +0,78 (conector), +0,56 (outra ponta), +0,21
  e +0,19 (laterais). A silhueta da IA sozinha ficava 1,09 e 0,81 mm dentro da norma nas
  laterais.
  O HD entrou no banco com esses parâmetros (10 de 10) e o projeto dele em `samples/` segue
  o banco, não o golden (`test_samples`).

## Furos de parafuso (2026-12-15)

- Recurso novo: furos `[x, y, d]` na sessão (desfazer, projeto, SVG em camada própria,
  conferência, `ptoo_view`, ferramenta **Holes** no app, `ptoo_edit holes` no MCP), com `snap`
  ao furo da foto.
- `snap`: Hough (raios de 0,35 a 0,65 do corte) achava o ressalto em volta do furo do HD — no
  app, um furo foi parar a 0,8 mm do centro. Trocado pela mancha redonda mais perto (Otsu na
  janela, as duas polaridades, circularidade ≥ 0,7, diâmetro 0,4–1,3 do corte, centróide):
  nos 4 furos, clicar a até 2,8 mm do centro dá o mesmo ponto ±0,05 mm, e o círculo achado
  (Ø 2,4–2,6) cobre o furo escuro. Os centros de Hough da entrada anterior ficavam até 0,3 mm
  abaixo; refeitos: espaçamento 77,90 / 77,52 ao longo e 62,69 / 62,61 na largura (+1,2 a
  1,7 %), norma reposta em (117,84, −75,64), giro −0,24°; o banco segue passando. O app manda
  `snap` só para o furo novo (antes reposicionava todos).
- HD de 2,5": os 4 furos M3 de baixo pela SFF-8201 (61,72 × 76,60, a 14,00 da ponta do
  conector), Ø 3,4 (passante), postos pelo centro e giro dos furos achados. Ficam a 0,62–0,81
  mm dos centros vistos na foto (a paralaxe da face de cima) e a 4,21–4,34 mm da borda do
  pocket (norma 4,07 + a folga do pocket). Folga do pocket contra a norma reposta, pelo ponto
  mais interno de cada lado: +0,89 (conector), +0,37 (outra ponta), +0,14 e +0,14 (laterais).

## Projetos do Pi pela IA (2026-12-15)

- O projeto salvo do `pi_down` era o da foto (receita do golden): cortava a placa do desenho em
  8,5 mm e deixava de fora os USB e o Ethernet (7,5–8,4 mm), com *Contains* 0,9998. Refeito com
  a IA sem cliques e o caso do banco, que ganhou as medidas da placa (85 × 56) e
  `smooth_mm` 2,0: com o padrão (2,5) o pocket entrava 0,40 mm no vão entre o USB e o Ethernet
  (aviso de corte); com 2,0, corte 0,25, 47 Béziers (eram 52), mesma área, pontas dos
  conectores 0,12–1,32 mm dentro, placa a 0,58 mm (tol 0,7; era 0,53). 90,75 × 59,06 mm,
  pocket − placa +5,6 / +2,8 mm (conectores + paralaxe).
- `test_samples`: um projeto da IA segue o banco mesmo quando a foto tem caso no golden (o
  golden continua rodando o `pi_down` pela foto, sem o modelo).
- O `pi_up` também: o da foto passava (placa a 0,31 mm), mas com 34 Béziers e sem os
  ajustes do banco. Pela IA, com os mesmos `smooth_mm` 2,0 e medidas da placa (o padrão
  cortava 0,32 mm, logo acima do limite): corte 0,26, 47 Béziers, 90,26 × 59,23 mm,
  placa a 0,50 mm (tol 0,7), pontas dos conectores 0,72–1,04 mm dentro, pocket − placa
  +5,0 / +3,0 mm.

## Nível automático na IA (2026-12-15)

- Pedido do usuário: a IA não endireitava a peça (o projeto antigo do `pi_up` girava −0,5° à
  mão). O `level` já existia, mas `None` só ligava no traço; agora liga na IA também (a foto,
  reserva e golden, segue desligada). Sem mudança no golden.
- **Estimador:** a ideia era alinhar a maior face reta à horizontal. Medido contra o ângulo
  dos furos: pi_up 0,49° (retângulo envolvente 0,57, maior reta 0,54), pi_down −0,38° (−0,42,
  −0,46), HD −0,24° (−0,40, −0,43). Empate; a maior reta pega diagonais (zoerax −22°) e o
  envelope já existia e recusa a trena (−7,4°, fora do limite). Ficou o envelope.
- **Banco** com o nível: 10 de 10, giros de 0,29° a 1,65° (trena e multímetro de baixo não
  giram). O corte subiu acima de 0,3 mm no pi_up (0,32), no pi_down (0,31) e na zoerax (0,44);
  girar a máscara com interpolação não resolveu (pi 0,31–0,36) e fez a case_usb falhar a
  altura. `mask_smooth_mm` 1,5 nos dois Pi (com o `smooth_mm` 2,0): 0,23 e 0,28. A zoerax fica
  com o aviso (o projeto dela é o da foto).
- **Projetos regravados:** pi_up (giro −0,57°, 49 Béziers, corte 0,23), pi_down (+0,42°, 51,
  corte 0,28), HD (+0,40°, 8, corte 0,06; os furos seguem a peça). O HD gira 0,16° a mais que
  a norma: folga lateral contra ela cai de +0,14 para +0,10 mm.
- `test_defaults_real` (defaults puros nas amostras): só o one_blade piora — folga da caixa
  envolvente −0,07 → −0,19 mm (gira 1,5°; o corte segue 0,18 e o contém sobe para 1,0000).
  Limite da folga da IA de −0,15 para −0,20 mm.
