# AGENTS.md

**Guia ÚNICO para agentes de código** (Claude Code, Gemini CLI, ZCode, …) do PtoO.
[CLAUDE.md](CLAUDE.md) e [GEMINI.md](GEMINI.md) são stubs que importam este arquivo — conteúdo
de comportamento entra **aqui**, nunca duplicado nos stubs.

**PtoO** (Photo to Outline): foto (ou scan do traço a caneta) de uma peça sobre a base de
calibração ArUco impressa → **SVG em mm** do pocket de encaixe (gridfinity). A IA é o método
padrão; o app web, a CLI e o servidor MCP são adaptadores da mesma API (`ptoo/session.py`).
O objetivo é **acertar o contorno** gastando o mínimo de interação e de tokens.

## Docs

Cada assunto tem um dono; não duplique entre eles:

- [README.md](README.md) — uso (inglês): app, editor, CLI, MCP, parâmetros, sintomas.
- [docs/design.md](docs/design.md) — arquitetura, regras, pipeline, sessão, MCP, testes, decisões.
- [docs/plano-v2.md](docs/plano-v2.md) — só o que falta e as decisões em aberto; ao fechar um
  item, o que ele decidiu vai para o design e sai do plano.
- [docs/historico.md](docs/historico.md) — arquivo (medições de cada fase); não precisa ler.

## Comandos

```bash
.venv/Scripts/python tests/run_tests.py           # suíte (verde = exit 0; -q = resumo)
.venv/Scripts/python -m ptoo --help               # subcomandos: gui | run | target | mcp
.venv/Scripts/python -m ptoo target --out base.svg   # base de calibração (A4 a 100%)
.venv/Scripts/python -m ptoo run foto.jpg         # SVG + conferência + projeto ao lado (IA)
.venv/Scripts/python -m tests.test_golden --write # regrava o golden (mudança deliberada)
.venv/Scripts/python tests/aibench.py [peça …] [--view]   # a IA sem cliques contra o banco
```

## Convenções

- **Idioma:** código em **inglês**; documentação e comentários em **português do Brasil**
  (exceto o README, em inglês). **Todo texto que o usuário vê** — app, CLI, MCP, erros,
  arquivos gravados — em inglês. Unidades sempre **mm**.
- **TDD-first:** ao mudar comportamento, ajuste o teste antes. "Concluído" = suíte verde.
  Mudança de saída do pipeline aparece no golden (`tests/golden/golden.json`): regrave só de
  propósito, com a medição no commit.
- **Parâmetro novo** entra em `Params` (pipeline) **e** em `panel.GROUPS`; app, CLI e MCP saem
  dele sozinhos. Nada de parâmetro escrito à mão num adaptador.
- **Sem pip global:** `numpy` + `opencv-python` só no venv `./.venv/`; o resto é stdlib. Sempre
  rode com `.venv/Scripts/python`.
- **Nunca use `cv2.imread`/`cv2.imwrite`**: falham em caminhos com acento sem exceção; I/O de
  imagem passa por `ptoo/imageio.py`.
- **Mensagem de commit:** assunto no imperativo, em pt-BR, dizendo o que muda; corpo com o
  porquê (medição, teste, A/B).
- **Rascunhos** em `scratch/` (ignorado pelo git). A v1 só existe na tag `v1-final`.
