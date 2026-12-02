"""Testes do mapa de vagas e do rastreamento de estado (painel de estacionamento)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from _estacionamento import CENTROS, VAGAS, Rastreador, atribuir


def _deteccoes(estados: dict[str, str], deslocamento: float = 0.0) -> list[dict]:
    return [
        {"estado": estado, "cx_rel": CENTROS[v][0] + deslocamento, "cy_rel": CENTROS[v][1]}
        for v, estado in estados.items()
    ]


def test_atribui_cada_deteccao_a_sua_vaga():
    estados = {v: ("OCUPADA" if i % 2 else "LIVRE") for i, v in enumerate(VAGAS)}

    assert atribuir(_deteccoes(estados, deslocamento=0.02)) == estados


def test_recusa_foto_fora_do_enquadramento():
    # foto de perto: caixas grandes no meio da imagem, longe das vagas do mapa
    deteccoes = [{"estado": "LIVRE", "cx_rel": 0.5, "cy_rel": y} for y in (0.3, 0.5, 0.7)]

    assert atribuir(deteccoes) is None


def test_recusa_quando_faltam_muitas_vagas():
    estados = {v: "LIVRE" for v in VAGAS[:3]}

    assert atribuir(_deteccoes(estados)) is None


def _sequencia(rastreador, estados_por_tempo):
    for ts, estado in estados_por_tempo:
        rastreador.atualizar(ts, {"A1": estado})


def test_permanencia_e_ociosidade_de_intervalos_completos():
    r = Rastreador(confirmacoes=1)
    # o 1º intervalo (livre até 10 s) não conta: já vinha de antes da observação
    _sequencia(r, [(0, "LIVRE"), (10, "OCUPADA"), (40, "OCUPADA"), (70, "LIVRE"),
                   (90, "OCUPADA")])
    vaga = r.vagas["A1"]

    assert vaga.permanencias == [60]
    assert vaga.ociosidades == [20]
    assert vaga.chegadas == 2
    assert vaga.tempo_ocupada == pytest.approx(60)
    assert vaga.tempo_observado == pytest.approx(90)


def test_erro_isolado_do_modelo_nao_vira_saida():
    r = Rastreador(confirmacoes=2)
    _sequencia(r, [(0, "OCUPADA"), (3, "LIVRE"), (6, "OCUPADA"), (9, "OCUPADA")])

    assert r.vagas["A1"].estado == "OCUPADA"
    assert r.vagas["A1"].chegadas == 0


def test_mudanca_confirmada_usa_o_horario_da_primeira_imagem():
    r = Rastreador(confirmacoes=2)
    _sequencia(r, [(0, "LIVRE"), (5, "OCUPADA"), (8, "OCUPADA")])

    assert r.vagas["A1"].estado == "OCUPADA"
    assert r.vagas["A1"].desde == 5


def test_pausa_longa_descarta_o_intervalo_em_andamento():
    r = Rastreador(confirmacoes=1, pausa_maxima=60)
    _sequencia(r, [(0, "LIVRE"), (10, "OCUPADA"), (500, "LIVRE")])

    assert r.vagas["A1"].permanencias == []
    assert r.vagas["A1"].tempo_observado == pytest.approx(10)
