# Plano da v2 — o que falta

Só o trabalho por fazer e as decisões em aberto. O que vale hoje está em
[design.md](design.md); ao fechar um item, o que ele decidiu vai para lá e sai daqui.
**Como retomar:** [AGENTS.md](../AGENTS.md), [design.md](design.md), este plano e
`git log --oneline`.

## Rumo

A IA é o método (decisão do usuário, 2026-12-14); quem opera no dia a dia é o agente pelo MCP,
então atrito do agente com as ferramentas é defeito. O critério de qualquer mudança é **acertar
as medidas reais** no banco (`bench/parts.json`, hoje 10 de 10 sem cliques; o HD com
`shape=rect`), não medir melhor
contra a própria segmentação.

**Por que medidas:** a foto engana. Medido no thermpro: a câmera fica a ~185 mm do papel, e uma
borda a 10 mm de altura aparece 1,6–2,3 mm para fora (mais no lado longe do ponto sob a
câmera) — uma peça simétrica sai com raios diferentes. Para peça **fabricada** (simétrica,
raios iguais), a borda da foto é pista; a verdade é o desenho ou a medida.

**Peça de referência: a placa do Raspberry Pi 3 B** (`samples/pi_up.jpg`, `pi_down.jpg`), pelo
desenho mecânico oficial (RP-008335-DS-1, `pip.raspberrypi.com`). É a única amostra com todas as
medidas documentadas, inclusive as alturas, que a paralaxe pede. Do desenho (mm; x ao longo dos
85, y ao longo dos 56, origem no canto dos furos):

| O quê | Medida |
|---|---|
| placa | 85 × 56, raio dos cantos 3,0 |
| furos de fixação | 4× M2.5 (2,75 ± 0,05), 58 × 49 entre centros, a 3,5 das bordas |
| borda de 85 (lado dos furos 3,5): micro USB, HDMI, áudio | centros em x = 10,6, 32, 53,5 |
| borda de 56 (lado oposto aos furos 3,5): 2× USB, Ethernet | centros em y = 47, 29, 10,25; passam da borda da placa (balanço sem cota no desenho) |
| GPIO | centro em x = 32,5, a 3,5 da borda oposta |
| alturas (Z, acima da placa) | USB 16,0 (×2), Ethernet 13,5, GPIO 8,5, HDMI 6,5, áudio 6, 5,5 (×2) |

As alturas fazem dele o teste da paralaxe: o topo dos USB (16 mm) é o que a foto mais empurra
para fora, e o desenho diz onde a peça está de verdade. O banco já usa a placa (`rrect`) e as
pontas dos conectores lidas na foto.

## Próximo passo

**F8.3 — paralaxe.** Pose da câmera (altura e ponto sob ela) pela base + EXIF, no resumo e no
aviso; estágio `parallax` entre `segment` e `mask` (antes da simetria: o inflado é
assimétrico): encolhe a silhueta para o ponto sob a câmera por (H − z)/H; com a largura medida,
resolve `z`. Medida contra o Pi: placa (85 × 56), pontas e alturas dos conectores
(`z_board_mm` no banco). O HD de 2,5" (SFF-8201) dá a escala direto: os 4 furos M3 ficam na
face de cima (o HD está de costas) e saem 1,2–1,7 % (ao longo, 77,5–77,9 contra 76,6) e
1,4–1,6 % (na largura, 62,6–62,7 contra 61,72) mais espaçados na foto — a ampliação da paralaxe
na altura do HD (centros pelo `snap` dos furos); o pocket (IA + `shape=rect`) passa a norma em
+0,10 a +0,92 mm por lado (com o nível; +0,14 sem). Falta a espessura do HD (7 ou 9,5 mm)
para fechar a conta. **Pedido ao usuário:** uma foto nova do Pi, **inteira** — as duas de
`samples/` foram recortadas (EXIF 12000 × 5400; arquivos 5608 × 3960 e 5064 × 3552) e a focal do
EXIF só vale na foto sem recorte.

A F8.2 (medidas da peça, pocket − medida) fechou: ver o [design](design.md#métricas). Com a
placa do desenho como medida, o pocket dos projetos do Pi passa a placa por 5,0 × 3,0 mm
(`pi_up`) e 5,7 × 2,8 mm (`pi_down`), os dois pela IA com nível — o que sai da placa (USB, Ethernet, microSD) mais a
paralaxe, que a F8.3 tem de separar.

## Depois

- [ ] **F8.4** Medir a F8.3 contra o desenho do Pi (placa, pontas e alturas dos conectores);
  decidir o padrão.
- [ ] **F8.5** Raios iguais: agrupar arcos de raio parecido num raio único (ou o medido).
- [ ] **F8.6** Pesquisa: IA para endireitar a foto (profundidade monocular ou SAM tampo/parede),
  só depois da F8.3.
- [ ] **F6.2** Mais pares foto + scan do traço como referência (hoje só o thermpro); servem
  também para variantes da segmentação do traço (linha central, traço aberto).

## Decisões em aberto

- **Fotos recortadas** (trena, zoerax, one_blade e as duas do Pi): a focal do EXIF não vale. Avisar e usar o
  chute (`f ≈ 1,2·lado`), ou estimar a focal pela homografia quando há inclinação?
- **Altura da seção mais larga:** número (`widest_z_mm`) ou escolha (rente / meio / topo)? Com a
  largura medida, a foto pode resolver. (A F8.2 guardou só `part_height_mm`.)
- **Simetria:** média das metades (hoje) ou a metade mais perto do ponto sob a câmera (a menos
  inflada)? Decidir medindo depois da F8.3.
- **`samples/`:** os projetos guardam as 14 receitas do golden (várias na foto clássica).
  Passar a guardar o melhor resultado da IA quando a F8.2 fechar (o Pi primeiro)?
