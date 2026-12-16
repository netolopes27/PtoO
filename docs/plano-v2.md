# Plano da v2 — o que falta

Só o trabalho por fazer e as decisões em aberto. O que vale hoje está em
[design.md](design.md); ao fechar um item, o que ele decidiu vai para lá e sai daqui.
**Como retomar:** [AGENTS.md](../AGENTS.md), [design.md](design.md), este plano e
`git log --oneline`.

## Rumo

A IA é o método (decisão do usuário, 2026-12-14); quem opera no dia a dia é o agente pelo MCP,
então atrito do agente com as ferramentas é defeito. O critério de qualquer mudança é **acertar
as medidas reais** no banco (`bench/parts.json`, hoje 9 de 9 sem cliques; o HD com
`shape=rect`), não medir melhor
contra a própria segmentação.

**Por que medidas:** a foto engana. Medido no thermpro: a câmera fica a ~185 mm do papel, e uma
borda a 10 mm de altura aparece 1,6–2,3 mm para fora (mais no lado longe do ponto sob a
câmera) — uma peça simétrica sai com raios diferentes. Para peça **fabricada** (simétrica,
raios iguais), a borda da foto é pista; a verdade é o desenho ou a medida.

**Peça de referência: a placa do Raspberry Pi 2 B** (`samples/pi.jpg`, `pi_down.jpg`), pelo
desenho mecânico oficial do Pi 3 B, a mesma placa (RP-008335-DS-1, `pip.raspberrypi.com`). É a única amostra com todas as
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

**F8.4 — medir a paralaxe contra o desenho do Pi.** A F8.3 fechou (ver o
[design](design.md#câmera-e-base-impressa-f83)): pose da câmera pela base + EXIF, escala da
base impressa (`base_span_mm`), folga do pocket (`clearance_mm`, 0,2 mm por lado) e o estágio
`parallax` (z pela medida total da peça, ou `widest_z_mm`). No multímetro o pocket foi de
medida +2,9/+2,6 para +0,5/+0,8 mm (z = 11,9 mm). A F9.4 (borda da IA ao meio-contraste, ver
o [design](design.md#segmentação-por-ia)) fechou: banco 10 de 10, com o medidor de raios.
Ela deixou o multímetro mais folgado (+0,88/+1,45): a parede lateral vista em perspectiva entra
na borda e a escala única da paralaxe não a tira — mais um caso para a F8.4.

O que falta é a peça de **alturas misturadas**: o Pi (placa a ~3 mm, USB a ~19 mm) não cabe numa
escala só — a correção pela seção mais alta cortaria a placa. Caminho provável: corrigir por
trecho da borda, com o z de cada um (as pontas no banco já têm `z_board_mm`), ou aceitar a
escala da seção mais baixa. Medições e contas em `scratch/f83/`.

## Depois

- [ ] **F8.5** Raios iguais: agrupar arcos de raio parecido num raio único (ou o medido).
- [ ] **F8.6** Pesquisa: IA para endireitar a foto (profundidade monocular ou SAM tampo/parede),
  só depois da F8.3.
- [ ] **F6.2** Mais pares foto + scan do traço como referência (hoje só o thermpro); servem
  também para variantes da segmentação do traço (linha central, traço aberto).

## Decisões em aberto

- **Fotos recortadas** (trena, zoerax, one_blade, `pi_down`, HD): a focal do EXIF não vale, e perto
  do nadir a homografia não a estima. Com a medida, o s da paralaxe não depende da focal (só o z
  informado); com `widest_z_mm`, depende do chute (`f ≈ 1,2·lado`) — hoje a mensagem avisa.
  Basta, ou recusar o `widest_z_mm` sem EXIF?
- **Simetria:** média das metades (hoje) ou a metade mais perto do ponto sob a câmera (a menos
  inflada)? Decidir medindo depois da F8.3.
- **`samples/`:** os projetos guardam as 10 receitas do golden (várias na foto clássica).
  Passar a guardar o melhor resultado da IA quando a F8.2 fechar (o Pi primeiro)?
