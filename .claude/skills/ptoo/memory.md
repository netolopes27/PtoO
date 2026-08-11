# ptoo memory — manter < 100 linhas. Regras de atualização: SKILL.md §Depois do laço.
# Gate/ranking/rampas: SKILL.md (fonte única). Sintoma → flag: docs/manual.md §6.

## start = melhor aposta p/ objeto NOVO (derivado do runs.tsv via scripts/derive_start.py, n=17
## vencedores; recalcular a cada update)
SEMPRE:      --shadow remove --min-dist 2 --smooth-mm 2.5 --pocket-eps 0 --mask-smooth-mm 2
CONDICIONAL: --symmetry vertical|horizontal — SÓ com eixo de espelho claro; NUNCA em peça
             assimétrica; com sombra vazando, a simetria UNE o vazamento p/ os dois lados (piora)
CONDICIONAL: --mask-smooth-keep-bumps — quando o CLI avisar "removeu uma saliência convexa"
             (feature real, ex.: gancho da trena)
CONDICIONAL: --shadow texture — corpo CINZA-NEUTRO (sem croma) COM sombra projetada; SEM sombra
             projetada use ↑--val-frac ~0.68 (val-frac alto + sombra projetada VAZA)
CONDICIONAL: peça RETILÍNEA (placa) → começar a rampa min-dist NO DEFAULT 10 (v0.10; ver heurísticas)
CONDICIONAL: --traced — SÓ se o usuário tiver o scan do contorno a caneta, que passa a ser o --in
             (v0.19/v0.22; SKILL.md §Modo traço). Nele: --level auto implícito, --humble vetado,
             --shadow/--val-frac INERTES (a CLI avisa), --trace-smooth-mm 0.5 default; as 3 rampas
             seguem iguais
## cache último-bom (≤5 linhas; 1 linha por objeto; evicta a mais antiga; histórico COMPLETO
## por-passe fica no runs.tsv — nada morre na evicção)
<!-- formato: - ~WxH mm | <params> | contém=… clearance=… | nota curta -->
- ~70.38x73.08 mm | --in <scan> --traced --min-dist 4 --smooth-mm 2.5 --pocket-eps 0 --mask-smooth-mm 2 --symmetry vertical | contém=1.0000 clearance=+0.01/+0.16 | thermpro no TRAÇO (v0.22: entrada única, fundo = a própria tinta por construção; obj = caneta, ~+1,3 mm/lado). rot +0.80, 50 pins + 45 trechos fixos, 58 Béziers. Rampa md é platô (2/4/8/10) e aqui inerte (45 trechos fixos). Modo FOTO da mesma peça: --shadow remove --min-dist 0.6, contém=0.9999 c/ 21 pins + 20 trechos fixos
- ~77.62x140.07 mm | --val-frac 0.75 --shadow remove --min-dist 2 --smooth-mm 2.5 --pocket-eps 0 --mask-smooth-mm 2 --mask-smooth-keep-bumps | contém=0.9992 clearance=-/+ | zoerax (alicate); ajuste fino intenso refinado (rot -1.9, 18 pins, 16 trechos fixos); contém 0.9992 definitivo; 66 Béziers
- ~90.53x58.98 mm | --shadow remove --min-dist 10 --smooth-mm 2.5 --pocket-eps 0 --mask-smooth-mm 2 --mask-smooth-keep-bumps --corner-radius 3 | contém=1.0000 clearance=+0.00/+0.00 | Raspberry Pi 2B; GENÉRICO; 34 pins + 34 TRECHOS FIXOS = contorno 100% fixo (sem amarelo); rampas sem efeito; 34 Béziers; firme 94%. HISTÓRICO: rodou com --in2 (removido na v0.22) — era ele que recuperava os conectores de metal claro. Se refizer, use --traced
- ~123.00x78.00 mm | --shadow remove --smooth-mm 2.5 --pocket-eps 0 --mask-smooth-mm 2 --val-frac 0.68 --shape rect --corner-radius 7 | contém=1.0000 clearance=+0.10/+0.52 | case_usb; modelo rect DECLARADO; infl 0 (raio real = 7); contorno perfeito de 8 Beziers
- ~159.62x34.75 mm | --shadow remove --min-dist 2 --smooth-mm 2.0 --pocket-eps 0 --mask-smooth-mm 2 --mask-smooth-keep-bumps | contém=0.9156 clearance=- | one_blade; ajuste manual extenso rot +1.70 · 35 pins · 35 trechos fixos; contém caiu p/ 0.9156 definitivo; 35 Béziers

## heurísticas (fatos medidos ALÉM do manual §6; não duplicar manual nem SKILL)
- A rampa min-dist fecha onde a FORMA manda: orgânico/cantos arredondados fecha baixo (~1–1.5);
  PLACA retangular fecha alto (7.5–10; com primitivas v0.10 o default 10 já cola). Se o 1º passe
  JÁ cruza o gate, SUBA min-dist (menos nós). Ela tem PLATÔS LARGOS (thermpro no traço: 2/4/8/10
  todos 0.9998, só o nº de nós muda) — DOBRE o valor por passo e cheque nós antes de gastar passe.
- v0.10 primitivas (--line-tol/--arc-tol 0.3, LIGADO por default): aresta reta vira RETA exata e
  canto vira ARCO → min-dist rege só trechos LIVRES. Facetou curva gentil ou perdeu aresta →
  --line-tol ↓0.2 (conservador) / ↑0.5 (agressivo). --line-tol 0 = legado puro (A/B barato).
- v0.7: contém mede contra a silhueta PRÉ-mask-smooth, tolerância 0.3 mm (sessões < v0.7 NÃO
  comparam). WARNING "removeu saliência convexa" → --mask-smooth-keep-bumps, NÃO mexa nas rampas
  (não é densidade). Espigões finos (recuo ≥0.3, boca ≤3 mm) já são preservados.
- --mask-smooth-mm ~1.5–2 p/ borda PRETA ondulada: age na FONTE, ortogonal ao contém — NÃO é rampa. v0.8: no --shadow texture o watershed expulsa a UMBRA (resíduo ~0.5–1.5 mm) — ver no zoom.
- SOMBRA DURA (sol), METAL CLARO ≈ papel e PEÇA CREME ≈ papel: na FOTO, sem saída desde a v0.22
  (o --in2 e o faint-metal saíram juntos — o predicado admitia a sombra e só a fusão a removia).
  Caminho único hoje: --traced. CONFERIR NO ZOOM se conectores/metal ficaram DENTRO do contorno —
  baía na máscara NÃO derruba o contém (ele mede contra a própria máscara); só o zoom pega.
- Vermelho vaza p/ o fundo (modo foto) = limite de segmentação, sem flag → propor --traced e
  anotar p/ o --debug.
- v0.13 --shape rect (peça DECLARADA retângulo via --describe): `infl` > 0 com o raio declarado
  = raio real MENOR → desça --corner-radius até infl≈0 (o raio real "se mede" pela inflação:
  case_usb r=3→infl>0, r=7→infl 0). O modelo cruza o gate POR CONSTRUÇÃO mas pode sair FOLGADO:
  saliência real fora do retângulo (soquete do TC1) entorta o minAreaRect (~2°) → folga
  +2.8/+2.1 vs +0.14 do genérico — SEMPRE compare a folga com o melhor passe genérico antes de
  declarar o modelo vencedor (exceção explícita à regra "menos nós vence"). O modelo NÃO conserta
  segmentação ruim (foto única c/ sombra dura → vão > teto → FALLBACK correto): a máscara precisa
  da MESMA qualidade do genérico.
- PLACA (PCB) com CONECTORES SALIENTES (metal claro que sai do retângulo, ex.: Raspberry Pi):
  caminho GENÉRICO, NÃO --shape rect (o retângulo excluiria ou torceria p/ os conectores, como o
  soquete do TC1). Metal ≈ papel só se recupera com --traced; --mask-smooth-mm come CADA bump de conector
  (WARNING "saliência convexa") → --mask-smooth-keep-bumps é OBRIGATÓRIO. min-dist 10
  fecha SEM pins (Pi: 0.9999 folga +0.07); COM pins o ótimo da rampa depende da DENSIDADE de pins:
  17 pins → md10 arqueia p/ dentro (folga X NEG 0.9995), ótimo ~5 (5→0.9998; 2.5→0.9996); 9 pins →
  md10 NÃO arqueia (folga +0.31, 0.9999, 48 Bez) e VENCE (menos nós). Menos pins = corda mais livre
  = tolera min-dist maior. --corner-radius R só cantos REAIS.
- v0.18 SEGMENTOS FIXOS (hierarquia magenta/amarelo): no --edit, trecho com as DUAS pontas
  pinned = FIXO (magenta), salvo LITERAL no sidecar (geometria + reta/curva) e reaplicado
  intocado em todo passe; o resto (amarelo) é do algoritmo. Duplo-clique num nó alterna
  fixo↔calculado sem movê-lo (fixa no lugar / solta p/ recalcular). Consequência p/ o calibrador:
  onde há trecho fixo, --min-dist/--smooth-mm/--pocket-eps NÃO mudam nada — o campo de trabalho
  é só o amarelo. Status/stdout mostram `N pins · M trechos fixos`. WARNING "segmento fixo NÃO
  costurado" (detecção mudou > 15 mm entre passes) → NÃO compensar por param; refazer o trecho
  no --edit. Nunca re-rodar sem --edit após um edit com trechos fixos: o amarelo é recomputado
  e sobrescreve a curva finalizada.
- v0.19/v0.22 TRAÇO SOBERANO (--in <scan> --traced): fonte trocada, não medição refinada — mata
  paralaxe de peça alta e sombra de contato. O `contém` mede contra o PRÓPRIO traço, então borda
  trêmula passa no gate 0.9999: só o ZOOM pega → --trace-smooth-mm (0.5 default; 0.8–1.5 se
  trêmulo, >1 mm não compra tremida e custa envelope; 0 = tinta crua). Trecho LARGO sem traço não
  tem conserto por param (pins no --edit ou retrace). Caneta risca por FORA: obj sai ~+1,3 mm/lado
  — é folga, não erro. Platôs da rampa min-dist = os MESMOS da foto; reuse o cache do modo foto
  p/ o start. Passe `--out images/<name>.svg` explícito p/ o entregável não herdar o `_traced`.
- v0.22 O REGISTRO ACABOU (e com ele a armadilha do giro 180°): entrada única nos dois modos, o
  fundo do overview/GUI é a própria imagem que gerou a geometria. Não há mais como o fundo sair
  invertido, e não existem `--trace-align`/`peça dentro do traço`/`--in2` p/ diagnosticar. Fato
  que SOBREVIVE da v0.20: o **pan_mm é INERTE** (SVG byte-idêntico com pan 0/0.5/3.0 — silhueta,
  referência do gate e bbox transladam juntas). Não gaste passe em Pan nem confie no "pan
  aplicado"; o **rot**, esse sim, mexe (thermpro: aperta a folga +0.77→+0.09).
- v0.12 CONTORNO HUMILDE: CLI avisou "só NN% da borda tem apoio visual" → já ativou (cordas entre
  trechos firmes; métrica `firme NN%`). Conferir os trechos LARANJA no overlay ANTES das rampas —
  o défice não é densidade, é borda incerta; acabamento pontual no --edit. Halo localizado com
  borda boa no resto → --humble on. Peça LISA de borda curva sem contraste: a corda pode raspar
  bojo real (a guarda de textura não vê) → ver no zoom.
