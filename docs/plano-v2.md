# Plano da v2 — o que falta (F6, F8)

Status: **F0–F5 e F7 fechadas** — a v2 está utilizável (app, editor, projetos, CLI, servidor
MCP). Este documento guarda só o trabalho por fazer (e as decisões em aberto, quando houver).
O que as fases fechadas decidiram está nos docs autoritativos: [design.md](design.md)
(arquitetura, regras, decisões D1–D9), [manual.md](manual.md) (uso) e
[historico.md](historico.md) (evolução e medições). Quando uma fase daqui fechar, o que ela decidiu migra para lá e sai daqui.

**Como retomar com contexto limpo:** ler [AGENTS.md](../AGENTS.md), [design.md](design.md) e este
plano, e `git log --oneline`. A v1 de referência se consulta em `v1/` (nunca importada).

## 1. Fases

Cada fase termina com suíte verde, commit(s) com o porquê e a checagem "v2 roda sem `v1/`".

- **F6 — Segmentação por IA.** Terceiro método ao lado de foto e traço: o usuário clica na peça
  (e, se precisar, num ponto de sombra como "não é peça") e um modelo do tipo SAM devolve a
  máscara. A IA decide **o que** é peça — o ponto fraco do pipeline clássico (sombra, reflexo,
  metal claro no papel branco) — e a segmentação clássica ajusta **onde** fica a borda,
  porque o modelo trabalha em ~1024 px (~0,2–0,5 mm por pixel no miolo); a F6.3 mediu como
  (ver [design.md](design.md#segmentação-por-ia-f63)). Bordas aprendidas (HED/PiDiNet) entram como reforço do "apoio visual" do
  `humble`. A prova de viabilidade (F6.1) decidiu a D7: o modelo roda no `cv2.dnn` do
  OpenCV 5.1, sem dependência nova (ver [design.md](design.md#decisões)). Modelo baixado na 1ª
  vez que for usado, fora do git; inferência uma vez por foto (cache do estágio). **Critério:**
  só vira padrão se medir melhor
  que a segmentação clássica, tendo como referência o **scan do traço a caneta** da mesma peça
  (sem sombra nem paralaxe) — o que pede mais pares foto + scan além do thermpro. As medidas
  de paquímetro da F8.2 entram como referência junto com o traço (a linha de caneta fica
  ~0,75 mm por lado fora da peça).
- **F8 — Medidas e perspectiva.** Para peça **fabricada** (não orgânica: simétrica, raios
  definidos e iguais), a borda vista na foto é uma pista, não a verdade. Motivação, medida no
  thermpro (2026-12-14): a pose da câmera tirada da base ArUco com a focal do EXIF (Galaxy
  M54, 23 mm equiv.) põe a câmera a **~185 mm** do papel, quase sobre a peça; nessa altura uma
  borda a 10 mm do papel aparece 1,6–2,3 mm para fora (largura +3,9 mm), a 20 mm o dobro, e
  **mais no lado mais longe do ponto sob a câmera** — por isso a foto mostra raios diferentes
  num objeto simétrico. No thermpro a foto (68,0 × 71,1 mm) bate com o traço (69,5 × 72,9 por
  dentro da linha), então a parte mais larga dele fica rente ao papel; só uma medida diz isso.
  No mesmo dia, o resultado aprovado pelo usuário foi IA + `symmetry: vertical` +
  `photo_tight` com `mask_smooth_keep_bumps`, e duas falhas apareceram: o *Contains* (fração
  de área, medida contra a silhueta já espelhada e suavizada) deu 0,9999 com o pocket cortando
  0,4 mm de um degrau; e o `photo_tight` sem `keep_bumps` come saliências em silêncio.
  Pipeline previsto:

  ```
  rectify (+ pose da câmera) → segment → parallax (novo) → mask (level, symmetry, …) → fit
    → metrics (+ corte máximo, + vs. medidas)
  ```

  A correção de paralaxe vem **antes** da simetria: o inflado é assimétrico, e espelhar antes
  puxaria a média para o lado mais inflado. **Critério:** cada passo só vira padrão se medir
  melhor que o atual contra as medidas de paquímetro (e o traço, onde houver).

### Decisões em aberto (F8)

- **Fotos recortadas:** trena, zoerax e one_blade foram recortadas/redimensionadas depois de
  tiradas (EXIF de 2110–5219 px contra 12000 px do sensor); a focal do EXIF não dá mais a
  focal em pixels nem o centro óptico. Avisar e cair no chute atual (`f ≈ 1,2·lado`), ou
  estimar a focal pela própria homografia quando a foto tem inclinação?
- **Altura da seção mais larga:** campo numérico (`widest_z_mm`) ou escolha simples (rente ao
  papel / meio / topo)? Com a largura medida, ela pode ser resolvida pela própria foto.
- **Simetria:** a média das metades (hoje) ou ficar com a metade mais perto do ponto sob a
  câmera (a menos inflada)? Decidir pela medição depois da F8.3.
- **IA para "endireitar" a foto (F8.6):** modelo de profundidade monocular (peso, e se roda no
  `cv2.dnn` — D7) contra o SAM já baixado separando tampo de parede lateral. Só depois da F8.3.

## 2. Roadmap herdado da v1 (o que sobrou)

- **Peça clara/metálica no papel branco:** a v1 apontava uma base escura como saída; a F6 pode
  resolver sem trocar a base impressa. Decidir depois da medição da F6.
- **Variantes de segmentação do traço** (linha central da faixa, traço aberto): esperam mais
  scans de traço — hoje só o thermpro tem. Uma variante só entra medida contra o
  `segment_trace` atual. Os pares foto + scan que a F6 pede (F6.2) servem às duas.

## 3. Progressão

Rastreador vivo: marque `[x]` ao concluir cada item **no mesmo commit** que o conclui, e
atualize "Próximo passo". F0–F5 e F7 estão em [historico.md](historico.md).

**Próximo passo:** F8.2 — medidas de paquímetro do thermpro e de 2–3 amostras (trabalho físico
do usuário) e os campos de medida no projeto; com elas, a F8.3. Em paralelo: o bug de simetria
+ giro manual (achado na F8.1) e mais pares foto + scan do traço (F6.2).

### F6 — Segmentação por IA

- [x] F6.1 Prova de viabilidade: `cv2.dnn` vs `onnxruntime` → decidir D7
- [ ] F6.2 Mais pares foto + scan do traço como referência de medição
- [x] F6.3 `segment_ai.py` (cliques + refino clássico) no seletor de método
- [ ] F6.4 Medição contra a segmentação clássica; decidir se vira padrão

### F8 — Medidas e perspectiva

- [x] F8.1 Aprendizados do thermpro viram padrão: métrica **corte máximo** (mm, ponto mais
  fundo da segmentação crua — antes de simetria e suavização — fora do pocket) com aviso; o
  `photo_tight` com `mask_smooth_keep_bumps` (conferido em `test_presets_real`); instruções do
  MCP mandam o agente perguntar antes (simétrica? em que eixo? medidas de paquímetro?) e
  conferir os dois lados na foto crua com simetria ligada; o manual diz que a paralaxe deixa
  o contorno **maior** (hoje diz "menor", contra a física e o aviso `photo_tilted`)
- [ ] F8.2 Medidas da peça como parâmetros opcionais do projeto (largura, comprimento, altura,
  altura da seção mais larga, raio): grupo *Measurements* no app, campos no MCP e na CLI; medidas
  de paquímetro do thermpro e de 2–3 amostras como referência (trabalho físico do usuário)
- [ ] F8.3 Pose da câmera (altura e ponto sob ela) a partir da base + EXIF, no resumo e no
  aviso; estágio `parallax`: encolhe a silhueta em direção ao ponto sob a câmera por
  (H − z)/H, antes da simetria; com a largura medida, resolve o `z` pela foto
- [ ] F8.4 Métrica pocket − medidas; medir F8.3 contra as medidas e decidir o padrão
- [ ] F8.5 Raios iguais: agrupar arcos de raio parecido num raio único (ou o raio medido)
- [ ] F8.6 Pesquisa: IA para endireitar a foto (profundidade monocular ou SAM tampo/parede)
- [x] Bug achado na F8.1: simetria + giro manual cortam a peça (thermpro, simetria vertical:
  2° de giro → *Contains* 0,9927 e corte de 1,7 mm; sem simetria, 0,12 mm). A simetria das
  Béziers no `fit` espelha no eixo do quadro girado; a da máscara, no original. Corrigido: o
  eixo das Béziers e o do editor giram com a peça
