# Design — arquitetura do PtoO v2

Documento autoritativo da arquitetura, das regras e das decisões. O uso está no
[README](../README.md); o que falta em [plano-v2.md](plano-v2.md). O
[histórico](historico.md) é arquivo (medições de cada fase); não precisa ser lido para
trabalhar.

## O quê

Foto (ou scan do traço a caneta) de uma peça sobre a base ArUco impressa → **SVG em mm** do
**pocket**: a cavidade que **contém** a peça, para um bin gridfinity. O objetivo é **acertar o
contorno** com o mínimo de interação — quem opera no dia a dia é um agente pelo MCP, então
tokens e ferramentas claras contam como qualidade.

## Regras

- **Idioma (D3).** Código em inglês; docs e comentários em pt-BR; README em inglês. **Todo
  texto que o usuário vê** (app, CLI, MCP, erros, arquivos gravados, texto do `base.svg`) em
  inglês.
- **Dependências.** Runtime só `numpy` + `opencv-python` ≥ 5.1 (venv `./.venv/`); o resto é
  stdlib. Node só em desenvolvimento (testes do JS). Nada novo sem decisão explícita (D7, D8).
- **I/O de imagem** só por `ptoo/imageio.py` — nunca `cv2.imread`/`cv2.imwrite` (falham sem
  exceção em caminhos com acento no Windows).
- **Uma API.** Nenhum adaptador tem lógica própria de pipeline ou edição; operação nova nasce
  na sessão e serve a todos.
- **Uma especificação de parâmetros.** `Params` (pipeline) dá nomes e defaults; `panel.GROUPS`
  dá rótulos, escolhas e ajuda. Dela saem o painel do app, as flags da CLI e o esquema do
  `ptoo_run` (testes conferem que todo campo é um `Params` e vice-versa, menos `ai_points`).

## Pacote

```
ptoo/
  __main__.py        `python -m ptoo` → gui | run | target | mcp
  session.py         a ÚNICA API: abrir, rodar, editar, métricas, salvar
  server.py, web/    app web local (stdlib http.server + HTML/JS/SVG, sem build)
  mcp_server.py      servidor MCP em stdio (7 ferramentas)
  panel.py           os parâmetros como DADOS: grupos, rótulos, escolhas, ajuda
  pipeline.py        Params / Edits / Result + estágios com cache
  project.py         projeto .ptoo.json
  diag.py            avisos estruturados (código + texto + dados)
  imageio.py         load/write/encode de imagem (unicode-safe, EXIF)
  target.py, target_svg.py   layout da base ArUco (puro) e o base.svg
  rectify.py         ArUco + homografia + recorte do miolo branco
  segment_ai.py      IA: modelo (baixado e conferido), caixa automática, resgate, apêndices
  segment_photo.py   segmentação clássica da foto (sombra off/remove/texture)
  segment_trace.py   segmentação do scan do traço a caneta
  maskops.py         level, symmetry, regularize, humble (agem na máscara)
  contour.py         máscara → polígono em mm; contain e corte máximo
  constraints.py     giro, pins, segmentos fixos
  geom.py            geometria pura — base do pacote
  fit/               anchored (o fit do pocket), anchors, contained, primitives, shapes, symmetry
  editcore.py, editcurve.py   núcleo do editor e curva com re-traçado LOCAL (= web/curve.js)
  holes.py           furos de parafuso: validação e o centro do círculo na foto (snap)
  svg.py             SVG final e imagens de conferência
tests/               unittest (`tests/run_tests.py`); golden/, js/, aibench.py
samples/             fotos de exemplo e seus projetos
bench/parts.json     medidas de referência do banco da IA
```

Camadas: `geom` não importa nada de `ptoo`; `target` é puro; `fit/` não conhece o pipeline;
`pipeline` não conhece a sessão; os adaptadores só falam com a `session`.

## Base de calibração

`target.py` é a fonte única do layout (A4, moldura `DICT_4X4_50`, miolo branco): `target_svg.py`
desenha a partir dela e `rectify.py` monta a homografia a partir dela. A geometria do
`base.svg` é fixada por SHA-256 em teste (bases já impressas seguem valendo); o arquivo inteiro
também, e o `.gitattributes` o mantém em LF.

## Pipeline

Um `Pipeline` por imagem; cada estágio é **memoizado** pela fatia de parâmetros que usa mais a
chave do anterior (mudar `min_dist_mm` refaz só `fit` + `metrics` — é o que dá a prévia ao vivo):

```
rectify(img, dict, base_span, base_refs)  ← 1× por imagem; a pose e as réguas da folha saem daqui
  → embed                     ← só na IA: o codificador do modelo, 1× por foto
  → segment(method)           ← ai | photo | trace
  → parallax(medidas | widest_z)  ← só com câmera; encolhe a máscara para o nadir
  → mask(level, symmetry, mask_smooth, humble)
  → orient(edits.rot)         ← giro manual: foto + máscaras giram juntas
  → outline(edits.pins/segs, clearance)  ← polígono crescido da folga + pins + segmentos
  → fit(min_dist, smooth, pocket_eps, line/arc tol, shape)
  → metrics                   ← contain, corte máximo, folga, Béziers
```

Os defaults de `Params` são a receita da IA (`method="ai"`, `shadow="remove"`,
`mask_smooth_mm=2`, `keep_bumps`, `smooth_mm=2.5`, `min_dist_mm=10`, `pocket_eps_mm=0`).
O **nível** (`level=None`) é automático na IA e no traço e desligado na foto (a reserva segue
o golden): gira a peça pelo menor retângulo que envolve a máscara, de 0,2° a 7°.
O pipeline só faz **pocket** (o modo "fiel" saiu). A simetria da máscara vem antes do giro;
por isso o espelho das Béziers usa o eixo girado junto (girar não muda o formato do pocket).
O cache guarda também os avisos de cada estágio. O detalhe de cada algoritmo está no cabeçalho
do módulo.

### Câmera e base impressa (F8.3)

- **Pose:** `rectify_photo` resolve a pose pelos cantos dos 32 marcadores (`solvePnP`
  iterativo; o IPPE errava ~0,9° nas cenas sintéticas): altura do centro óptico sobre o papel,
  o ponto sob ela (nadir, no referencial da segmentação) e a inclinação, que dá o aviso
  `photo_tilted`. Perto do nadir a base não separa focal de altura, então a focal vem do EXIF
  (`imageio.read_camera`: focal equivalente 35 mm e o quadro da câmera; convenção de sensor
  4:3, `f = f35 · lado maior · 1,25 / 43,27`). Arquivo com outro tamanho que o quadro =
  recortado → chute `1,2 · lado maior` (`focal_from: "guess"`). Medido: o EXIF bate com a
  altura tirada do passo do GPIO contra os furos do Pi (H ≈ 418 mm; 420–510 pela placa).
- **Escala da base:** a impressora encolhe ou estica a folha (a do usuário: −0,3 a −0,5 %).
  `base_span_mm` = o vão medido do 1º ao 5º marcador da fileira de cima, bordas de fora
  (nominal 120,4 mm; cabe num paquímetro de 150): as posições dos marcadores viram s × o
  nominal e o referencial da segmentação escala por s em torno da origem. 0 = confiar na
  impressão; mais de ±10 % do nominal é recusado.
- **Folha A4 e anel-guia** (F8.7, `baseref.py`, `Params.base_refs` = `auto` | `off`): a
  homografia dos marcadores erra a escala da peça de dois jeitos, medidos no medidor de raios
  (paquímetro 93,10 mm) e confirmados nas 9 fotos das amostras:
  - **a impressora:** sem `base_span_mm`, as bordas da folha (o corte do papel, 297 × 210)
    medidas nas unidades dos marcadores dão a escala por eixo (perfis a cada 1 mm, os 15 mm
    dos cantos de fora, borda papel × mesa ≥ 12 de L, mediana; cada eixo precisa das duas
    bordas opostas; um eixo só vale para os dois; além de ±1,5 % não é A4). Nas amostras:
    −0,27 a −0,33 % no lado de 297, −0,52 % no de 210 (só o medidor mostra as duas bordas
    compridas). Mesa branca, folha recortada ou fora do quadro: sem régua, fica a dos
    marcadores. O paquímetro (`base_span_mm`) manda;
  - **a periferia da folha:** o anel-guia impresso (r 68, sempre esteve no `base.svg`; a
    geometria agora mora no layout, `target_layout()["ring"]`) sai na foto 0,5–0,9 % **menor**
    que os marcadores dizem, em todas as amostras (rms da elipse 0,04–0,07 mm) — a folha que
    levanta na borda, ou a distorção da lente, que a moldura não separa da escala. O anel fica
    a poucos cm da peça: a elipse que ele faz (perfis radiais a cada 0,25°, o centro do traço
    pela parábola do mínimo, fora os ticks cardeais e o que a peça cobre; precisa de 40 % dos
    ângulos em 7 de 8 octantes e rms ≤ 0,12 mm) vira o círculo impresso (raio × a escala da
    impressora), por uma afim sem giro em torno do centro dele. Peça por cima do anel: fica a
    dos marcadores.

  As duas entram numa afim depois da homografia (`baseref.correction`); o canvas cobre o miolo
  na escala da impressora e o nadir passa pela mesma afim. `Result.base_refs` = `{sheet:
  {x_pct, y_pct}, ring: {scale_pct, rms_mm, points}}` (o resumo do MCP: `base_scale`).
  Projeto salvo antes da F8.7 (sem `base_refs`) abre com `off`: os pins, furos e a curva dele
  foram feitos no quadro dos marcadores (one_blade e zoerax ficam assim no golden).
  Medido no medidor de raios (2026-12-17; paquímetro 93,10, ~25,4 na ponta 7|8, 24,8 nas
  pontas comuns), silhueta da IA: marcadores 93,14 / 25,16 / 24,50; com folha + anel 93,37 /
  25,26 / 24,69; com a paralaxe da altura (2 mm) 92,75 / 25,03 / 24,38. O elo mais fraco é
  a folha: a borda que levanta parece mais para fora e puxa a escala da impressora para baixo.
  O nível do corte da borda da IA (`AI_EDGE_LEVEL`, 0,5) quase não muda o comprimento (0,5 →
  0,7: −0,1 mm): a borda do modelo manda; ficou 0,5.
- **Distorção da lente:** um k1 pelos cantos baixa a reprojeção de 2,3 para 1,7 px nas fotos
  do M54, mas a moldura só vê a borda. Não corrigida: no miolo o anel mede o efeito somado
  (lente + folha levantada) e o corrige.
- **Paralaxe** (estágio `parallax`, entre `segment` e `mask`): a borda a z mm do papel sai
  H/(H − z) maior, empurrada para fora do nadir; a máscara (e a foto que o humilde consulta)
  encolhem para o nadir por s = (H − z)/H. A foto exibida não muda: o pocket fica dentro da
  borda fotografada. O z vem, em ordem: **da medida** — s leva a silhueta crua à medida
  (`part_length_mm`/`part_width_mm`, as dimensões **totais** da peça), pelo lado que encolhe
  **menos**, para o pocket nunca cortar a peça; com a folga, o pocket fica medida + 2 × folga
  — ou de **`widest_z_mm`**, a altura da seção mais larga. Recusa (aviso `parallax_disagrees`,
  sem correção) quando a medida pede uma borda acima de `part_height_mm` + 1,5 mm ou um
  encolhimento de mais de 10 % (a medida não é da peça, ou a segmentação pegou sombra); medida
  maior que a foto não cresce nada. Desligada sem câmera, no traço a caneta (está no papel) e
  com `parallax: "off"`; sem nada que dê o z, o estágio nem roda (as medidas sozinhas não
  refazem estágio). Medido (2026-12-16): no multímetro o pocket passou de medida +2,86/+2,61
  para +0,51/+0,80 mm (z = 11,9 mm a H = 456 mm, focal do EXIF), corte 0; no HD, de
  +1,79/+0,81 para +1,04/+0,30 (z = 2,9 mm, focal chutada). Nos Pi a medida 85 × 56 é da
  placa, não da peça (os conectores passam da borda em alturas diferentes): saiu dos projetos
  — uma escala só para alturas misturadas cortaria o que está mais baixo. `Result.parallax` =
  `{scale, z_mm, source, height_mm, focal}`; o resumo do MCP mostra `parallax`.
- **Pontos de altura** (F8.4, `Params.height_points` [(x, y, z)] no referencial da segmentação;
  `parallax.py`): alturas misturadas. Cada clique marca uma **face** da borda — o ponto da
  borda mais perto (até 3 mm) e os vizinhos enquanto a normal vira menos de 60° — e, na IA,
  só enquanto ela encosta (1 mm) na parte que o modelo recorta de um ponto 1,5 mm para dentro
  do clique (se o modelo pega mais da metade da peça, vale só a face). A face recua pela
  componente normal de (z/H)·(p − nadir); o resto pela altura base (a da medida, resolvida
  depois dos pontos pelo lado que encolhe menos; `widest_z_mm`; ou 0). Sem pontos, o caminho
  da F8.3 fica como está. Por que as duas regras (2026-12-16, Pi com z do desenho + 3,5 mm de
  placa, chutado): só a região do modelo levava junto a borda da placa que aparece além do
  lado de cima do USB (placa cortada em 2,7 mm), e clicar a placa não separa nada (o modelo
  devolve o Pi inteiro); só a face juntava o lado direito inteiro (54 mm) e a alavanca do
  multímetro com a parede (91 mm). Com as duas: faces de 6 a 18 mm, uma por conector, placa a
  0,31 mm (tolerância 0,7), corte 0,09. A interseção S ∩ s·S (exata para um prisma em
  qualquer lugar da foto) foi medida e não muda nada nas amostras: o nadir cai dentro da peça
  em todas. No multímetro a folga da largura (+1,75) não é da alavanca: para bater com a
  medida, a largura pede z ≈ 15,6 mm e o comprimento 12,7 (com a medida refeita, 89,60 ×
  69,88: +0,94/+1,48).
- **A medida manda** (`parallax.fit_heights_to_measure`): com medida e pontos de altura, se os
  pontos levam a peça abaixo da medida, as alturas encolhem juntas até ela caber (aviso
  `height_points_reduced`). Medido no Pi (paquímetro, 2026-12-16: 89,05 × 58,42 com os
  conectores, placa 84,99 × 56,05): a foto já está no tamanho do paquímetro (+0,07/−0,04 mm),
  e as alturas do desenho deixavam o comprimento 0,18 mm abaixo dele. A escala da foto está
  ~1 % pequena no plano da placa (os furos: 57,77 × 48,85 contra 58 × 49) e anula a paralaxe
  dos conectores — erro de escala e paralaxe são do mesmo tamanho. Com a medida, o Pi sai
  +0,56/+0,33 (≈ 2 × folga) sem correção nenhuma.

### Segmentação por IA

MobileSAM (ONNX) no `cv2.dnn` do OpenCV 5.1 (D7), baixado na 1ª vez e conferido por SHA-256
(`PTOO_MODEL_DIR`). O `embed` (~0,5 s) é memoizado; cliques só rodam o decodificador (~0,05 s;
uma `Net` por nº de pontos, contra um crash nativo do 5.1).

- **Sem cliques:** caixa automática que parte da segmentação clássica (+3 mm) e é refeita da
  máscara do modelo até estabilizar. **Resgate:** se a região que difere do papel na cor passa
  a caixa em mais de 8 mm num lado, a caixa cresce até ela, uma vez (o modelo às vezes para numa
  linha interna). **Apêndices:** regiões bem diferentes do papel a 0,5–8 mm da máscara são
  perguntadas ao modelo com um ponto; entram se pequenas, coladas e com confiança ≥ 0,85.
- **Cliques** (`Params.ai_points`: `(x_mm, y_mm, 1 peça | 0 não é peça)`, referencial da
  segmentação; a sessão converte da tela por `Result.display_affine`).
- **Borda:** o modelo decide a região; a clássica só **cresce** a borda até `ai_band_mm`. Na IA,
  `humble` `auto` = desligado.
- **Meio-contraste** (F9.4, `segment_ai.refine_edge`, `ai_edge_mm` 1,5): a máscara do modelo
  (256² sobre a foto de 1024 px, ~0,23 mm/px) fica 0,3–0,5 mm dentro da borda real e arredonda
  pontas finas. Cada ponto da borda vai, pela normal, ao meio caminho entre a peça e o papel na
  distância de cor ao papel (`paper_distance`): a peça é a mediana do perfil de −1,5 a −0,75
  mm, o papel a de +0,75 a +1,5, e o cruzamento do meio mais perto do ponto é a borda; o
  deslocamento é suavizado por mediana (±0,5 mm). Só **cresce**, e só onde peça e papel
  diferem ≥ 25 (peça creme no branco fica com a borda do modelo); a sombra suave, mais clara
  que a peça, puxa pouco o meio. Medido (2026-12-16): medidor de raios de 13 pontas de dente
  fora (até 0,67 mm) para 5 (até 0,29) e passa no banco; HD medida − norma +1,04/+0,30 →
  +0,82/+0,10; multímetro +0,65/+0,88 → +0,88/+1,45 (a parede lateral vista em perspectiva
  entra, e a escala única da paralaxe deixa folga: o limite da F8.4); as outras peças crescem
  0,1–0,8 mm. Uma 2ª passada do modelo num recorte foi tentada e saiu (o medidor seguia
  falhando, o multímetro ganhava 5,7 mm).
- **Reserva:** sem o modelo (sem rede na 1ª vez), `Session.run` roda a foto clássica e avisa
  `ai_fallback` (app, CLI e MCP iguais).

### Ajuste

O fit põe âncoras na silhueta suavizada (`smooth_mm`) a ≥ `min_dist_mm` e, entre duas
âncoras, **uma cúbica contida** que estufa para fora até conter o piso (a silhueta com folga,
suavizada). Retas e arcos detectados viram primitivas. Detalhes no cabeçalho de `fit/`.

- **Divisão** (2026-12-16, `fit/contained._contained_split`): quando nenhuma cúbica contém o
  trecho — entalhe, dente, entalhe, como no medidor de raios —, a de menor penetração cortava
  a peça (1,07 mm no dente entre os entalhes de 1 e 2 mm). Se a cúbica penetra o piso mais que
  `MAX_CUT_WARN_MM`, o trecho é dividido no ponto do contorno mais perto de onde ela penetra,
  com o nó empurrado para a borda do piso e a tangente da marcha (G1). A divisão só fica se
  baixar a penetração em ≥ 0,1 mm. Com limiar 0,1 o `pi_down` ia de 93 a 194 nós; com 0,3 vai a
  104 (contém 0,9986 → 0,9990) e as outras receitas do golden não mudam. Medidor: corte
  1,07 → 0,34 mm, 53 → 57 nós; o resto é o recuo do low-pass na ponta viva (a alavanca é o
  `smooth_mm`). Pôr a silhueta crua no piso também foi tentado e saiu: tirava só mais 0,06 mm
  e, nos cantos vivos, forçava raios de 0,4 mm (regra de impressão) e folga a mais.
  A cúbica que **estufa** mais de 0,6 mm para longe do contorno do trecho também é dividida
  (no ponto do contorno mais perto de onde ela mais se afasta), se a divisão não penetrar o
  piso e baixar o estufamento em ≥ 0,1 mm: no Pi com a borda da F9.4, a tangente da âncora
  vinda do canto do conector de áudio fazia uma cúbica sair 1,09 mm (pocket 59,74 de largura
  em vez de 58,78). No golden: +2 a +4 nós em thermpro, thermpro_traced, `pi_down` e zoerax,
  mesmas medidas.
- **Raio de canto** (`corner_radius_mm`): é o raio **da peça**, medido com o medidor de raios.
  A silhueta do fit já cresceu a folga, então o pocket usa raio + folga — o canto fica
  concêntrico ao da peça e a folga não encolhe nele. Vale para `shape=rect` (multímetro: 4
  cantos de 6,2 mm, 8 Béziers) e para o prior dos arcos no fit genérico.

### Métricas

- **contain**: fração da silhueta de referência dentro do pocket; limite
  `CONTAIN_COVERAGE = 0,99` (aviso `pocket_undercontained`).
- **max_cut_mm**: profundidade do ponto da peça mais longe do pocket, medida na silhueta
  **vista** (antes da simetria e da regularização, aberta 0,25 mm contra espinhos); acima de
  `MAX_CUT_WARN_MM = 0,3`, aviso `pocket_cuts_part` com o lugar. O *contain* é fração de área e
  quase não vê um corte raso e comprido; o corte vê.
- **vs_measured_mm** (F8.2): pocket − medida da peça (`part_length_mm`, `part_width_mm`; 0 =
  não medida), no retângulo mínimo do pocket (`contour.extent`: lado maior × menor, como um
  paquímetro mede, qualquer que seja o giro). Abaixo de −`MAX_CUT_WARN_MM` num lado, aviso
  `pocket_smaller_than_measured` (também na curva editada) e `ok` falso no MCP. É a única
  métrica contra a peça real. Com câmera, as medidas também dão a paralaxe (acima). A conta é
  contra medida + 2 × folga (`measured_need_mm`): o aviso sai quando o pocket fica mais de
  0,3 mm abaixo disso — a peça entra mas sem folga também é aviso, com mensagem própria.
  `part_height_mm` não dá o z: no multímetro (27,6 mm de altura) a borda que a foto vê está a
  ~12 mm do papel, não no topo — corrigir pela altura total encolheria o pocket ~4 mm e
  cortaria a caixa; ela só limita o z que a medida pode pedir.
- **Folga** (`clearance_mm`, **por lado**, até 3; 0 = padrão = **a precisão da foto**;
  decisão do usuário 2026-12-17: sem folga fixa — a de 0,2 mm era só um exemplo). A folga é
  o quanto a borda da peça pode estar FORA do contorno pelo que a foto mostra
  (`precision.py`, estágio `precision`, memoizado com a segmentação). Quatro termos, por lado,
  em quadratura, arredondados para cima a 0,01 mm:
  - **borda:** a borda da foto é uma rampa peça → papel; o contorno corta no meio (50 %) e a
    peça pode ir até onde a rampa cai a 25 % do contraste. Mediana dessa largura ao longo da
    segmentação ANTES da paralaxe (a borda que a foto mostra), na distância ao papel da foto
    achatada; precisa de contraste ≥ 12 em 20 % da borda, senão 0,3 mm. O 25 % saiu do
    medidor de raios: as larguras ficaram 0,05–0,07 mm/lado para dentro do paquímetro, a rampa
    50 → 25 % mede 0,15;
  - **quadro:** o rms da elipse do anel-guia (0,04–0,05 mm nas amostras); sem anel, 0;
  - **escala:** a incerteza da escala (%) × meia maior dimensão da peça. A impressora: 0 com o
    vão medido (`base_span_mm`); com as duas bordas da folha, metade do desacordo entre elas;
    com uma, 0,15 %; sem folha, 0,3 % (a do usuário mediu −0,27 a −0,52 %). Sem o anel, soma
    0,7 % da periferia (0,5–0,9 % nas 9 fotos), em quadratura;
  - **pixel:** mm/px ÷ √12 (0,036 mm).

  `Result.precision` = os termos + `clearance_mm` usada + `source` (`photo` | `set`, quando
  `clearance_mm` > 0 manda); o MCP mostra `precision_mm`, a CLI uma linha `clearance`. Nas
  amostras (2026-12-17): 0,13 (HD) a 0,21 mm (case_usb, sem folha); a lâmina e o zoerax, sem
  anel (a peça cruza o anel, ou projeto antigo em `off`), 0,56–0,65. Medidor de raios: 0,17
  (borda 0,15, anel 0,05, escala 0,05) e o pocket fica acima do paquímetro nas três medidas
  (+0,26 / +0,18 / +0,06 mm por lado). O banco (`bench/parts.json`) mede as faixas de tamanho
  sem a folga (pocket − 2 × folga). Um projeto salvo com folga > 0 a mantém.

  A silhueta que alimenta o fit cresce a folga no `outline`
  (`contour.offset_outline`: raster a 32 px/mm, curva de nível da distância; cantos convexos
  arredondados com raio da folga, sem laços nos côncavos); a referência do `contém` e do corte
  é a peça sem folga, então `clearance_mm` das métricas ≈ 2 × folga e o corte ≈ 0. Mudar a
  folga refaz `outline` + `fit`, não a segmentação. Medido no golden: pocket +0,36 a +0,51 mm
  por eixo; contém igual ou melhor (trena 0,9950 → 0,9986; pi_down 0,9998 → 0,9986).
- **obj_mm / pocket_mm / clearance_mm**, **beziers**, **firm_frac**, **flags** (trechos
  incertos), **shape**.

As métricas são medidas nas cúbicas que vão para o SVG. **Limite conhecido:** tudo é medido
contra a própria segmentação; o que ela perdeu não aparece — exceto no `vs_measured_mm`, quando
a peça foi medida. Por isso o agente olha (`ptoo_view`) e pergunta as medidas.

### Avisos

`diag.warn(code, message, **data)`: a sessão coleta por operação (`ContextVar`) e devolve
`[{code, message, data}]`. O código é estável; o MCP junta uma dica do que fazer (`HINTS`,
só na 1ª vez por conexão).

## Sessão

`session.py`: entradas e saídas em JSON, imagens como PNG, erros como `SessionError(code,
message)` (os adaptadores mapeiam para HTTP, exit code ou MCP). Operações: `load(path, params)`
(imagem ou projeto; imagem com projeto ao lado abre o projeto), `open*`, `run(params,
edits=None)`, `set_ai_points`, `edit(op)` (move, move_selection, align, insert, delete,
straighten, toggle_pin, handle, mirror, holes, reset, undo, redo), `rotate`, `clear_constraints`,
`state()`, PNGs de conferência, `svg`/`save*`.

### Edições e reajuste

- O que o usuário faz vira **restrição** sempre que possível: **giro**, **pins** (nó movido;
  alça mexida fixa o nó e os vizinhos) e **segmentos fixos** (trecho entre dois pins). Elas
  entram no `orient`/`outline` e saem literais nas cúbicas (segmento pela costura, pin solto
  como nó exato).
- `run` sem `edits` reaplica as restrições correntes. O que não é restrição (nó só
  inserido/excluído, espelhamento) se perde no reajuste — o app pergunta antes.
- A curva de um run não é re-traçada; o re-traçado do editor é **local** (nó movido recalcula a
  tangente dele e dos vizinhos). `web/curve.js` é cópia do Python para o arrastar responder na
  hora, mantida igual por vetores compartilhados (`tests/golden/editcurve_vectors.json`, D4).
- **WYSIWYG:** o SVG salvo é a curva corrente. Desfazer/refazer até 200 passos.

### Furos

- Furos de parafuso `[x, y, d]` (mm; `d` = diâmetro do **corte**, ex.: 3,4 para M3 passante)
  ficam na sessão **à parte da curva**, no referencial da segmentação: seguem a peça num giro e
  sobrevivem a um novo run; só uma imagem nova os apaga. `edit {op: "holes", holes, snap?}`
  troca a lista inteira (entra no desfazer); `snap` centra cada um no círculo que a foto mostra
  a até 3 mm (`holes.snap_px`: a mancha redonda mais perto, clara ou escura, pelo centróide;
  o diâmetro continua o pedido). `snap` = `true` ou a lista dos índices a centrar (o app
  centra só o furo novo).
- Saem no SVG como camada própria (`<g id="holes">`, azul) — o CAD corta com outra
  profundidade —, na conferência e no `ptoo_view` (círculo + cruz) e no projeto. Furo que não
  cabe inteiro no pocket dá `hole_outside_pocket`.
- A foto vê um furo numa face acima do papel espalhado pela paralaxe (no HD de costas, +1,2 a
  1,7 %, ~0,7 mm por furo): com desenho ou norma, as posições vêm deles, postas na foto pelos
  centros achados.

## Adaptadores

- **App** (`gui`): `ThreadingHTTPServer` em `127.0.0.1`, só aceita o próprio `Host`. API =
  espelho da sessão (cabeçalho de `server.py`); o painel vem de `panel.ui_spec()` (grupos +
  defaults); "Reset to defaults" volta aos defaults.
- **CLI** (`run`): flags geradas de `panel.GROUPS`; grava SVG, conferência e projeto. Com
  projeto de entrada, as flags mudam só aqueles parâmetros e o projeto só é regravado com
  `--save-project`; `run imagem` nunca sobrescreve projeto. `target` gera o `base.svg`.
- **MCP** (`mcp`): JSON-RPC 2.0 em stdio escrito à mão (D8); stdout só do protocolo. Erro de
  ferramenta = resultado com `isError` e `código: mensagem`. Se o código em disco mudou depois
  de subir, toda resposta ganha `stale_code` (reconectar).

### Ferramentas MCP

Desenho a partir de quem usa: um agente com contexto caro que precisa **ver** para julgar.

| Ferramenta | Faz |
|---|---|
| `ptoo_open` | abre imagem ou projeto (com `params` opcionais) e roda |
| `ptoo_run` | `params` parciais (esquema inline, gerado do painel), `rot_deg`, `ai_points` (`[]` = caixa automática), `clear_pins`; sem nada, devolve o resumo |
| `ptoo_view` | JPEG do contorno sobre a foto (`check`, `mask`, `photo`): enquadra a peça, `region` em mm (zoom até 8×), grade em mm, nós numerados = o `i` do `ptoo_edit`; o texto dá o mapeamento px ↔ mm; legenda só na 1ª vista |
| `ptoo_edit` | operações de nó e `holes` (furos); `insert`/`delete`/`straighten` avisam que renumeraram |
| `ptoo_status` | resumo + caminhos; `nodes=true` dá `[i, x, y, "pin"?, "line"?]` |
| `ptoo_save` | grava SVG, conferência e projeto (`svg_path` opcional) |
| `ptoo_batch` | pasta ou lista com curingas, uma sessão por arquivo, `save` opcional |

O **resumo** é plano e curto: `ok`, `contains`, `max_cut_mm`, `part_mm`, `pocket_mm`,
`clearance_mm`, `vs_measured_mm` (com medida), `beziers`, `nodes`, `bbox_mm`, só os `params` fora do default, `rot_deg`,
`pins`/`lines`, `holes`, bloco `ai` (score, cliques, resgate, apêndices) e `warnings` (com dica só na 1ª
vez). Coordenadas: mm, Y para cima, referencial da tela. Nada é gravado sem `ptoo_save`.

## Projeto

`<nome>.ptoo.json` ao lado da imagem (`ptoo-project`, versão 1): `image` relativo, `name`,
`params` completos, `edits` (`rot_deg`, `center`, `pins`, `segments`), `holes` (referencial da
segmentação), `curve` (só quando difere da do run), `svg` e `metrics`. Projeto de versão mais nova é recusado; gravação atômica;
parâmetros removidos (`faithful`, `simplify_mm`) são ignorados ao ler.

## Testes

`.venv/Scripts/python tests/run_tests.py` (`-q` = resumo); verde = exit 0.

- **Unidade por módulo** e **integração** (pipeline, sessão, CLI, servidor, projeto, IA com
  modelo falso, MCP — inclusive `python -m ptoo mcp` num subprocesso).
- **Golden** (`tests/golden/golden.json`, `test_golden`): 10 receitas nas amostras, métricas e
  SHA-256 do `d` do SVG **exatos**. Mudança deliberada de algoritmo regrava com
  `python -m tests.test_golden --write`, com a medição no commit. `test_samples` confere os
  projetos de `samples/` contra ele — ou, num projeto da IA (o golden roda sem o modelo; hoje
  o HD de 2,5", os dois Pi e o multímetro; `pi` e `multitester` são fotos inteiras, com o EXIF
  valendo), contra os parâmetros do caso dela no banco.
- **Com o modelo de verdade** (pulam sem ele): `test_defaults_real` (foto e IA seguram as
  amostras) e `test_aibench` — o **banco da IA** (`bench/parts.json` + `tests/aibench.py`): a IA
  sem cliques contra pontos, regiões e faixas de medida reais de cada peça (tolerância padrão
  0,3 mm); cada peça registra `expect`, e mudar de resultado falha até a expectativa ser
  atualizada no commit. Nos dois Pi, os pontos dos conectores levam `z_board_mm`, a altura
  acima da placa pelo desenho oficial (para a F8.3). O HD de 2,5" (`HD_2.5`) é a peça da
  norma SFF-8201: o retângulo nominal posto pelos 4 furos M3 achados na foto; o caso roda com
  `shape=rect` e as medidas da norma. O multímetro roda com `shape=rect` e raio 6 mm (medidor
  de raios). O **medidor de raios** (`radius_finder`: entalhes de 1 a 12 mm, pontas convexas de
  3 e 5 mm, dentes vivos) tem as pontas dos dentes lidas na borda de meio-contraste da foto
  (antes do nível, suavizada 0,4 mm), não na máscara da IA; passa desde a F9.4 (pior ponta
  0,29 mm). `tests/aibench.py [peça …] [--view]` imprime a tabela e
  grava imagens em `scratch/aibench/out/`.
- **JS:** `node --test tests/js/` via `test_js` (pula sem node).

## Decisões

- **D1 — App web local** (stdlib + HTML/JS/SVG, sem build); Qt seria +~200 MB.
- **D2 — Git:** trabalho no branch `v2`; `master` avança por fast-forward com o OK do usuário.
- **D3 — Idioma:** ver [Regras](#regras).
- **D4 — JS testado com `node --test`**, vetores compartilhados com o Python.
- **D7 — IA no `cv2.dnn` do OpenCV 5.1**, sem `onnxruntime`: mesmo resultado (0–3 px) e tempo
  igual ou menor.
- **D8 — MCP à mão sobre a stdlib:** o SDK oficial traz ~15 dependências para transportes que
  stdio não usa.
- **D10 — Simplificação (2026-12-15).** A v1 e tudo que existia por ela saíram (paridade,
  warps do OpenCV 4, importador do `.adjust.json`, `test_no_v1`); a referência passou a ser o
  golden da própria v2. Saíram o modo fiel (`faithful`, `simplify_mm`), as predefinições (os
  defaults viraram a receita da IA, a foto é a reserva automática) e o código morto que só os
  testes usavam. O MCP foi de 11 para 7 ferramentas (o esquema dos parâmetros dentro do
  `ptoo_run`, rotação/cliques/pins como argumentos dele, dicas só na 1ª vez). Custo fixo por
  conexão (ferramentas + instruções + descrição dos parâmetros, ~4 caracteres por token): de
  ~4 500 para ~2 200 tokens.
- **D11 — Nível automático na IA (2026-12-15).** O SVG sai alinhado à base sem o usuário
  girar. Estimador mantido (retângulo envolvente) contra a ideia da maior face reta: nas três
  peças de ângulo conhecido erram o mesmo (≤ 0,2°); a maior face reta escolhe diagonais
  (zoerax −22°) e o envelope recusa o que não é retangular (trena, fora dos 7°).
