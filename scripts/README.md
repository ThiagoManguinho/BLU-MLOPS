# Scripts: manual de uso

Rode tudo a partir da raiz do repositório, com `uv run python scripts/<script>.py`
ou pelo atalho do `just` indicado. Os scripts que falam com o serviço precisam
dele no ar em `http://localhost:3000` (`just up` ou `just serve`).

| Script | Para que serve | Comando |
|---|---|---|
| [`gerar_producao.py`](#gerar_producaopy-conjunto-de-produção) | gera as 120 imagens do conjunto de produção | `just gerar-producao` |
| [`submeter_conjunto.py`](#submeter_conjuntopy-envia-um-conjunto-e-registra-as-respostas) | envia um conjunto ao serviço e grava tempo e respostas | `just submeter <conjunto> <pasta>` |
| [`relatorio_estatisticas.py`](#relatorio_estatisticaspy-relatório) | percentis, boxplot/violino, KS e PSI | `just estatisticas` |
| [`exportador_drift.py`](#exportador_driftpy-ks-psi-e-percentis-ao-vivo) | KS, PSI e percentis ao vivo para o Grafana | contêiner `estatisticas` |
| [`simular_camera.py`](#simular_camerapy-câmera-simulada-just-simular) | câmera simulada para o painel de estacionamento | `just simular` |
| [`exportador_estacionamento.py`](#exportador_estacionamentopy-estado-das-vagas-para-o-grafana) | estado de cada vaga para o Grafana | contêiner `estacionamento` |
| [`gerar_carga.py`](#gerar_cargapy-carga-de-teste-just-carga) | carga de teste, com erros e imagens degradadas | `just carga` |
| [`gerar_referencia.py`](#gerar_referenciapy-conjunto-de-referência-just-referencia) | conjunto de referência a partir das fotos de treino | `just referencia` |
| [`analisar_log.py`](#analisar_logpy-log--referência-just-analisar) | KS e PSI de todas as variáveis do log | `just analisar` |
| [`exportar_metrics.py`](#exportar_metricspy-planilha-do-metrics-just-planilha) | planilha do `/metrics` | `just planilha` |
| `_estatisticas.py`, `_estacionamento.py`, `_leitor_log.py`, `_variaveis.py` | módulos auxiliares, importados pelos scripts acima | — |

## Estatísticas da AV2 (percentis, KS e PSI)

Fluxo completo: `uv run just av2`, que roda os três primeiros scripts abaixo
em ordem.

### `gerar_producao.py`: conjunto de produção

Gera variações realistas das fotos de `samples/`, simulando um dia da câmera
fixa: brilho e contraste, leve rotação e deslocamento, desfoque (forte em 10%,
como lente suja), ruído e compressão JPEG. A semente fixa faz o resultado
sair sempre igual.

```bash
uv run just gerar-producao
uv run python scripts/gerar_producao.py --por-imagem 40 --semente 42
```

| Opção | Padrão | Efeito |
|---|---|---|
| `--origem` | `samples` | pasta com as fotos de partida |
| `--saida` | `dados/producao` | onde gravar as imagens |
| `--por-imagem` | `40` | variações por foto (3 fotos × 40 = 120) |
| `--semente` | `42` | semente do sorteio dos parâmetros |

**Saída:** as imagens em `dados/producao/` e `manifesto.csv`, com a foto de
origem e os parâmetros de cada imagem.

### `submeter_conjunto.py`: envia um conjunto e registra as respostas

Manda cada imagem da pasta, uma por vez, para `POST /prever_ocupacao`. Mede o
tempo de resposta no cliente e busca a `nitidez` de cada pedido no log do
servidor pelo `request_id`.

```bash
uv run just submeter referencia train-maquete/images
uv run just submeter producao dados/producao
```

| Opção | Padrão | Efeito |
|---|---|---|
| `--conjunto` | obrigatório | `referencia` ou `producao` (nome do CSV de saída) |
| `--pasta` | obrigatório | pasta com as imagens (jpg, jpeg, png) |
| `--url` | `http://localhost:3000` | endereço do serviço |
| `--aquecimento` | `3` | pedidos iniciais descartados (o 1º carrega o modelo) |
| `--log` | `logs/inferencias.jsonl` | log do servidor, de onde vem a `nitidez` |
| `--saida` | `estatisticas` | pasta do CSV |

**Saída:** `estatisticas/respostas_<conjunto>.csv`, uma linha por pedido, com
`arquivo`, `request_id`, `status_http`, `tempo_resposta_ms`,
`latencia_servidor_ms`, `nitidez`, `ocupadas`, `livres` e `total_vagas`.

**Aviso "pedidos não foram achados no log":** o serviço não está gravando em
`logs/` desta pasta. Confira se ele foi iniciado a partir da raiz do
repositório, ou indique o log certo com `--log`.

### `relatorio_estatisticas.py`: relatório

Lê os dois CSVs e calcula:
- o resumo não paramétrico do tempo de resposta (quartis, p90, p95, p99,
  máximo, IQR, intervalo de confiança do p95 por bootstrap e comparação com o
  SLA);
- o KS da `nitidez`;
- o PSI de `ocupadas`.

```bash
uv run just estatisticas
uv run python scripts/relatorio_estatisticas.py --sla-ms 400
```

| Opção | Padrão | Efeito |
|---|---|---|
| `--pasta` | `estatisticas` | onde estão os CSVs e onde gravar o relatório |
| `--sla-ms` | `400` | limite do SLA de exemplo para o p95 |

**Saída:** `relatorio.md`, `latencia.png` (histograma),
`latencia_boxplot_violino.png`, `nitidez.png` e `ocupadas.png`. Não precisa
do serviço no ar.

### `exportador_drift.py`: KS, PSI e percentis ao vivo

Roda como serviço, no contêiner `estatisticas` do `docker-compose`. A cada
`BLU_DRIFT_INTERVALO` segundos, lê as linhas novas do log e compara os
últimos `BLU_DRIFT_JANELA` pedidos com a referência. Publica o KS, o PSI e os
percentis da latência em `http://localhost:9101/metrics`, que o Grafana
mostra no painel **BLU - Estatísticas (AV2)**.

Fora do contêiner: `uv run python scripts/exportador_drift.py`.

| Variável de ambiente | Padrão | Efeito |
|---|---|---|
| `BLU_LOG_PATH` | `logs/inferencias.jsonl` | log a acompanhar |
| `BLU_REFERENCIA_CSV` | `estatisticas/respostas_referencia.csv` | referência; se não existir, usa `BLU_REFERENCIA_JSONL` |
| `BLU_REFERENCIA_JSONL` | `referencia/referencia.jsonl` | referência alternativa |
| `BLU_DRIFT_JANELA` | `100` | pedidos comparados com a referência |
| `BLU_DRIFT_INTERVALO` | `10` | segundos entre cálculos |
| `BLU_DRIFT_MINIMO` | `30` | mínimo de pedidos para calcular |
| `BLU_DRIFT_PORTA` | `9101` | porta do `/metrics` |

### `_estatisticas.py`

Funções de cálculo compartilhadas pelo relatório e pelo exportador:
`percentis`, `ic_bootstrap`, `ks`, `ks_critico`, `psi_categorico` e
`leitura_psi`. Testadas em `tests/test_estatisticas.py`.

## Painel de estacionamento

### `simular_camera.py`: câmera simulada (`just simular`)

Simula a câmera fixa: manda uma foto da maquete a cada poucos segundos, com
carros chegando e saindo de cada vaga em tempos aleatórios. As vagas de cima
(A1, A2) giram mais, para os mapas de calor terem diferença.

As fotos são montadas a partir de `exemplo_livre.jpg` e `exemplo_ocupado.jpg`:
a foto vazia é alinhada à cheia pelos cantos das vagas, e cada vaga livre
recebe o recorte da foto vazia. Toda foto passa pelo modelo, e o terminal
mostra se o modelo concordou com o estado simulado.

```bash
uv run just simular                              # até Ctrl+C
uv run just simular --minutos 20 --intervalo 2
```

| Opção | Padrão | Efeito |
|---|---|---|
| `--intervalo` | `3` | segundos entre fotos |
| `--minutos` | `0` | duração (0 = até Ctrl+C) |
| `--permanencia` | `3` | permanência média de um carro, em minutos |
| `--ociosidade` | `2` | tempo médio de uma vaga livre até chegar um carro, em minutos |
| `--samples` | `samples` | pasta das duas fotos de partida |
| `--semente` | aleatória | semente para repetir a mesma simulação |
| `--url` | `http://localhost:3000` | endereço do serviço |

Não rode `just carga` ao mesmo tempo: as fotos sorteadas da carga misturam
estados e geram permanências falsas.

### `exportador_estacionamento.py`: estado das vagas para o Grafana

Roda no contêiner `estacionamento` do `docker-compose`. Lê o log, associa
cada detecção a uma das 7 vagas pela posição na foto e acompanha o estado de
cada vaga. Uma mudança só vale depois de 2 fotos seguidas, para um erro
isolado do modelo não virar uma saída falsa. Publica em
`http://localhost:9102/metrics` o estado de cada vaga, as vagas livres e
ocupadas, a taxa de ocupação, as chegadas, o tempo ocupado e a permanência e
a ociosidade médias. Fotos fora do enquadramento da câmera fixa (como as de
celular de perto) são ignoradas.

| Variável de ambiente | Padrão | Efeito |
|---|---|---|
| `BLU_LOG_PATH` | `logs/inferencias.jsonl` | log a acompanhar |
| `BLU_EST_RELER_MINUTOS` | `30` | ao iniciar, relê só os últimos N minutos do log |
| `BLU_EST_CONFIRMACOES` | `2` | fotos seguidas para aceitar uma mudança de estado |
| `BLU_EST_PAUSA_MAXIMA` | `60` | segundos sem fotos que descartam o intervalo em andamento |
| `BLU_EST_INTERVALO` | `2` | segundos entre leituras do log |
| `BLU_EST_PORTA` | `9102` | porta do `/metrics` |

### `_estacionamento.py` e `_leitor_log.py`

O primeiro tem o mapa das 7 vagas (`CENTROS`), a associação detecção → vaga
(`atribuir`) e o rastreador de estado (`Rastreador`), testados em
`tests/test_estacionamento.py`. O segundo lê o log aos poucos e é usado pelos
dois exportadores.

## Monitoramento (AV2 Parte 1)

### `_variaveis.py`

Lista das variáveis numéricas do log (`VARIAVEIS`: nome, seção da linha e
chave) e a função `valor`, que lê cada uma de uma linha do log. Usado pelo
`gerar_referencia.py` e pelo `analisar_log.py`, para a referência e o log
serem comparados variável a variável. Para monitorar uma variável nova, basta
acrescentá-la a essa lista.

### `gerar_carga.py`: carga de teste (`just carga`)

Envia pedidos aos dois endpoints com as imagens de uma pasta, misturando
arquivos inválidos e, opcionalmente, imagens degradadas no cliente.

```bash
uv run just carga --n 200 --degradar
uv run just carga --n 70 --degradar 0.8 --tipo borrada --fracao-erro 0   # dispara o alerta de imagem borrada
```

| Opção | Padrão | Efeito |
|---|---|---|
| `--n` | `100` | quantidade de pedidos |
| `--intervalo` | `0.2` | segundos entre pedidos |
| `--pasta` | `samples` | pasta das imagens |
| `--fracao-erro` | `0.1` | fração de arquivos inválidos (respostas 400) |
| `--degradar [F]` | desligado (`0.3` se usado sem valor) | fração de imagens degradadas |
| `--tipo` | `todas` | `borrada`, `escura` ou `estourada` |
| `--semente` | aleatória | semente para repetir a mesma carga |
| `--url` | `http://localhost:3000` | endereço do serviço |

### `gerar_referencia.py`: conjunto de referência (`just referencia`)

Passa as fotos de treino pelas mesmas funções do log e pelo modelo, sem
servidor. Precisa de `train-maquete/`.

| Opção | Padrão | Efeito |
|---|---|---|
| `--pasta` | `train-maquete/images` | fotos de referência |
| `--saida` | `referencia` | grava `referencia.jsonl` e `resumo.json` |

### `analisar_log.py`: log × referência (`just analisar`)

KS e PSI de todas as variáveis numéricas do log contra a referência, com
histograma e boxplot de cada uma.

| Opção | Padrão | Efeito |
|---|---|---|
| `--log` | `logs/inferencias.jsonl` | log (inclui os arquivos rotacionados) |
| `--referencia` | `referencia/referencia.jsonl` | referência |
| `--saida` | `analise` | pasta dos gráficos e do `drift.csv` |

### `exportar_metrics.py`: planilha do `/metrics` (`just planilha`)

Tira uma foto do `/metrics` e monta uma planilha com fórmulas para o
histograma, o boxplot da latência e a taxa de erros.

| Opção | Padrão | Efeito |
|---|---|---|
| `--url` | `http://localhost:3000` | endereço do serviço |
| `--saida` | `docs/analise_metrics.xlsx` | planilha gerada (mais o texto bruto em `.metrics.txt`) |
