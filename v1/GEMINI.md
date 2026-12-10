# GEMINI.md

O guia de agentes deste repositório é **único** e vive em [AGENTS.md](AGENTS.md) (importado
abaixo). **Não duplique conteúdo aqui** — comportamento, convenções, comandos e arquitetura são
editados lá (ou nos docs autoritativos que ele lista). Este arquivo guarda só o que é específico
do Gemini CLI.

@AGENTS.md

## Específico do Gemini CLI

- **Comando `/ptoo`** em [`.gemini/commands/ptoo.toml`](.gemini/commands/ptoo.toml) (invocação
  `/ptoo <imagem.jpg> --pass N [--debug] [--describe "texto"] [--traced]`). Ele **reaproveita** o procedimento
  e a memória da skill do Claude em `.claude/skills/ptoo/` (`SKILL.md` + `memory.md`) — sem
  duplicar a lógica; memória e log de treino são compartilhados entre todas as integrações
  (ver [AGENTS.md](AGENTS.md) §Gotchas).
