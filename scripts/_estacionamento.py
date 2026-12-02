"""Mapa das 7 vagas da maquete e rastreamento do estado de cada vaga no tempo.

O modelo devolve caixas soltas, sem dizer qual vaga é qual. Como a câmera de
produção é fixa, cada vaga aparece sempre no mesmo lugar da foto: a detecção é
associada à vaga cujo centro (posição relativa na imagem) está mais perto.

Nomes das vagas, olhando a maquete de cima:
- A1, A2: fileira de cima, da esquerda para a direita;
- B1, B2, B3: coluna da direita, de cima para baixo;
- C1, C2: vagas diagonais de baixo, da esquerda para a direita.

Usado pelo exportador de estacionamento (Grafana), pelo simulador de câmera e
pelos testes. Só depende da biblioteca padrão.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Centro de cada vaga, em fração da largura e da altura da imagem (medido nas
# fotos de samples/; nas três fotos os centros variam menos de 0,035).
CENTROS = {
    "A1": (0.339, 0.066),
    "A2": (0.710, 0.070),
    "B1": (0.856, 0.330),
    "B2": (0.855, 0.470),
    "B3": (0.852, 0.602),
    "C1": (0.244, 0.851),
    "C2": (0.458, 0.860),
}
VAGAS = tuple(CENTROS)
# Distância máxima (em fração da imagem) entre a detecção e o centro da vaga.
# As vagas mais próximas (B1 e B2) estão a 0,14 uma da outra.
TOLERANCIA = 0.065
# Abaixo disso a imagem não é considerada do enquadramento da câmera fixa.
MINIMO_VAGAS_MAPEADAS = 5


def atribuir(deteccoes: list[dict]) -> dict[str, str] | None:
    """Associa cada detecção a uma vaga do mapa.

    `deteccoes` tem `estado` ("LIVRE"/"OCUPADA"), `cx_rel` e `cy_rel` (centro da
    caixa em fração da imagem), como no log do serviço. Devolve
    {vaga: "LIVRE" | "OCUPADA"} ou None quando a imagem não é do enquadramento
    da câmera fixa: alguma detecção longe de todas as vagas, ou menos de
    MINIMO_VAGAS_MAPEADAS vagas encontradas (ex.: foto de celular de perto).
    """
    pares = []
    for i, det in enumerate(deteccoes):
        for vaga, (cx, cy) in CENTROS.items():
            distancia = ((det["cx_rel"] - cx) ** 2 + (det["cy_rel"] - cy) ** 2) ** 0.5
            pares.append((distancia, i, vaga))
    pares.sort()

    estados: dict[str, str] = {}
    usadas: set[int] = set()
    for distancia, i, vaga in pares:
        if distancia > TOLERANCIA:
            break
        if i in usadas or vaga in estados:
            continue
        estados[vaga] = deteccoes[i]["estado"]
        usadas.add(i)

    if len(usadas) < len(deteccoes) or len(estados) < MINIMO_VAGAS_MAPEADAS:
        return None
    return estados


@dataclass
class _Vaga:
    estado: str | None = None  # estado confirmado
    desde: float = 0.0  # início do estado confirmado
    desde_conhecido: bool = False  # False: o estado já vinha de antes da observação
    pendente: str | None = None
    pendente_desde: float = 0.0
    pendente_vezes: int = 0
    chegadas: int = 0
    tempo_ocupada: float = 0.0
    tempo_observado: float = 0.0
    permanencias: list[float] = field(default_factory=list)
    ociosidades: list[float] = field(default_factory=list)


class Rastreador:
    """Acompanha o estado de cada vaga a partir das imagens, em ordem de tempo.

    - Uma mudança só é aceita depois de `confirmacoes` imagens seguidas com o
      novo estado, para um erro isolado do modelo não virar uma "saída" falsa.
      O horário da mudança é o da primeira dessas imagens.
    - Permanência é o tempo de um intervalo ocupado completo; ociosidade, o de
      um intervalo livre completo. O primeiro intervalo de cada vaga não conta,
      porque o estado já vinha de antes do início da observação.
    - Se as imagens param por mais de `pausa_maxima` segundos (câmera ou
      serviço fora do ar), o intervalo em andamento é descartado.
    """

    def __init__(self, confirmacoes: int = 2, pausa_maxima: float = 60.0, historico: int = 200):
        self.confirmacoes = confirmacoes
        self.pausa_maxima = pausa_maxima
        self.historico = historico
        self.vagas = {nome: _Vaga() for nome in VAGAS}
        self.ultimo_ts: float | None = None

    def atualizar(self, ts: float, estados: dict[str, str]) -> None:
        pausa = self.ultimo_ts is not None and ts - self.ultimo_ts > self.pausa_maxima
        passo = 0.0 if self.ultimo_ts is None or pausa else ts - self.ultimo_ts
        self.ultimo_ts = ts

        for nome, vaga in self.vagas.items():
            if vaga.estado is not None and passo > 0:
                vaga.tempo_observado += passo
                if vaga.estado == "OCUPADA":
                    vaga.tempo_ocupada += passo
            if pausa:
                vaga.desde, vaga.desde_conhecido = ts, False
                vaga.pendente, vaga.pendente_vezes = None, 0

            observado = estados.get(nome)
            if observado is None:
                continue
            if vaga.estado is None:
                vaga.estado, vaga.desde, vaga.desde_conhecido = observado, ts, False
                continue
            if observado == vaga.estado:
                vaga.pendente, vaga.pendente_vezes = None, 0
                continue
            if observado != vaga.pendente:
                vaga.pendente, vaga.pendente_desde, vaga.pendente_vezes = observado, ts, 0
            vaga.pendente_vezes += 1
            if vaga.pendente_vezes >= self.confirmacoes:
                self._mudar(vaga, observado, vaga.pendente_desde)

    def _mudar(self, vaga: _Vaga, novo: str, quando: float) -> None:
        if vaga.desde_conhecido:
            duracao = quando - vaga.desde
            lista = vaga.permanencias if vaga.estado == "OCUPADA" else vaga.ociosidades
            lista.append(duracao)
            del lista[: -self.historico]
        if novo == "OCUPADA":
            vaga.chegadas += 1
        vaga.estado, vaga.desde, vaga.desde_conhecido = novo, quando, True
        vaga.pendente, vaga.pendente_vezes = None, 0


def media(valores: list[float]) -> float | None:
    return sum(valores) / len(valores) if valores else None
