# Plano da v2 — o que falta

Só o trabalho por fazer e as decisões em aberto. O que vale hoje está em
[design.md](design.md); ao fechar um item, o que ele decidiu vai para lá e sai daqui.
**Como retomar:** [AGENTS.md](../AGENTS.md), [design.md](design.md), este plano e
`git log --oneline`.

## Rumo

A IA é o método (decisão do usuário, 2026-12-14); quem opera no dia a dia é o agente pelo MCP,
então atrito do agente com as ferramentas é defeito. O critério de qualquer mudança é **acertar
as medidas reais** no banco (`bench/parts.json`, hoje 9 de 9 sem cliques), não medir melhor
contra a própria segmentação.

**Por que medidas:** a foto engana. Medido no thermpro: a câmera fica a ~185 mm do papel, e uma
borda a 10 mm de altura aparece 1,6–2,3 mm para fora (mais no lado longe do ponto sob a
câmera) — uma peça simétrica sai com raios diferentes. Para peça **fabricada** (simétrica,
raios iguais), a borda da foto é pista, a medida de paquímetro é a verdade.

## Próximo passo

**F8.2 — medidas da peça.** Campos opcionais no projeto (largura, comprimento, altura, altura da
seção mais larga, raio): grupo *Measurements* no painel (sai sozinho no app, na CLI e no esquema
do `ptoo_run`); o resumo do MCP mostra pocket − medida. O usuário mede com paquímetro o thermpro
e 2–3 amostras; essas medidas entram no banco como faixas. Pedido ao usuário: fotos **sem
recortar** (a focal do EXIF só vale na foto inteira).

## Depois

- [ ] **F8.3** Pose da câmera (altura e ponto sob ela) pela base + EXIF, no resumo e no aviso;
  estágio `parallax` entre `segment` e `mask` (antes da simetria: o inflado é assimétrico):
  encolhe a silhueta para o ponto sob a câmera por (H − z)/H; com a largura medida, resolve `z`.
- [ ] **F8.4** Medir a F8.3 contra as medidas; decidir o padrão.
- [ ] **F8.5** Raios iguais: agrupar arcos de raio parecido num raio único (ou o medido).
- [ ] **F8.6** Pesquisa: IA para endireitar a foto (profundidade monocular ou SAM tampo/parede),
  só depois da F8.3.
- [ ] **F6.2** Mais pares foto + scan do traço como referência (hoje só o thermpro); servem
  também para variantes da segmentação do traço (linha central, traço aberto).

## Decisões em aberto

- **Fotos recortadas** (trena, zoerax, one_blade): a focal do EXIF não vale. Avisar e usar o
  chute (`f ≈ 1,2·lado`), ou estimar a focal pela homografia quando há inclinação?
- **Altura da seção mais larga:** número (`widest_z_mm`) ou escolha (rente / meio / topo)? Com a
  largura medida, a foto pode resolver.
- **Simetria:** média das metades (hoje) ou a metade mais perto do ponto sob a câmera (a menos
  inflada)? Decidir medindo depois da F8.3.
- **`samples/`:** os projetos guardam as 14 receitas do golden (várias na foto clássica).
  Passar a guardar o melhor resultado da IA quando as medidas da F8.2 chegarem?
