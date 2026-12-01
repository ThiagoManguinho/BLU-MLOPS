"""Exportador de estacionamento: estado de cada vaga e operação, para o Grafana.

Acompanha o log do serviço (`logs/inferencias.jsonl`). Para cada imagem
classificada, associa as detecções às 7 vagas da maquete pela posição
(`_estacionamento.atribuir`) e atualiza o estado de cada vaga
(`_estacionamento.Rastreador`). Expõe, no formato Prometheus, em
http://localhost:9102/metrics:

- situação atual: vaga a vaga (livre/ocupada e há quanto tempo), vagas
  livres e ocupadas, taxa de ocupação;
- operação: chegadas por vaga (giro), tempo ocupado e observado por vaga
  (% do tempo ocupada), permanência e ociosidade médias.

O Grafana mostra tudo no painel "BLU - Estacionamento". Imagens fora do
enquadramento da câmera fixa (ex.: fotos de celular de perto) são contadas e
ignoradas.

Ao iniciar, relê só os últimos `BLU_EST_RELER_MINUTOS` minutos do log.

Uso fora do contêiner: uv run python scripts/exportador_estacionamento.py
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from _estacionamento import VAGAS, Rastreador, atribuir, media
from _leitor_log import LeitorLog
from prometheus_client import REGISTRY, start_http_server
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

LOG = Path(os.environ.get("BLU_LOG_PATH", "logs/inferencias.jsonl"))
INTERVALO = float(os.environ.get("BLU_EST_INTERVALO", "2"))
PORTA = int(os.environ.get("BLU_EST_PORTA", "9102"))
RELER_MINUTOS = float(os.environ.get("BLU_EST_RELER_MINUTOS", "30"))
CONFIRMACOES = int(os.environ.get("BLU_EST_CONFIRMACOES", "2"))
PAUSA_MAXIMA = float(os.environ.get("BLU_EST_PAUSA_MAXIMA", "60"))
ENDPOINTS = ("/prever_ocupacao", "/prever_ocupacao_imagem")


class Estacionamento:
    """Estado compartilhado entre a leitura do log e a coleta do Prometheus."""

    def __init__(self):
        self.trava = threading.Lock()
        self.rastreador = Rastreador(confirmacoes=CONFIRMACOES, pausa_maxima=PAUSA_MAXIMA)
        self.imagens = {"mapeada": 0, "fora_do_enquadramento": 0}
        self.ultima_imagem: float | None = None

    def processar(self, registro: dict, desde: float) -> None:
        if registro.get("status_http") != 200 or registro.get("endpoint") not in ENDPOINTS:
            return
        ts = float(registro.get("ts_unix", 0))
        deteccoes = (registro.get("saida") or {}).get("deteccoes")
        if ts < desde or deteccoes is None:
            return
        estados = atribuir(deteccoes)
        with self.trava:
            if estados is None:
                self.imagens["fora_do_enquadramento"] += 1
                return
            self.imagens["mapeada"] += 1
            self.ultima_imagem = ts
            self.rastreador.atualizar(ts, estados)

    def collect(self):
        agora = time.time()
        with self.trava:
            vagas = self.rastreador.vagas
            ocupada = GaugeMetricFamily("blu_vaga_ocupada", "1 se a vaga está ocupada, 0 se livre.",
                                        labels=["vaga"])
            ha = GaugeMetricFamily("blu_vaga_estado_ha_segundos",
                                   "Há quantos segundos a vaga está no estado atual.", labels=["vaga"])
            chegadas = CounterMetricFamily("blu_vaga_chegadas", "Carros que chegaram à vaga (giro).",
                                           labels=["vaga"])
            t_ocupada = CounterMetricFamily("blu_vaga_ocupada_segundos",
                                            "Tempo observado com a vaga ocupada.", labels=["vaga"])
            t_observada = CounterMetricFamily("blu_vaga_observada_segundos",
                                              "Tempo em que a vaga foi observada.", labels=["vaga"])
            perm = GaugeMetricFamily("blu_vaga_permanencia_media_segundos",
                                     "Permanência média dos carros na vaga.", labels=["vaga"])
            ocio = GaugeMetricFamily("blu_vaga_ociosidade_media_segundos",
                                     "Tempo médio que a vaga fica livre até chegar um carro.",
                                     labels=["vaga"])
            todas_perm, todas_ocio, livres, ocupadas = [], [], 0, 0
            for nome in VAGAS:
                vaga = vagas[nome]
                chegadas.add_metric([nome], vaga.chegadas)
                t_ocupada.add_metric([nome], vaga.tempo_ocupada)
                t_observada.add_metric([nome], vaga.tempo_observado)
                todas_perm += vaga.permanencias
                todas_ocio += vaga.ociosidades
                if (m := media(vaga.permanencias)) is not None:
                    perm.add_metric([nome], m)
                if (m := media(vaga.ociosidades)) is not None:
                    ocio.add_metric([nome], m)
                if vaga.estado is None:
                    continue
                ocupada.add_metric([nome], 1 if vaga.estado == "OCUPADA" else 0)
                ha.add_metric([nome], max(agora - vaga.desde, 0))
                ocupadas += vaga.estado == "OCUPADA"
                livres += vaga.estado == "LIVRE"

            yield from (ocupada, ha, chegadas, t_ocupada, t_observada, perm, ocio)

            contagem = GaugeMetricFamily("blu_estacionamento_vagas",
                                         "Vagas por estado na última imagem.", labels=["estado"])
            contagem.add_metric(["livre"], livres)
            contagem.add_metric(["ocupada"], ocupadas)
            yield contagem
            if livres + ocupadas:
                yield GaugeMetricFamily("blu_estacionamento_taxa_ocupacao",
                                        "Fração das vagas ocupadas.",
                                        value=ocupadas / (livres + ocupadas))
            if (m := media(todas_perm)) is not None:
                yield GaugeMetricFamily("blu_estacionamento_permanencia_media_segundos",
                                        "Permanência média, todas as vagas.", value=m)
            if (m := media(todas_ocio)) is not None:
                yield GaugeMetricFamily("blu_estacionamento_ociosidade_media_segundos",
                                        "Ociosidade média, todas as vagas.", value=m)
            imagens = CounterMetricFamily("blu_estacionamento_imagens",
                                          "Imagens classificadas, por resultado do mapeamento.",
                                          labels=["resultado"])
            for resultado, total in self.imagens.items():
                imagens.add_metric([resultado], total)
            yield imagens
            if self.ultima_imagem is not None:
                yield GaugeMetricFamily("blu_estacionamento_ultima_imagem_timestamp_segundos",
                                        "Horário (Unix) da última imagem da câmera.",
                                        value=self.ultima_imagem)


def main() -> int:
    estacionamento = Estacionamento()
    REGISTRY.register(estacionamento)
    start_http_server(PORTA)
    print(f"exportador de estacionamento em :{PORTA}/metrics | log: {LOG} | "
          f"relendo os últimos {RELER_MINUTOS:g} min", flush=True)

    leitor = LeitorLog(LOG)
    desde = time.time() - RELER_MINUTOS * 60
    while True:
        for registro in leitor.novas_linhas():
            estacionamento.processar(registro, desde)
        time.sleep(INTERVALO)


if __name__ == "__main__":
    sys.exit(main())
