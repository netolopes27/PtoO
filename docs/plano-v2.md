# Plano da v2 — o que falta (F6–F7)

Status: **F0–F5 fechadas** — a v2 está utilizável (app, editor, projetos, CLI). Este documento
guarda só o trabalho por fazer e as decisões em aberto. O que as fases fechadas decidiram está
nos docs autoritativos: [design.md](design.md) (arquitetura, regras, decisões D1–D6),
[manual.md](manual.md) (uso) e [historico.md](historico.md) (evolução e medições). Quando uma
fase daqui fechar, o que ela decidiu migra para lá e sai daqui.

**Como retomar com contexto limpo:** ler [AGENTS.md](../AGENTS.md), [design.md](design.md) e este
plano, e `git log --oneline`. A v1 de referência se consulta em `v1/` (nunca importada).

## 1. Fases

Cada fase termina com suíte verde, commit(s) com o porquê e a checagem "v2 roda sem `v1/`".

- **F6 — Segmentação por IA.** Terceiro método ao lado de foto e traço: o usuário clica na peça
  (e, se precisar, num ponto de sombra como "não é peça") e um modelo do tipo SAM devolve a
  máscara. A IA decide **o que** é peça — o ponto fraco do pipeline clássico (sombra, reflexo,
  metal claro no papel branco) — e o refino clássico da v1 (watershed/gradiente numa faixa
  estreita) decide **onde** fica a borda, porque o modelo trabalha em ~1024 px (~0,2–0,5 mm
  por pixel no miolo). Bordas aprendidas (HED/PiDiNet) entram como reforço do "apoio visual" do
  `humble`. **1º passo: prova de viabilidade** — o modelo roda no `cv2.dnn` (sem dependência
  nova) ou exige `onnxruntime`? (D7). Modelo baixado na 1ª vez que for usado, fora do git;
  inferência uma vez por foto (cache do estágio). **Critério:** só vira padrão se medir melhor
  que a segmentação clássica, tendo como referência o **scan do traço a caneta** da mesma peça
  (sem sombra nem paralaxe) — o que pede mais pares foto + scan além do thermpro.
- **F7 — Servidor MCP** (`python -m ptoo mcp`, stdio, só local). Expõe a `session.py` como
  ferramentas para agentes (Claude Code, Gemini, …): abrir imagem ou projeto, ler/alterar
  parâmetros, rodar, ler métricas, **ver o overlay como imagem** (o agente enxerga o contorno
  sobre a foto), editar nós/pins, salvar SVG + projeto e processar uma pasta em lote. É o
  sucessor da skill `/ptoo` (D5): o laço "rodar → olhar → ajustar" vira um agente usando essas
  ferramentas, em vez de um procedimento que monta linhas de comando e lê stdout.

## 2. Roadmap herdado da v1 (o que sobrou)

- **Peça clara/metálica no papel branco:** a v1 apontava uma base escura como saída; a F6 pode
  resolver sem trocar a base impressa. Decidir depois da medição da F6.
- **Variantes de segmentação do traço** (linha central da faixa, traço aberto): esperam mais
  scans de traço — hoje só o thermpro tem. Uma variante só entra medida contra o
  `segment_trace` atual. Os pares foto + scan que a F6 pede (F6.2) servem às duas.

## 3. Decisões em aberto (decidir quando a fase chegar)

- **D7 — Dependência da IA (F6).** Se o modelo não rodar no `cv2.dnn`, aceitar `onnxruntime`
  no venv (~20–50 MB) como primeira exceção à regra de dependências? E qual modelo (MobileSAM
  leve vs SAM 2 mais preciso) — decidido pela medição da prova de viabilidade.
  **Medição da F6.1** (thermpro; modelos só `.onnx`, fora do git; scripts em `scratch/f6/`):
  - **OpenCV 4.13 (o do projeto): não roda nenhum dos dois.** O importador antigo de ONNX
    recusa entradas de tamanho dinâmico e alguns `Reshape`.
  - **OpenCV 5.1 (motor novo de DNN) roda os dois**, com o mesmo resultado do `onnxruntime`
    1.32 (0–3 pixels diferentes na máscara, |Δlogit| ≤ 7e-4) e tempo igual ou menor.
    Codificador por foto: EfficientSAM-Ti ~1,2 s, MobileSAM ~0,5 s; decodificador ~0,05 s.
  - **Mas o OpenCV 5.1 tira a paridade exata com a v1:** a segmentação clássica sai idêntica
    (mesmo tamanho de peça nas 11 amostras), mas o ajuste muda um pouco — o `d` do SVG muda
    em todas, Béziers −7…+1, contém ±0,0005, folga ±0,07 mm, sem tendência de melhora ou piora
    (22 testes de paridade falham; `photo_detailed` passa a −0,33 mm no multímetro).
  - **Indicação da peça:** 1 clique no centro pega só o visor (ambiguidade do SAM); 5 cliques
    espalhados ou a caixa da máscara clássica (+3 mm) pegam a peça inteira (EfficientSAM
    0,90–0,94 de confiança; MobileSAM 0,99–1,0).
  - **Qualidade no thermpro** (peça fácil para o método clássico): IoU com a máscara clássica
    0,97–0,98; contra o traço (alinhado por centroide e giro), borda média a 1,06 mm
    (EfficientSAM) e 1,14 mm (MobileSAM), contra 0,77 mm da clássica. A máscara do modelo
    (~0,23 mm/px) não ganha da clássica aqui — o refino clássico da borda continua necessário,
    e o ganho só pode aparecer nas peças difíceis (F6.2).
  - **Causa da quebra de paridade no 5.1 (investigada):** decodificação, cinza e cantos ArUco
    saem idênticos; a homografia muda ~4e-7 (desloca o canvas 4e-6 mm — desprezível); o que
    muda é a **interpolação do `warpPerspective`**: com a MESMA homografia, a foto retificada
    difere ±1 nível de cinza em 3% dos valores. Contra a bilinear exata (float64), o 4.13 erra
    até 2,25 níveis (2,97% dos valores com erro > 0,5) e o **5.1 até 0,50** (0,008%) — o 5.1 é
    o mais preciso. **Prova:** rodando o pipeline no 5.1 com a foto retificada pelo 4.13, o `d`
    do SVG sai byte a byte igual ao golden da v1 nos 11 casos; nada mais no pipeline mudou.
  - Achado à parte: o ajuste é sensível — ±1 nível de cinza em 3% dos pixels muda 79 pixels
    da máscara e até 7 Béziers (pi_up 91 → 84), com contém e folga quase iguais.
  - Caminhos: (a) `onnxruntime` como dependência **opcional** (só para o método de IA; ~20 MB
    com protobuf/flatbuffers), mantendo o OpenCV 4.13 e a paridade exata; (b) subir o projeto
    para o OpenCV 5.1, sem dependência nova, e trocar a paridade exata por tolerância.
- **D8 — Implementação do MCP (F7).** Protocolo à mão sobre stdlib (JSON-RPC em stdio, sem
  dependência) ou o SDK oficial `mcp` para Python (menos código, +1 dependência).
- **D9 — Texto dentro do `base.svg`.** O comentário e o rodapé de impressão da base estão em
  pt-BR (sem acento), herdados da v1; D3 pede inglês, mas o contrato da F0.5 é o arquivo
  **byte-idêntico**. Traduzir não muda a geometria (as bases impressas seguem detectáveis), só
  o hash. Decidir: manter byte-idêntico ou traduzir e fixar o novo hash.

## 4. Progressão

Rastreador vivo: marque `[x]` ao concluir cada item **no mesmo commit** que o conclui, e
atualize "Próximo passo". F0–F5 estão em [historico.md](historico.md).

**Próximo passo:** decidir a D7 com a medição da F6.1 (§3).

### F6 — Segmentação por IA

- [ ] F6.1 Prova de viabilidade: `cv2.dnn` vs `onnxruntime` → decidir D7
  — medida (ver D7); falta a decisão.
- [ ] F6.2 Mais pares foto + scan do traço como referência de medição
- [ ] F6.3 `segment_ai.py` (cliques + refino clássico) no seletor de método
- [ ] F6.4 Medição contra a segmentação clássica; decidir se vira padrão

### F7 — Servidor MCP

- [ ] F7.1 Decidir D8 (stdlib vs SDK `mcp`)
- [ ] F7.2 `mcp_server.py` sobre a `session.py` (inclui overlay como imagem e lote)
- [ ] F7.3 Teste de ponta a ponta com um agente real
