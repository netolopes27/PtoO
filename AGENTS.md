# AGENTS.md

**Guia ÚNICO para agentes de código** (Claude Code, Gemini CLI, ZCode, …) da **v2** do PtoO.
[CLAUDE.md](CLAUDE.md) e [GEMINI.md](GEMINI.md) são stubs que importam este arquivo — conteúdo
de comportamento entra **aqui**, nunca duplicado nos stubs.

## Estado

A v2 está **utilizável** (F0 a F5 fechadas). Docs autoritativos — cada assunto tem um dono, não
duplique entre eles:

- [README.md](README.md) — guia de uso curto (inglês).
- [docs/design.md](docs/design.md) — arquitetura, regras, pipeline, sessão, projeto, testes e
  decisões fechadas.
- [docs/manual.md](docs/manual.md) — uso completo: app, editor, CLI, parâmetros, avisos.
- [docs/historico.md](docs/historico.md) — evolução da v2 e as medições de cada fase.
- [docs/plano-v2.md](docs/plano-v2.md) — só o que falta (F6, F8, F9), decisões em aberto e o
  rastreador; ao fechar uma fase, o que ela decidiu migra para os docs acima e sai do plano.

**PtoO** (Photo to Outline): foto (ou scan do traço a caneta) de uma peça sobre a base de
calibração ArUco impressa → **SVG em mm** do pocket de encaixe (gridfinity). Na v2 a GUI passa a
ser o app principal; a CLI de lote e o servidor MCP são adaptadores da mesma API.

## Comandos

```bash
.venv/Scripts/python tests/run_tests.py           # suíte da v2 (verde = exit 0; -q = resumo)
.venv/Scripts/python -m ptoo --help               # subcomandos: gui | run | target | mcp
.venv/Scripts/python -m ptoo target --out base.svg   # base de calibração (A4 a 100%)
.venv/Scripts/python -m ptoo run foto.jpg --preset photo_detailed   # SVG + overlay + projeto ao lado
```

Banco de testes da IA (F9.1; baixa o modelo na 1ª vez): `.venv/Scripts/python tests/aibench.py
[peça …] [--view]` — a IA sem cliques contra as referências de `bench/parts.json`.

A suíte inclui `tests/test_no_v1.py`, que roda tudo de novo numa cópia da árvore **sem** `v1/`.

## v1 — só referência

`v1/` guarda a v1 inteira, **congelada** (tag `v1-final`). Regras:

- **Nunca** importe, leia ou referencie `v1/` a partir do código ou dos testes da v2. O que a v2
  precisar é **copiado** para a raiz (duplicação temporária, permitida enquanto `v1/` existir).
- Não edite `v1/`. Ela pode ser apagada a qualquer momento sem quebrar a v2.
- Para consultar o comportamento da v1, rode-a de dentro da pasta:
  `cd v1` e `../.venv/Scripts/python tests/run_image_tests.py` (ou a CLI dela).

## Convenções (herdadas da v1)

- **Idioma:** código em **inglês**; documentação e comentários em **português do Brasil**
  (exceto o README, em inglês). **Todo texto que o usuário vê no app é em inglês** —
  interface, mensagens e avisos da CLI e do MCP, erros, rótulos/metadados dos arquivos gravados.
  Unidades sempre **mm**.
- **TDD-first:** ao mudar comportamento, ajuste o teste antes. "Concluído" = suíte verde.
- **Sem pip global:** `numpy` + `opencv-python` só no venv `./.venv/`; o resto é stdlib. Sempre
  rode com `.venv/Scripts/python`.
- **Nunca use `cv2.imread`/`cv2.imwrite`**: falham em caminhos com acento sem exceção; I/O de
  imagem passa por funções próprias (`np.fromfile` + `cv2.imdecode`/`imencode`).
- **Mensagem de commit:** assunto no imperativo, em pt-BR, dizendo o que muda; corpo com o
  porquê (medição, teste, A/B).
- **Rascunhos** em `scratch/` (ignorado pelo git).
