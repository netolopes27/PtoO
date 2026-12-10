---
name: ptoo
description: >-
  Calibra iterativamente a CLI photo_to_outline.py deste repo a partir de uma imagem, mirando um
  POCKET de encaixe justo. Use quando o usuário rodar /ptoo <imagem.jpg> --pass N [--debug]
  [--describe "texto"] [--traced], pedir para "gerar/calibrar o contorno/SVG/pocket a
  partir de uma foto (ou de um traço a caneta escaneado)", ou ajustar os parâmetros do
  photo-to-outline. Roda a CLI, inspeciona o contorno com zoom sobre a imagem, recalibra os
  parâmetros em até N tentativas e mantém uma memória pequena; --describe converte o que o usuário
  SABE da peça (forma, raio de canto, medidas) em priors de geometria; --traced declara que a
  imagem é o SCAN do contorno a caneta, não a foto do objeto (sem paralaxe, sem sombra).
---

# Skill /ptoo — calibrador iterativo do photo_to_outline

Automatiza o laço "rodar → olhar o overlay → ajustar flag → repetir" da CLI
`photo_to_outline.py`, mirando um **pocket que contém a peça**.

**Gate rígido:** só pare com `contém` ≥ **0.9999** e nenhum leak/come visível — **nunca** por
"aceitável" abaixo disso (erro do passado). A folga real vem do `--clearance` a jusante. O limite
de tentativas é `--pass N` (teto rígido).

**Ranking ("melhor") — vale em toda comparação entre passes:**
1. cruza o gate (contém ≥ 0.9999) vence quem não cruza;
2. entre os que cruzam: **MENOS nós** (Béziers) — i.e., o **MAIOR** valor de rampa que ainda cruza;
3. entre os que não cruzam: maior `contém`;
4. empate: menor `max(clearance_x, clearance_y)` (levemente negativo é OK — é o flush).

## Rampas adaptativas — definição única (o resto do arquivo e a memory referenciam esta seção)

Três rampas, em ordem. Em cada uma, a partir do valor do cache/start:
1. Rode e anote (contém, nós) → é o **melhor atual**.
2. Direção padrão **↓** (baixar o parâmetro → tipicamente sobe contém). Dê um passo; **melhorou**
   (pelo ranking) → continue na mesma direção; **não melhorou** → inverta p/ **↑** a partir do start.
3. Não melhorou também na invertida → **volte ao melhor** encontrado; rampa esgotou → próxima.
4. Pare também ao atingir piso/teto.

| # | rampa | piso | teto | nota |
|---|---|---|---|---|
| 1ª | `--min-dist` | 1 | ~10 | Alavanca principal. Contra-intuitivo: GRANDE = âncoras esparsas → Béziers longos arqueiam p/ dentro → contém MENOR. v0.10: em peça **RETILÍNEA** comece **no default 10** (retas não arqueiam); em peça orgânica comece no cache/start e desça |
| 2ª | `--smooth-mm` | ~2 | ~10 | Baixar aproxima o piso da peça crua e sobe contém; subir tira serrilhado; abaixo de ~2 reintroduz serrilha |
| 3ª | `--pocket-eps` | 0 | 0.5 | Efeito pequeno (~+0.0001–0.0003/degrau); degraus típicos 0.5, 0.3, 0.1, 0 |

Se esgotarem **todas** sem cruzar o gate, entregue o melhor resultado e reporte explicitamente o
que faltou. NÃO existe `--max-nodes`: a quantidade de nós emerge do espaçamento.

Com `--traced` as três rampas seguem valendo **iguais** (o gate passa a medir contra a máscara do
traço); a **tremida** da borda é assunto do `--trace-smooth-mm`, não de rampa — §Modo traço.

**Conheça TODOS os flags:** antes de calibrar, leia o [manual de parâmetros](../../../docs/manual.md)
(`docs/manual.md`) — a tabela **sintoma → flag** do §6 é a referência de diagnóstico desta skill
(não duplicada aqui), junto com as heurísticas da [memory.md](memory.md).

## Invocação

`/ptoo <imagem.jpg> --pass N [--debug] [--describe "texto"] [--traced]`

- `<imagem>`: 1º argumento — a **foto** do objeto ou, com `--traced`, o **scan** do traço. Se for
  nome simples, resolva em **`images/`** (`<repo>/images/<imagem>`) — é onde as imagens dos itens
  moram; só `thermpro.jpg`/`thermpro_traced.jpg` (amostras/fixtures) ficam na raiz, então use o
  caminho da raiz para elas. Se o usuário passar um caminho explícito, respeite-o.
- `--pass N`: máximo de tentativas de calibração (default 3 se omitido).
- `--debug`: ativa o modo crítico (ver seção própria) **além** de calibrar.
- `--describe "texto"`: descrição em **linguagem natural** do que o usuário SABE da peça
  (forma, medidas de paquímetro, material) — ver §Análise da descrição.
- `--traced`: a imagem do 1º argumento é o **scan da base com a peça contornada a caneta**, não a
  foto do objeto — repassado direto à CLI. **Não existe foto neste modo** (é uma imagem só);
  convenção de nome do scan: `images/<name>_traced.jpg`. Ver §Modo traço.

**Sempre** use o Python do venv: `.venv/Scripts/python`. Trabalhe a partir da raiz do repo.

## Análise da descrição (`--describe`) — ANTES do laço

O texto do usuário é conhecimento MEDIDO — vale mais que a estatística da segmentação. Analise-o
**antes do 1º passe** e converta em priors estruturados (v0.13 da CLI); diga ao usuário o que
entendeu e quais flags vai usar ("entendi X → vou usar Y"):

| Informação descrita | Ação |
|---|---|
| classe da forma ("é um retângulo…") | `--shape rect`; trate como `shape=retilinea` (start min-dist 10 e coluna do runs.tsv) |
| raio de canto medido ("cantos de 5 mm") | `--corner-radius 5` — a medida do usuário VENCE o raio estatístico |
| dimensões W×H medidas | NÃO viram flag; valide a cada passe: `obj` do stdout vs descrito (desvio > ±0.5 mm → alertar paralaxe/segmentação). Com `--traced`, ~+1,3 mm por lado é a **caneta**, não erro (§Modo traço) |
| simetria declarada / eixo de espelho | `--symmetry vertical\|horizontal` desde o 1º passe |
| features ("gancho", "aba lateral", assimetria) | `--mask-smooth-keep-bumps`; feature assimétrica VETA `--symmetry` |
| material/cor ("cinza-neutro", "metal claro", "creme") | atalhos da memory: `--shadow texture`, ↑`--val-frac`. Metal claro/creme ≈ papel é limite da FOTO → **proponha o `--traced`** (§Modo traço) |
| **altura/espessura** ("tem 3 cm de altura", "é um bloco") | paralaxe: nenhuma flag corrige na foto. Sem scan, calibre normal e **proponha o `--traced`** no relatório final (§Modo traço) |

Com `--shape` ativo, o contorno é **construído** (8 Béziers exatos), não detectado: as rampas de
`--min-dist` **não regem** o resultado — calibre só a **segmentação** (`--shadow`, `--val-frac`,
`--mask-smooth-mm`…) e pule a 1ª rampa. Valide a cada passe a chave `shape … r=… infl +…` das
métricas: `infl` > 0 com raio declarado = raio real menor (desça `--corner-radius` até infl≈0);
`shape FALLBACK` = o modelo não bateu (a CLI avisou por quê) → reporte e siga o caminho genérico
normal. Gate **inalterado**; no ranking, uma **exceção**: o modelo cruza o gate por construção e
tem poucos nós — antes de declará-lo vencedor, compare a **folga** com o melhor passe genérico
(peça com saliência real fora da forma declarada fecha bem mais justa no genérico; ver
memory.md v0.13).

## Modo traço (`--traced`, v0.19/v0.22) — quando a foto não é fonte boa o bastante

Troca a **fonte** da geometria em vez de refinar a medição: o usuário apoia a peça na base,
**contorna a caneta**, retira a peça e **escaneia a folha inteira**. Um scan é ortográfico e sem
sombra — mata a **paralaxe** da peça alta e a **sombra de contato**, os dois limites que nenhuma
flag resolvia. Mecanismo em [design.md](../../../docs/design.md) §Pipeline 2b; flags no
[manual](../../../docs/manual.md).

**É uma imagem só, e ela é o scan** (v0.22): não existe foto no fluxo, então o fundo do overview e
do `--edit` é a própria tinta — sem registro, sem risco de fundo invertido. O que muda é só o
algoritmo de segmentação; do contorno em diante o laço é idêntico.

**Quando PROPOR** (a skill não produz o scan — só o usuário, com a caneta): peça **alta/espessa**
(aviso de inclinação, um lado inflado), peça **clara ≈ papel** ou vermelho vazando p/ o fundo,
conector/metal claro que some no branco, sombra dura que `--shadow` não resolveu em 2+ passes.
**Não pare o laço em curso p/ pedir**: entregue o melhor e proponha no relatório final, com o
protocolo acima (marcadores ArUco no scan — sem eles, exit 3).

**O que muda no laço** — só isto; rampas, gate, ranking, zoom e as duas GUIs obrigatórias são
idênticos:

| | com `--traced` |
|---|---|
| comando | `--in images/<name>_traced.jpg --traced`; passe `--out images/<name>.svg` **explícito** p/ o entregável ficar com o nome do ITEM (sem o sufixo `_traced`) — os overlays acompanham |
| `--level` | **`auto` implícito** (a CLI avisa no stderr); só `--level off` explícito desliga |
| `--humble` | **vetado** (avisa se `on`) — não peça, a caneta É a evidência |
| `--shadow` / `--val-frac` | **inertes** (a CLI avisa): agem no segmentador da foto, que este modo não chama. Não gaste passe nelas |
| sidecar do `--edit` | vai p/ **`images/<name>_traced.adjust.json`** (lado do `--in`): os pins valem p/ a silhueta que os produziu. O sidecar da foto coexiste — alternar entre os modos é seguro |
| `obj W×H` | a caneta risca **por fora**: ~**+1,3 mm por lado** vs. a peça é ESPERADO (folga de pocket), não paralaxe |
| alavanca nova | `--trace-smooth-mm` (default 0.5) — limpeza da **tremida da mão** na máscara |

**Cuidado que o gate NÃO pega:** o `contém` mede contra a **própria máscara do traço**, então um
traço trêmulo valida uma curva trêmula com 0,9999 — **só o zoom pega**. Borda ondulada na escala da
caneta → suba `--trace-smooth-mm` (0.8–1.5; acima de 1 mm não compra tremida e só custa envelope);
`0` entrega a tinta crua p/ inspecionar a fonte. Trecho **largo** sem traço encostado **não** é
consertável por parâmetro (não há evidência ali): conserte no `--edit` (pins) ou peça um retrace
daquele lado.

**Diagnóstico próprio, no stderr** (leia junto com as métricas):
- `WARNING: --traced: há uma segunda região fechada …` = traço ambíguo (duas peças? contorno
  duplo?); a CLI segue com a maior — **confira no overview** antes de aceitar.
- `ERRO … traço aberto` / região fechada abaixo do piso → **exit 3**: problema do **scan**, não dos
  params. Pare como na falha de ArUco, sem gastar passes, e reporte (fechar o vão a caneta e
  rescanear a folha inteira).

## Antes do laço

1. Leia o [manual](../../../docs/manual.md) e a [memory.md](memory.md). Params iniciais: pegue da
   linha do `## cache último-bom` de dimensão parecida, senão do `## start`. O cache diz onde a
   rampa provavelmente vai fechar — use-o p/ **encurtar** a busca, não p/ pular direto ao fundo.
   Sem linha parecida no cache, rode
   `.venv/Scripts/python .claude/skills/ptoo/scripts/derive_start.py`: ele agrega **todo** o
   histórico ([runs.tsv](runs.tsv)) por forma × tamanho e mostra onde objetos parecidos fecharam.
2. Defina `name` = nome da imagem sem extensão, **tirando o sufixo `_traced`** quando houver
   (o entregável é do ITEM, não da forma de captura); `out` = `images/<name>.svg` (as saídas ficam
   junto da imagem em `images/`; a CLI grava `images/_overlay_<name>.*` ao lado). Para a amostra
   `thermpro`, entrada e saída ficam na raiz — **inclusive** `thermpro.jpg` e `thermpro_traced.jpg`
   (fixtures dos testes). Com `--traced` o sidecar segue o `--in`, ou seja, o scan (§Modo traço).
3. **Avalie simetria** já no 1º passe (depois do 1º overview): eixo de espelho claro →
   `--symmetry vertical|horizontal` desde o início (limpa ruído, sobe contém). **Nunca** em peça
   assimétrica (distorce).
4. Tiles vão para o scratchpad: `…/scratchpad/ptoo_tiles/<name>/` (transitório).
5. **1º passe SEMPRE com GUI (OBRIGATÓRIO — regra dura, sem exceção):** a PRIMEIRA chamada da CLI
   vai com `--edit`, **inclusive no modo `--traced`**. **NUNCA** a substitua por um passe
   "diagnóstico" sem `--edit` (erro do passado): validar a segmentação NÃO é motivo p/ pular
   a GUI — o usuário precisa dela p/ **fixar os pontos importantes (pins) já no 1º passe**, o que
   guia a precisão de TODOS os passes seguintes. A GUI serve p/ o usuário fixar a **calibração da
   foto**: **Rotate** (peça torta), **Pan** (viés lateral) **e
   os PONTOS FORTES do contorno** (v0.15) — arrastar um nó p/ a borda verdadeira o marca em
   magenta e vira **pin**: ponto fixo que corrige a segmentação (ex.: sombra) ali — e
   **Finalize**. Tudo fica salvo ao lado do `--in` (`images/<name>.adjust.json`; com `--traced`,
   `images/<name>_traced.adjust.json` — o sidecar segue a fonte da geometria) e é **reaplicado
   automaticamente em todos os passes seguintes** (a CLI imprime `ajuste manual aplicado:
   rot … · pan … · N pins`; o status bar da GUI mostra o acumulado). Foto já nivelada, sem viés
   e sem trecho ruim → Finalize direto (nada salvo). Como o fluxo `--edit` imprime chaves
   diferentes (`EDITADO … | contém …`), **rode em seguida a MESMA chamada sem `--edit`** p/
   colher as métricas completas do passe (`pocket`/`folga`) — conta como o mesmo passe. Sidecar
   de sessão anterior já existente → **abra a GUI mesmo assim** (ela mostra o ajuste e os
   pins herdados; confirmar custa um Finalize) — só pule se o usuário disser explicitamente
   que a calibração está OK. **Se o laço fechar já no 1º passe**, o 1º e o último passe
   **coincidem** → a GUI aparece **uma vez só** (o `--edit` do 1º passe JÁ é o final; não abra
   de novo).

## Cada passe (repita até o gate cruzar OU os passes esgotarem)

1. **Rode a CLI** (sempre com `--inkscape` e `--debug-dir`, necessários p/ inspeção/diagnóstico):
   ```
   .venv/Scripts/python photo_to_outline.py --in images/<imagem> --out images/<name>.svg \
       [--traced] <params-atuais> --inkscape --debug-dir _debug/ptoo_<name>
   ```
   **Cheque o código de saída antes de qualquer outra coisa** (tabela completa no
   [manual §5](../../../docs/manual.md)); só `0` é passe válido:

   | código | leitura | o que fazer |
   |---|---|---|
   | `2` | erro de **argumento** ou de **arquivo** | é bug do SEU comando (flag errada, caminho errado) — conserte e repita; **não conta como passe** |
   | `3` | `ERRO: retificação pela base ArUco falhou`, ou traço aberto/miolo abaixo do piso | problema da **imagem**, não dos params: **pare imediatamente**, NÃO gaste passes, e reporte (imprimir base.svg em A4 100%, refotografar perto do nadir ou rescanear a folha inteira, marcadores visíveis, dict casando; traço aberto → fechar o vão a caneta e rescanear) |
   | `4` | só no `--edit`: detecção degenerada, editor não abriu (tkinter/sem display) ou contorno vazio | **nada foi gravado**. Detecção degenerada → é diagnóstico de segmentação: olhe o overlay e conserte os params. Editor não abriu → avise o usuário e siga o laço **sem** `--edit` (a regra da GUI obrigatória cede a um impedimento de ambiente, mas isso TEM de aparecer no relatório final) |

2. **Parseie o stdout** (linha compacta de métricas `key valor | …`):
   - `obj W x H` → objeto medido (mm)
   - `pocket W x H (folga ±x/±y)` → **clearance** = (±x, ±y)
   - `contém 0.NNNN` → **contém** (no `--faithful` a linha começa com `FIEL` e a chave é `encaixe`,
     sem `pocket`/`folga`; com `--polyline` a linha é só `polyline | obj WxH` — **sem** métrica de
     cobertura, e por isso `--polyline` não serve ao laço: nunca o use aqui)
   - nº de Béziers no início da linha; `AVISO: pocket não contém 100%` (stderr). **Dois prefixos
     no stderr:** `AVISO:` acompanha as métricas do passe, `WARNING:` vem do `warn()` do pipeline
     (flag inerte/ignorada, saliência convexa removida, `--shape` em fallback, traço ambíguo) —
     grepar só por um dos dois perde metade dos diagnósticos ([manual §5](../../../docs/manual.md)).
   - com `--traced`, o stderr traz `traço: --level auto implícito` e, se houver, os avisos de traço
     ambíguo/flag inerte — leitura e reação na §Modo traço.

3. **Gere os zooms** e olhe:
   ```
   .venv/Scripts/python .claude/skills/ptoo/scripts/zoom.py \
       --overlay-svg images/_overlay_<name>.svg --seg-overlay images/_overlay_<name>.png \
       --out-dir <scratchpad>/ptoo_tiles/<name>
   ```
   Leia o `overview.png` e os `zoom_*.png` (extremidades + curvatura). Cada zoom mostra o
   **contorno emitido (amarelo)** e, ao lado, **o que o tool segmentou**.

4. **Diagnostique** (visual + números) e ajuste **UM ou DOIS** parâmetros por passe:
   - `contém` < gate → **§Rampas adaptativas** (acima).
   - Qualquer outro sintoma (serrilhado, sombra, cinza-neutro, saliência comida, peça torta,
     metal sumindo, etc.) → tabela **sintoma → flag** do [manual §6](../../../docs/manual.md) e
     heurísticas da [memory.md](memory.md).
   - Vermelho vazando p/ o fundo ou peça clara sumindo no branco (modo foto) = limite de
     segmentação — sem flag que resolva; anote p/ o `--debug` **e proponha o `--traced`** (§Modo
     traço) no relatório final: é exatamente o caso que ele resolve trocando a fonte.
   - Borda **trêmula** com `--traced` = mão, não densidade → `--trace-smooth-mm` (§Modo traço), NÃO
     as rampas.

5. **Pontue pelo Ranking e guarde o melhor** `.svg` e seus params; **descarte** os tiles de zoom do
   passe pior (transitórios, no scratchpad). Os `images/_overlay_<name>.*` são **sobrescritos** a
   cada passe e **ficam no disco** — **não os apague** (são o registro visual do item; gitignored,
   mas mantidos localmente).

6. **Pare** SÓ com o gate cruzado ou os passes esgotados. Se esgotar sem cruzar, entregue o melhor
   e diga explicitamente que não bateu o alvo (e o que tentar a seguir). **Depois de cruzar o
   gate** (ou esgotar as rampas) com passes sobrando, explore os demais flags (**um por passe** —
   `--min-radius`, `--shadow`, `--symmetry`…), registrando o efeito, rumo a uma "quase default"
   por peça que você grava na memória.

## Último passe — ajuste manual (`--edit`)

Quando o laço convergir **OU** os passes acabarem, faça **uma última** chamada com `--edit` e os
params vencedores:
```
.venv/Scripts/python photo_to_outline.py --in images/<imagem> --out images/<name>.svg [--traced] <params-vencedores> --edit --inkscape
```
Abre a GUI (imagem retificada de fundo — no modo traço, **a própria tinta** — + nós da curva como
alças). WYSIWYG: ao **Finalize**, o
`.svg` final é **EXATAMENTE a curva na tela** (nada recalculado); a janela **bloqueia** até
Finalize (cancelar não grava).

> **O contorno que sai do editor no ÚLTIMO passe é DEFINITIVO — regra dura.** É sempre o que
> permanece como entregável. **NUNCA** pergunte ao usuário se deve mantê-lo (não gaste tokens
> nisso) e **NUNCA** re-rode a MESMA chamada sem `--edit` "p/ recolher métricas pocket/folga":
> sem sidecar isso **recomputa e sobrescreve** a curva finalizada. A chave `EDITADO … | contém …`
> impressa pela própria chamada `--edit` **É** a métrica final — reporte-a e pare. (O "rode em
> seguida sem `--edit`" vale **só no 1º passe**, onde o sidecar de pins/rotate/pan é reaplicado e
> nada se perde.)

Controles completos no [manual](../../../docs/manual.md) §`--edit` (não duplicados aqui). O que o
**calibrador** precisa saber:
- **Pins/segmentos fixos (hierarquia magenta/amarelo, v0.15–v0.18):** nó **reposicionado** (ou
  **duplo-clique** p/ fixar no lugar) fica **magenta = pin**; trecho com as duas pontas pinned =
  **segmento fixo**. Tudo persiste no sidecar do `--in` (`images/<name>.adjust.json`;
  `…_traced.adjust.json` com `--traced`) e é reaplicado LITERAL em todo
  passe (pins deformam a silhueta; segmentos substituem o arco pela geometria salva). **O
  algoritmo NÃO mexe em setor fixo** → onde há segmento fixo, `--min-dist`/`--smooth-mm`/
  `--pocket-eps` **não mudam nada**: seu campo de trabalho é só o contorno **amarelo**. `WARNING:
  segmento fixo NÃO costurado` (detecção mudou demais entre passes) → **não** compense por
  parâmetro; avise o usuário p/ refazer o trecho no `--edit`.
- **Rotate/Pan** (giro/deslocamento fino de foto+contorno) e **Symmetry/Mirror** (conserta lado
  inflado por sombra) também persistem/agem como o manual descreve; **Size**/**Measure** = cota e
  medição em mm (bater com o paquímetro). Status: `rot … · pan … · pins N · fixed segs M`.

**GUI SEMPRE no 1º passe (Rotate/Pan + pontos fortes/pins, ver §Antes do laço) e SEMPRE no ÚLTIMO
(nós)** — as duas são obrigatórias; se o laço fecha em 1 passe, elas coincidem e a GUI aparece
uma vez só. **Nunca** use `--edit` nos passes intermediários de calibração (eles precisam do
stdout/overlay p/ diagnóstico).

## Depois do laço

1. Apresente ao usuário: caminho do `images/<name>.svg`, métricas do melhor passe (objeto, pocket,
   clearance, contém, nº de Béziers), 1–2 tiles mais ilustrativos e os params vencedores.
2. **Registre no log [runs.tsv](runs.tsv)** (append-only, **sem teto** — é o banco de treino da
   skill): **uma linha por PASSE do laço**, não só o vencedor — a trajetória é o que ensina as
   rampas. Colunas = cabeçalho do próprio arquivo; desconhecido = `-`; `pass` = nº do passe
   (1-based; `0` é reservado a sementes legado); `gate=1` se AQUELE passe cruzou o gate;
   `winner=1` só na linha do melhor passe; `shape` ∈ `retilinea|organica|mista`; `cond` = tags
   curtas separadas por `;` (croma, cinza-neutro, sombra-projetada, clara-papel,
   `describe` quando o usuário descreveu a peça, **`traco`** quando o passe rodou com `--traced`, …;
   `2fotos` é tag **histórica** — o modo saiu na v0.22);
   flags fora das colunas vão em `extra_flags` (inclui `--shape`/`--corner-radius` e
   `--traced`/`--trace-smooth-mm`); a essência da descrição vai na `note`. No modo traço, `obj_w_mm`/
   `obj_h_mm` são a medida do **traço** (maior que a peça) — a `note` diz isso.
3. **Atualize a [memory.md](memory.md)** (mantenha-a < 100 linhas) — regras de atualização
   (fonte única, a memory só as referencia):
   - **Cache:** acrescente/substitua 1 linha no `## cache último-bom`: `- ~WxH mm | <params> |
     contém=… clearance=… | nota curta`. Máx. 5 linhas (evicta a mais antiga); objeto igual
     substitui a própria linha (não duplica). O histórico completo vive no runs.tsv — o cache é
     só o atalho de partida.
   - **Start (recomputar a cada update):** rode
     `.venv/Scripts/python .claude/skills/ptoo/scripts/derive_start.py` e transcreva a sugestão
     (medianas dos vencedores do runs.tsv, `min-dist` **por forma**, `shadow` por maioria).
     `symmetry` é por-peça → sempre `CONDICIONAL` (nunca no `SEMPRE`). Atualize o `n=`.
   - Só toque nas heurísticas se aprendeu algo claramente novo (sem duplicar o manual §6).

## Modo `--debug` (crítico) — só quando o usuário passar `--debug`

Após o laço (mesmo tendo convergido), produza um pacote de melhorias da CLI — **não altere a CLI**:
1. Liste o **erro residual** que os parâmetros não resolveram (visto nos tiles/métricas).
2. Leia as funções-fonte relevantes e referencie `file:line` (confirme a linha com um grep — o
   arquivo evolui): `normalize_illumination` (~:506), `segment_tool` (~:659, modo FOTO: `--shadow
   remove`/`texture`), `segment_trace` (~:582, modo `--traced`/`--trace-smooth-mm`),
   `estimate_level_angle`/`level_rect_and_mask` (~:817/:849, `--level`),
   `symmetrize_mask` (~:880), `regularize_silhouette` (~:917, base do `--mask-smooth-mm`/
   `--mask-smooth-keep-bumps` **e** da limpeza do traço), `extract_outline` (~:1180),
   `enforce_min_radius` (~:320), `fit_closed_beziers_anchored` (~:2245), a lógica de protuberância
   (`PROTRUSION_DEV_MM`, ~:179) e, no CLI, `_resolve_level` (~:3166).
3. Entregue três coisas:
   - **(a)** diagnóstico em prosa, citando `file:line`;
   - **(b)** um **patch/diff proposto** (NÃO aplicado) com as mudanças sugeridas;
   - **(c)** um **plano da próxima versão decimal** gravado em `docs/melhorias/v<next>.md`
     (crie a pasta se não existir — hoje ela está vazia, os planos v0.20/v0.21 foram fechados na
     v0.22). `docs/melhorias/` é **staging transitório**: quando a versão é implementada, a
     essência do plano é dobrada em `docs/historico.md` (entrada da versão) + `docs/design.md` e o
     arquivo do plano é **removido** — nada de plano implementado sobrevivendo como doc duplicada.
4. **Versão**: leia de um `VERSION` na raiz se existir; senão infira do último `v0.x` no
   `git log --oneline`. Incremente **só a parte decimal** (0.10 → 0.11); a parte inteira é do
   usuário, nunca a toque. O arquivo do plano usa esse `v<next>` (ex.: `v0.11.md`).

## Notas

- A suíte deve continuar verde; o fluxo normal não edita a CLI, e `--debug` só *propõe*. Não rode
  os testes a menos que o usuário peça ou você tenha mexido na CLI.
- Os arquivos `_overlay_*` e `_debug/` são ignorados pelo git (rascunhos). O entregável versionado
  é o `.svg`; mas os `images/_overlay_<name>.*` devem ser **preservados no disco** (não apagar) como
  registro visual do item — só o `_debug/` e os tiles de zoom são transitórios.
