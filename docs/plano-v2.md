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

**F8.7 — a escala da foto (em andamento).** Feito (ver o
[design](design.md#câmera-e-base-impressa-f83)): a folha A4 dá a escala da impressora e o
anel-guia a escala do miolo (`base_refs`). O medidor de raios (paquímetro 93,10 × ~25,4 na
ponta 7|8) ficou assim, silhueta da IA: 93,37 sem paralaxe, 92,75 com a altura de 2 mm — a
verdade entre os dois, a −0,35 mm da paralaxe. Abertos:

- [ ] **A escala da folha:** a borda do A4 que levanta parece mais para fora e puxa a escala da
  impressora para baixo (−0,52 % no lado de 210, só numa foto). Conferir com o paquímetro no
  vão da base (`base_span_mm`) dessa mesma folha: se ele der −0,3 %, a folha só vale no lado
  de 297 (ou com o vão medido).
- [ ] **A forma do medidor:** contra o STL sobra ±0,26 mm (95 %) longe das pontas, com
  padrão (entalhes "fundos e estreitos" de 9 a 12). Separar impressão × imagem com a peça
  girada 90° e 180° na mesma folha: o que gira junto é da peça.
- [ ] **Pontas de dente:** a borda da IA arredonda os dentes do medidor (3 pontas a 0,33–0,35
  mm fora do pocket; o banco marca como falha conhecida).

Hoje, com a medida total da peça, o pocket fica certo sem pontos de altura (a medida manda);
os pontos servem para uma peça sem medida, e aí valem o quanto a escala vale.

## Depois

- [ ] **F8.5** Raios iguais: agrupar arcos de raio parecido num raio único (ou o medido).
- [ ] **F8.6** Pesquisa: IA para endireitar a foto (profundidade monocular ou SAM tampo/parede),
  só depois da F8.3.
- [ ] **F6.2** Mais pares foto + scan do traço como referência (hoje só o thermpro); servem
  também para variantes da segmentação do traço (linha central, traço aberto).

Ideias da pesquisa de fotogrametria (2026-12-17; fontes: OpenCV *Calibration with ArUco and
ChArUco*, modelo de Brown, Criminisi *Single View Metrology*):

- [ ] **F8.8** Calibrar a câmera do usuário uma vez: várias fotos de um tabuleiro **ChArUco**
  (os cantos do xadrez são mais precisos que os dos marcadores; aceita vista parcial) em
  ângulos e distâncias diferentes → focal, ponto principal e k1/k2 (Brown) guardados por
  câmera. Ataca o suspeito da F8.7 (a distorção que a moldura não mede no centro) e tira o
  EXIF e o chute `1,2 · lado` das fotos recortadas. Cuidado: o autofoco muda a focal entre
  fotos; fotografar a peça na mesma distância de foco da calibração (ou travar o foco).
- [ ] **F8.9** Focal × altura perto do nadir: com a câmera calibrada (F8.8) deixa de ser
  problema; sem ela, uma segunda foto inclinada da mesma base separa as duas.
- [ ] **F8.10** Alturas por duas fotos (estéreo): duas fotos da peça de pontos diferentes, as
  duas retificadas pela base, dão a altura de cada trecho da borda pelo deslocamento entre
  elas (paralaxe estéreo) — os pontos de altura (F8.4) sairiam sozinhos, inclusive em alturas
  misturadas (os conectores do Pi). Depende da F8.8 para a precisão.

## Decisões em aberto

- **Fotos recortadas** (trena, zoerax, one_blade, `pi_down`, HD): a focal do EXIF não vale, e perto
  do nadir a homografia não a estima. Com a medida, o s da paralaxe não depende da focal (só o z
  informado); com `widest_z_mm`, depende do chute (`f ≈ 1,2·lado`) — hoje a mensagem avisa.
  Basta, ou recusar o `widest_z_mm` sem EXIF?
- **Simetria:** média das metades (hoje) ou a metade mais perto do ponto sob a câmera (a menos
  inflada)? Decidir medindo depois da F8.3.
- **`samples/`:** os projetos guardam as 10 receitas do golden (várias na foto clássica).
  Passar a guardar o melhor resultado da IA quando a F8.2 fechar (o Pi primeiro)?
