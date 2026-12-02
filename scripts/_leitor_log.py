"""Leitura incremental do log do serviço (logs/inferencias.jsonl).

Usado pelos exportadores de drift e de estacionamento, que acompanham o log
enquanto ele cresce.
"""

from __future__ import annotations

import json
from pathlib import Path


class LeitorLog:
    """Lê o log aos poucos, do ponto onde parou. Se o arquivo encolher (foi
    rotacionado para `.1` e começou de novo), volta ao início."""

    def __init__(self, caminho: Path):
        self.caminho = caminho
        self.posicao = 0

    def novas_linhas(self) -> list[dict]:
        if not self.caminho.exists():
            return []
        if self.caminho.stat().st_size < self.posicao:
            self.posicao = 0
        registros = []
        with self.caminho.open("rb") as arquivo:
            arquivo.seek(self.posicao)
            for bruta in arquivo:
                if not bruta.endswith(b"\n"):
                    break  # linha ainda sendo escrita; lê na próxima vez
                self.posicao += len(bruta)
                try:
                    registros.append(json.loads(bruta))
                except json.JSONDecodeError:
                    continue
        return registros
