"""Câmera simulada: um estacionamento "vivo" para o painel do Grafana.

Simula a câmera fixa da maquete mandando uma foto a cada `--intervalo`
segundos para `POST /prever_ocupacao`. Cada uma das 7 vagas alterna entre
livre e ocupada com tempos aleatórios (distribuição exponencial), com médias
diferentes por vaga: as vagas de cima (A1, A2), mais perto da entrada, giram
mais. Assim o painel de estacionamento ganha histórico, permanência,
ociosidade e mapas de calor variados.

As fotos são montadas a partir de duas fotos reais de samples/, a maquete
vazia (exemplo_livre) e cheia (exemplo_ocupado): a vazia é alinhada à cheia
por uma homografia calculada com os cantos das 7 vagas, e cada vaga livre
recebe o recorte da foto vazia. Toda foto passa pelo modelo de verdade: o
painel mostra o que o modelo viu, não o estado sorteado. O simulador compara
os dois e mostra a taxa de acerto no terminal.

Uso: uv run python scripts/simular_camera.py [--intervalo 3] [--minutos 30]
"""

from __future__ import annotations

import argparse
import io
import random
import sys
import time
from pathlib import Path

import httpx
import numpy as np
from _estacionamento import VAGAS, atribuir
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

# Contorno de cada vaga (4 cantos, em fração da imagem) nas duas fotos,
# medido com o próprio modelo. Na foto cheia o contorno é o do carro.
POLIGONOS_LIVRE = {
    "A1": [[0.5107, 0.1606], [0.5106, 0.0390], [0.1411, 0.0393], [0.1413, 0.1609]],
    "A2": [[0.8672, 0.1491], [0.8664, 0.0299], [0.5089, 0.0315], [0.5097, 0.1506]],
    "B1": [[0.9999, 0.4029], [1.0009, 0.2792], [0.7028, 0.2777], [0.7018, 0.4013]],
    "B2": [[0.9953, 0.5322], [0.9962, 0.4119], [0.7024, 0.4105], [0.7015, 0.5308]],
    "B3": [[1.0020, 0.6636], [0.9991, 0.5368], [0.7032, 0.5412], [0.7060, 0.6679]],
    "C1": [[0.2000, 1.0294], [0.4382, 0.7734], [0.3077, 0.6942], [0.0696, 0.9502]],
    "C2": [[0.4165, 1.0323], [0.6373, 0.8091], [0.5054, 0.7240], [0.2847, 0.9472]],
}
POLIGONOS_OCUPADO = {
    "A1": [[0.5128, 0.1211], [0.5141, 0.0128], [0.1655, 0.0100], [0.1642, 0.1182]],
    "A2": [[0.8844, 0.1272], [0.8848, 0.0140], [0.5350, 0.0132], [0.5346, 0.1263]],
    "B1": [[0.9955, 0.3953], [0.9975, 0.2673], [0.7170, 0.2644], [0.7150, 0.3923]],
    "B2": [[0.9938, 0.5378], [0.9978, 0.4069], [0.7165, 0.4012], [0.7125, 0.5320]],
    "B3": [[0.9953, 0.6665], [0.9978, 0.5418], [0.7095, 0.5378], [0.7070, 0.6625]],
    "C1": [[0.1909, 1.0015], [0.4196, 0.7907], [0.2961, 0.7009], [0.0674, 0.9117]],
    "C2": [[0.4318, 0.9923], [0.6136, 0.8169], [0.4840, 0.7269], [0.3022, 0.9022]],
}
# Perfil de cada vaga: (permanência, ociosidade), multiplicando as médias.
PERFIS = {
    "A1": (0.8, 0.5), "A2": (1.0, 0.6), "B1": (1.3, 1.0), "B2": (1.6, 1.8),
    "B3": (1.2, 1.2), "C1": (0.7, 0.9), "C2": (1.0, 1.5),
}
_ESTADOS = ("LIVRE", "OCUPADA")


def _homografia(origem: np.ndarray, destino: np.ndarray) -> np.ndarray:
    """Matriz 3x3 que leva `origem` em `destino` (mínimos quadrados, DLT)."""
    linhas = []
    for (x, y), (u, v) in zip(origem, destino, strict=True):
        linhas.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        linhas.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.asarray(linhas))
    matriz = vt[-1].reshape(3, 3)
    return matriz / matriz[2, 2]


class Compositor:
    """Monta a foto da maquete para qualquer combinação de vagas livres."""

    def __init__(self, pasta: Path):
        self.cheia = ImageOps.exif_transpose(Image.open(pasta / "exemplo_ocupado.jpg")).convert("RGB")
        vazia = ImageOps.exif_transpose(Image.open(pasta / "exemplo_livre.jpg")).convert("RGB")
        largura, altura = self.cheia.size
        lv, av = vazia.size

        # Pontos correspondentes: os cantos das vagas nas duas fotos, em pixels.
        pts_cheia = np.array([[x * largura, y * altura] for v in VAGAS for x, y in POLIGONOS_OCUPADO[v]])
        pts_vazia = np.array([[x * lv, y * av] for v in VAGAS for x, y in POLIGONOS_LIVRE[v]])
        # O PIL pede a transformação da foto de saída para a de entrada.
        h = _homografia(pts_cheia, pts_vazia)
        coeficientes = tuple(h.flatten()[:8])
        alinhada = vazia.transform((largura, altura), Image.Transform.PERSPECTIVE, coeficientes,
                                   resample=Image.Resampling.BICUBIC)
        valida = Image.new("L", vazia.size, 255).transform(
            (largura, altura), Image.Transform.PERSPECTIVE, coeficientes)

        # As duas fotos têm luz diferente: iguala a cor do papel (uma faixa à
        # esquerda, sem carros) da foto vazia à da cheia.
        faixa = (int(0.05 * largura), int(0.2 * altura), int(0.25 * largura), int(0.45 * altura))
        ganho = (np.asarray(self.cheia.crop(faixa), dtype=np.float32).mean(axis=(0, 1))
                 / np.asarray(alinhada.crop(faixa), dtype=np.float32).mean(axis=(0, 1)))
        pixels = np.clip(np.asarray(alinhada, dtype=np.float32) * ganho, 0, 255)
        # Onde a foto vazia não cobre (bordas), usa a cor do papel.
        papel = np.asarray(self.cheia.crop(faixa), dtype=np.float32).mean(axis=(0, 1))
        sem_dados = np.asarray(valida) < 128
        pixels[sem_dados] = papel
        self.vazia_alinhada = Image.fromarray(pixels.astype(np.uint8))

        self.mascaras = {}
        for vaga in VAGAS:
            cantos = np.array([[x * largura, y * altura] for x, y in POLIGONOS_OCUPADO[vaga]])
            centro = cantos.mean(axis=0)
            ampliados = centro + (cantos - centro) * 1.2  # cobre o carro inteiro
            mascara = Image.new("L", (largura, altura), 0)
            ImageDraw.Draw(mascara).polygon([tuple(p) for p in ampliados], fill=255)
            self.mascaras[vaga] = mascara.filter(ImageFilter.GaussianBlur(8))
        self._cache: dict[tuple, Image.Image] = {}

    def montar(self, estados: dict[str, str]) -> Image.Image:
        chave = tuple(estados[v] for v in VAGAS)
        if chave not in self._cache:
            foto = self.cheia.copy()
            for vaga in VAGAS:
                if estados[vaga] == "LIVRE":
                    foto.paste(self.vazia_alinhada, (0, 0), self.mascaras[vaga])
            self._cache[chave] = foto
        return self._cache[chave]


def variar(foto: Image.Image, aleatorio: random.Random, gerador: np.random.Generator) -> bytes:
    """Pequenas variações de uma câmera real: luz e ruído do sensor."""
    foto = ImageEnhance.Brightness(foto).enhance(aleatorio.uniform(0.92, 1.08))
    pixels = np.asarray(foto, dtype=np.float32) + gerador.normal(0, 2.5, (foto.height, foto.width, 3))
    saida = io.BytesIO()
    Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8)).save(saida, "JPEG", quality=85)
    return saida.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:3000")
    parser.add_argument("--intervalo", type=float, default=3.0, help="segundos entre fotos")
    parser.add_argument("--minutos", type=float, default=0, help="duração (0 = até Ctrl+C)")
    parser.add_argument("--permanencia", type=float, default=3.0,
                        help="permanência média de um carro, em minutos")
    parser.add_argument("--ociosidade", type=float, default=2.0,
                        help="tempo médio de uma vaga livre até chegar um carro, em minutos")
    parser.add_argument("--samples", type=Path, default=Path("samples"))
    parser.add_argument("--semente", type=int, default=None)
    args = parser.parse_args()

    aleatorio = random.Random(args.semente)
    gerador = np.random.default_rng(args.semente)
    compositor = Compositor(args.samples)

    agora = time.time()

    def proxima_troca(vaga: str, estado: str) -> float:
        perfil_perm, perfil_ocio = PERFIS[vaga]
        media_min = args.permanencia * perfil_perm if estado == "OCUPADA" else args.ociosidade * perfil_ocio
        return agora + aleatorio.expovariate(1 / (media_min * 60))

    estados = {v: aleatorio.choice(_ESTADOS) for v in VAGAS}
    trocas = {v: proxima_troca(v, estados[v]) for v in VAGAS}
    fim = agora + args.minutos * 60 if args.minutos else float("inf")
    fotos = acertos = 0

    print(f"Câmera simulada: 1 foto a cada {args.intervalo:g} s; permanência média "
          f"{args.permanencia:g} min, ociosidade média {args.ociosidade:g} min. Ctrl+C para parar.")
    with httpx.Client(base_url=args.url, timeout=60) as cliente:
        try:
            while agora < fim:
                for vaga in VAGAS:
                    while trocas[vaga] <= agora:
                        estados[vaga] = "LIVRE" if estados[vaga] == "OCUPADA" else "OCUPADA"
                        trocas[vaga] = proxima_troca(vaga, estados[vaga])

                dados = variar(compositor.montar(estados), aleatorio, gerador)
                try:
                    resposta = cliente.post("/prever_ocupacao",
                                            files={"imagem": ("camera.jpg", dados, "image/jpeg")})
                except httpx.HTTPError as erro:
                    print(f"falha ao enviar: {type(erro).__name__}", file=sys.stderr)
                else:
                    fotos += 1
                    vistos = _estados_vistos(resposta)
                    certo = vistos == estados
                    acertos += certo
                    mapa = " ".join(f"{v}:{'X' if estados[v] == 'OCUPADA' else '.'}" for v in VAGAS)
                    print(f"{time.strftime('%H:%M:%S')}  {mapa}  ocupadas={sum(e == 'OCUPADA' for e in estados.values())}"
                          f"  modelo {'ok' if certo else 'DIVERGIU'}  (acerto {acertos}/{fotos})", flush=True)

                time.sleep(args.intervalo)
                agora = time.time()
        except KeyboardInterrupt:
            pass
    print(f"\n{fotos} fotos enviadas; o modelo concordou com o estado simulado em {acertos}.")
    return 0


def _estados_vistos(resposta: httpx.Response) -> dict[str, str] | None:
    if resposta.status_code != 200:
        return None
    corpo = resposta.json()
    largura, altura = 1310, 1600  # tamanho da foto montada (a de exemplo_ocupado)
    deteccoes = [
        {"estado": v["estado"],
         "cx_rel": sum(x for x, _ in v["obb"]) / 4 / largura,
         "cy_rel": sum(y for _, y in v["obb"]) / 4 / altura}
        for v in corpo["vagas"]
    ]
    return atribuir(deteccoes)


if __name__ == "__main__":
    sys.exit(main())
