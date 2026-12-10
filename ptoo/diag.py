#!/usr/bin/env python3
# =============================================================================
# diag.py — avisos estruturados do pipeline
# -----------------------------------------------------------------------------
# Substitui o `warn(msg)` da v1 (print no stderr). Cada aviso tem um CÓDIGO
# estável (snake_case), a mensagem para o usuário (em inglês, D3) e dados
# numéricos — a sessão os devolve em JSON ao app, à CLI e ao MCP (design.md §Sessão).
#
#   with diag.collect() as notes:      # a sessão abre um coletor por operação
#       ...pipeline...                  # que chama diag.warn(code, msg, **data)
#   notes  → [Notice(code, message, data), ...]
#
# Sem coletor ativo (uso direto das funções), o aviso vai para o stderr como na
# v1. O coletor vive num ContextVar: isolado por thread e aninhável.
# =============================================================================

import contextlib
import contextvars
import sys
from dataclasses import dataclass, field

_sink = contextvars.ContextVar("ptoo_diag_sink", default=None)


@dataclass(frozen=True)
class Notice:
    code: str
    message: str
    data: dict = field(default_factory=dict)

    def to_json(self):
        return {"code": self.code, "message": self.message, "data": dict(self.data)}


def warn(code, message, **data):
    """Emite um aviso: vai para o coletor ativo ou, sem coletor, para o stderr."""
    sink = _sink.get()
    if sink is None:
        print(f"WARNING: {message}", file=sys.stderr)
    else:
        sink.append(Notice(code, message, data))


@contextlib.contextmanager
def collect():
    """Coletor de avisos para um trecho de código; devolve a lista (preenchida ao sair)."""
    notes = []
    token = _sink.set(notes)
    try:
        yield notes
    finally:
        _sink.reset(token)
