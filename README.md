# BLU — Serviço de detecção de ocupação de vagas

API que recebe a foto de um estacionamento (uma maquete com 7 vagas) e devolve
o estado de cada vaga, **LIVRE** ou **OCUPADA**. O modelo é um YOLOv8n-OBB
treinado pela equipe e servido com BentoML. O projeto inclui monitoramento
completo: log em arquivo, `/metrics`, Prometheus, Grafana (com um painel do
estacionamento vaga a vaga), alertas por e-mail e análise de drift.

**Navegação:**
[1. Visão geral](#1-visão-geral) ·
[2. Como executar](#2-como-executar) ·
[3. API](#3-api) ·
[4. Monitoramento](#4-monitoramento-av2-parte-1) ·
[5. Estatísticas e drift](#5-estatísticas-de-monitoramento-av2-parte-2) ·
[6. Estrutura](#6-estrutura-do-repositório) ·
[7. Diferenciais](#7-diferenciais) ·
[8. Uso de IA](#8-uso-de-ia) ·
[9. Licença](#9-licença)

**Entregas da AV2:** relatório em [`docs/relatorio_av2.pdf`](docs/relatorio_av2.pdf) ·
manual dos scripts em [`scripts/README.md`](scripts/README.md) · como ler o
`/metrics` em [`docs/metrics.md`](docs/metrics.md).

---

## 1. Visão geral

O serviço apoia duas decisões do Project Charter do BLU:
- **Gestor de mobilidade** (foco principal): ver o padrão de ocupação de uma
  região para decidir sobre ampliação, reorganização ou fiscalização;
- **Motorista:** decidir se vale ir até uma vaga sinalizada como livre.

O serviço só fornece o estado de cada vaga; a decisão é humana. A unidade de
análise é a vaga: o modelo não lê placas nem identifica veículos.

![Painel BLU - Estacionamento com a câmera simulada](docs/img/estacionamento.jpg)

<details>
<summary><b>Arquitetura</b></summary>

```mermaid
flowchart LR
    subgraph entrada["Quem envia imagens"]
        direction TB
        cliente["curl / Swagger"]
        carga["just carga / just av2"]
        camera["just simular<br/>câmera simulada"]
    end

    subgraph servico["Serviço BentoML: porta 3000"]
        direction TB
        middleware["MiddlewareRegistro<br/>request_id + latência"]
        endpoints["/prever_ocupacao<br/>/prever_ocupacao_imagem"]
        modelo["YOLOv8n-OBB<br/>best.pt"]
        metrics["GET /metrics<br/>bentoml_* e blu_*"]
        middleware --> endpoints --> modelo
        endpoints --> metrics
    end

    subgraph monitor["Monitoramento: contêineres"]
        direction TB
        prometheus["Prometheus :9090<br/>histórico 15 dias + regras de alerta"]
        grafana["Grafana :3001<br/>3 dashboards"]
        alertmanager["Alertmanager :9093"]
        mailpit["Mailpit :8025<br/>e-mail local"]
        drift["Exportador de drift :9101<br/>KS, PSI, percentis"]
        vagas["Exportador de estacionamento :9102<br/>estado de cada vaga"]
        prometheus --> grafana
        drift --> prometheus
        vagas --> prometheus
        prometheus --> alertmanager --> mailpit
    end

    log[("logs/inferencias.jsonl<br/>1 linha por pedido")]

    cliente --> middleware
    carga --> middleware
    camera --> middleware
    middleware --> log
    log --> drift
    log --> vagas
    metrics --> prometheus
```

</details>

<details>
<summary><b>O caminho de um pedido</b></summary>

1. O cliente envia a foto em `POST /prever_ocupacao` (ou `_imagem`), campo
   `imagem`, `multipart/form-data`.
2. O `MiddlewareRegistro` cria um `request_id` e começa a medir o tempo.
3. O BentoML abre a imagem. Se não for imagem, responde **400** (o pedido
   ainda vai para o log).
4. O endpoint mede a imagem (luminância, nitidez, histograma), roda o modelo,
   aplica a regra de negócio (`vaga` → LIVRE, `carro` → OCUPADA) e atualiza
   as métricas `blu_*`.
5. A resposta volta com o cabeçalho `X-Request-ID`.
6. O middleware grava **uma linha** em `logs/inferencias.jsonl` com o que
   entrou, o que saiu, o status e a latência.
7. O Prometheus coleta o `/metrics` a cada 5 s, avalia as regras de alerta e,
   se a câmera parecer com defeito, o Alertmanager manda um e-mail.
8. Dois exportadores leem o log: o de **estacionamento** associa cada
   detecção a uma das 7 vagas pela posição na foto e acompanha o estado de
   cada vaga (permanência, ociosidade, giro); o de **drift** calcula KS, PSI
   e percentis. O Grafana mostra os dois.

</details>

<details>
<summary><b>Onde cada informação fica e por quanto tempo</b></summary>

| Onde | O que guarda | Retenção |
|---|---|---|
| `logs/inferencias.jsonl` | cada pedido: entrada, saída, status, latência | 6 arquivos de 10 MB (~25 mil pedidos) |
| `GET /metrics` | contadores e histogramas desde que o serviço subiu | zera ao reiniciar |
| Prometheus | o `/metrics` a cada 5 s | 15 dias (volume `prometheus-dados`) |
| Grafana | nada; consulta o Prometheus | — |
| `estatisticas/` | respostas e relatório da AV2 (CSV, PNG, MD) | versionado no git |

</details>

<details>
<summary><b>O modelo</b></summary>

- **YOLOv8n-OBB** (caixas orientadas), ultralytics `8.4.60`, a partir dos pesos
  pré-treinados `yolov8n-obb.pt`.
- Fine-tuning pela equipe, em CPU, com 245 fotos da maquete
  (`train-maquete/`), 2 classes: `0: vaga` → LIVRE e `1: carro` → OCUPADA. O
  modelo já classifica o estado da vaga; o serviço só traduz a classe
  (`src/blu_service/logic.py`).
- `best.pt` é versionado. Os datasets (`train-maquete/`, `valid-maquete/`)
  não são, por tamanho. **Atenção:** as 25 imagens de `valid-maquete/` são as
  mesmas de `train-maquete/`, então a validação não mediu generalização.

</details>

---

## 2. Como executar

**Pré-requisitos:** `git`, **Python 3.11+** e **Docker** (para o modo
recomendado).

```bash
git clone <url-do-repositorio>
cd BLU-MLOPS
python -m pip install -r requirements.txt   # instala o uv
uv sync                                     # cria o .venv e instala tudo (inclui o just)
```

Todos os comandos abaixo usam `uv run just <receita>`. Com o `.venv` ativado,
basta `just <receita>`. Cada receita é um atalho para um comando do
[`justfile`](justfile).

### Subir tudo em contêiner (recomendado)

```bash
uv run just docker   # gera a imagem do serviço (1ª vez ou se o código mudar; alguns minutos)
uv run just up       # sobe os 6 contêineres
uv run just down     # derruba (o histórico do Prometheus fica no volume)
```

| Endereço | O que é |
|---|---|
| http://localhost:3000 | serviço e Swagger |
| http://localhost:3001 | Grafana: **BLU - Estacionamento** (inicial), **BLU - Monitoramento (técnico)** e **BLU - Estatísticas (AV2)** (sem login; admin/admin para editar) |
| http://localhost:9090 | Prometheus (`/targets`, `/alerts`) |
| http://localhost:9093 | Alertmanager |
| http://localhost:8025 | Mailpit, onde chegam os e-mails de alerta |
| http://localhost:9101/metrics | exportador de drift |
| http://localhost:9102/metrics | exportador de estacionamento |

O log do serviço aparece em `logs/inferencias.jsonl`, na pasta do repositório.

<details>
<summary><b>Rodar o serviço sem Docker</b></summary>

```bash
uv run just serve        # serviço na porta 3000
uv run just monitor-up   # só o monitoramento em contêiner
```

O Swagger fica disponível quando o log mostrar `Service blu_service
initialized`. Não rode este modo junto com o `just up`: os dois usam a
porta 3000.

</details>

<details>
<summary><b>Testar a API: três casos de sucesso e um de erro</b></summary>

As três fotos de `samples/` mostram a maquete inteira vista de cima, como a
câmera fixa veria.

```bash
# Linux / macOS / Git Bash (no PowerShell, use curl.exe no lugar de curl)
curl -X POST http://localhost:3000/prever_ocupacao -F "imagem=@samples/exemplo_livre.jpg;type=image/jpeg"
curl -X POST http://localhost:3000/prever_ocupacao -F "imagem=@samples/exemplo_ocupado.jpg;type=image/jpeg"
curl -X POST http://localhost:3000/prever_ocupacao -F "imagem=@samples/exemplo_misto.jpeg;type=image/jpeg"
curl -i -X POST http://localhost:3000/prever_ocupacao -F "imagem=@samples/arquivo_invalido.txt;type=text/plain"
```

| Imagem | Status | livres | ocupadas | Confiança |
|---|---|---:|---:|---|
| `exemplo_livre.jpg` | 200 | 7 | 0 | 0,89 a 0,95 |
| `exemplo_ocupado.jpg` | 200 | 0 | 7 | 0,87 a 0,91 |
| `exemplo_misto.jpeg` | 200 | 3 | 4 | 0,80 a 0,93 |
| `arquivo_invalido.txt` | 400 | — | — | erro `arquivo_invalido` |

No misto, o carro parado na pista não conta, e a vaga com o pedaço de
papelão sai como ocupada. Para rodar tudo de uma vez: `uv run just demo`.

</details>

<details>
<summary><b>Gerar carga e acompanhar o monitoramento</b></summary>

```bash
uv run just carga --n 200 --degradar   # 200 pedidos; 10% inválidos e 30% de imagens degradadas
uv run just planilha                   # foto do /metrics -> docs/analise_metrics.xlsx
uv run just analisar                   # log x referência: KS, PSI e gráficos em analise/
```

Para acompanhar o log enquanto cresce: `tail -f logs/inferencias.jsonl` ou,
no PowerShell, `Get-Content logs\inferencias.jsonl -Wait -Tail 3`. As opções
do `just carga` estão em [`scripts/README.md`](scripts/README.md).

</details>

<details>
<summary><b>Testar os alertas por e-mail</b></summary>

```bash
# simula lente suja: 80% das imagens borradas
uv run just carga --n 70 --intervalo 0.3 --degradar 0.8 --tipo borrada --fracao-erro 0
```

O alerta fica `pending` em http://localhost:9090/alerts, vira `firing` cerca
de 1 minuto depois, e o e-mail `[BLU] ALERTA: ...` chega no Mailpit
(http://localhost:8025). Depois, imagens normais
(`uv run just carga --n 160 --intervalo 0.05 --fracao-erro 0`) geram o e-mail
`[BLU] Resolvido: ...`. Use `--tipo escura` ou `--tipo estourada` para os
outros alertas.

Para mandar a um e-mail real, copie `.env.alertas.example` para
`.env.alertas`, preencha o SMTP (no Gmail, use uma "senha de app") e rode
`uv run just up` de novo.

</details>

<details>
<summary><b>Ver o estacionamento "ao vivo" com a câmera simulada</b></summary>

```bash
uv run just simular   # uma foto da maquete a cada 3 s, com carros chegando e saindo (Ctrl+C para parar)
```

Abra http://localhost:3001 (painel **BLU - Estacionamento**). A situação atual
aparece na hora; permanência, ociosidade e mapas de calor ganham sentido
depois de uns 10 minutos. Não rode `just carga` junto: as fotos sorteadas
misturam estados. Opções em [`scripts/README.md`](scripts/README.md).

</details>

<details>
<summary><b>Rodar as estatísticas da AV2 (percentis, KS e PSI)</b></summary>

Com o serviço no ar (`just up`) e a pasta `train-maquete/` presente:

```bash
uv run just av2
```

Gera as 120 imagens de produção, submete a referência e a produção ao
serviço e monta `estatisticas/relatorio.md` com os gráficos. Enquanto roda, o
painel **BLU - Estatísticas (AV2)** mostra o KS e o PSI mudando ao vivo. Sem
os datasets, `uv run just estatisticas` refaz o relatório a partir dos CSVs
versionados. Detalhes de cada script: [`scripts/README.md`](scripts/README.md).

Espere alguns minutos depois de abrir o Docker Desktop antes de medir
tempos: logo depois de ligar, a latência sai inflada.

</details>

<details>
<summary><b>Todas as receitas do just</b></summary>

| Receita | O que faz |
|---|---|
| `serve` / `demo` | sobe o serviço local / sobe, roda os 3 curls e derruba |
| `test` / `lint` | testes (pytest) / lint (ruff) |
| `docker` / `docker-run` | gera a imagem / roda só o serviço em contêiner |
| `up` / `monitor-up` / `down` | sobe tudo / sobe só o monitoramento / derruba |
| `carga` | gera pedidos de teste |
| `planilha` / `analisar` / `referencia` | planilha do `/metrics` / KS e PSI do log / refaz a referência |
| `simular` | câmera simulada para o painel de estacionamento |
| `gerar-producao` / `submeter` / `estatisticas` / `av2` | estatísticas da AV2 (seção 5) |

</details>

<details>
<summary><b>Problemas comuns</b></summary>

- **`uv` não encontrado:** feche e reabra o terminal. No Linux, adicione
  `~/.local/bin` ao `PATH`.
- **`externally-managed-environment` (Debian/Ubuntu):** use
  `python3 -m pip install --user --break-system-packages -r requirements.txt`
  ou o instalador oficial do uv.
- **`curl` no PowerShell:** use `curl.exe`; `curl` é apelido de
  `Invoke-WebRequest` e não aceita `-F`.
- **Windows: `DLL load failed ... Controle de Aplicativo bloqueou este arquivo`:**
  o Smart App Control bloqueia as DLLs do PyTorch. Rode pelo contêiner
  (`just docker` + `just up`), que é Linux. Desligar o Smart App Control
  também resolve, mas é irreversível.
- **Primeira predição demora alguns segundos:** o modelo é carregado no
  primeiro pedido.

</details>

---

## 3. API

<details>
<summary><b><code>POST /prever_ocupacao</code>: estado das vagas em JSON</b></summary>

**Entrada:** `multipart/form-data`, campo `imagem` (jpeg/png).

**Saída 200:**

```json
{
  "timestamp": "2026-09-21T23:41:00.699576+00:00",
  "modelo": "best.pt (yolov8n-obb, ultralytics)",
  "total_vagas": 7, "livres": 3, "ocupadas": 4, "taxa_ocupacao": 0.5714,
  "vagas": [
    {"id": 0, "estado": "LIVRE", "confianca": 0.9281,
     "obb": [[677.47, 206.92], [682.91, 21.94], [211.26, 8.06], [205.82, 193.05]]}
  ],
  "vagas_descartadas_baixa_confianca": 0
}
```

- `obb`: os 4 cantos da caixa orientada, em pixels.
- Detecções abaixo do limiar de confiança (`BLU_CONF_THRESHOLD`, padrão
  `0.25`) não entram na contagem.

**Erros:**

| Status | Quando | Corpo |
|---|---|---|
| 400 | o arquivo não é imagem | erro de validação do BentoML com `arquivo_invalido` |
| 400 | imagem corrompida (ex.: JPEG truncado) | `{"erro": "arquivo_invalido", "detalhe": "..."}` |
| 503 | modelo indisponível | `{"erro": "modelo_indisponivel", ...}` |

</details>

<details>
<summary><b><code>POST /prever_ocupacao_imagem</code>: imagem anotada</b></summary>

Mesma entrada. Devolve a foto com as vagas desenhadas: verde "LIVRE" e
vermelho "OCUPADA", com a confiança. Usa o mesmo resultado e o mesmo limiar
do endpoint JSON.

```bash
curl -X POST http://localhost:3000/prever_ocupacao_imagem -F "imagem=@samples/exemplo_misto.jpeg;type=image/jpeg" -o resultado_anotado.jpg
```

</details>

---

## 4. Monitoramento (AV2 Parte 1)

O serviço registra o que recebe e devolve num **log em arquivo** e expõe
métricas em **`GET /metrics`**. O Prometheus guarda o histórico, o Grafana
mostra os painéis e o Alertmanager avisa por e-mail quando a câmera parece
com defeito.

![Painel do Grafana durante uma carga com imagens degradadas](docs/img/grafana.png)

<details>
<summary><b>Log em arquivo</b></summary>

- **Arquivo:** `logs/inferencias.jsonl` (JSON Lines, um pedido por linha;
  `pd.read_json(caminho, lines=True)`).
- **Append-only com rotação:** `RotatingFileHandler`. Ao passar de 10 MB vira
  `.1` (até `.5`) e começa um novo. Configurável por `BLU_LOG_MAX_BYTES` e
  `BLU_LOG_BACKUPS`.
- **Todos os pedidos de inferência**, inclusive os recusados com 400. Rotas de
  infraestrutura (`/metrics`, `/docs`...) ficam de fora.
- **Data e hora:** `ts` em ISO 8601 com microssegundos e fuso, mais `ts_unix`.
  O `request_id` também volta no cabeçalho `X-Request-ID`.

Exemplo (encurtado):

```json
{"ts": "2026-11-15T21:27:37.981221-03:00", "ts_unix": 1794788857.981221, "versao_log": 1,
 "request_id": "4fe23922b725484bbef90fe9ee89a760", "endpoint": "/prever_ocupacao", "status_http": 200,
 "latencia_total_ms": 4153.706, "latencia_modelo_ms": 4010.648, "limiar_confianca": 0.25,
 "entrada": {"content_length": 111402, "largura": 1310, "altura": 1600, "luminancia_media": 170.94,
             "fracao_estourada": 0.0003, "nitidez": 320.28, "histograma_l": ["... 256 valores"]},
 "saida": {"total_vagas": 7, "livres": 3, "ocupadas": 4, "taxa_ocupacao": 0.5714,
           "confianca_media": 0.8823, "vagas_divergentes": false, "deteccoes": ["..."]},
 "alertas": [], "erro": null}
```

**Por que estas variáveis (CRISP-DM):** o estado da vaga só é confiável se a
imagem que chega se parece com a do treino e se a resposta se comporta como
esperado.

| Grupo | Variáveis | Para que servem |
|---|---|---|
| Entrada: iluminação | `luminancia_media`, `luminancia_desvio`, `rgb_media`, `fracao_estourada`, `fracao_escura`, `histograma_l` | luz variável (sombra, contraluz) |
| Entrada: qualidade | `nitidez`, `content_length`, `largura`, `altura`, `megapixels` | câmera fora de foco, lente suja, compressão |
| Saída | `total_vagas`, `livres`, `ocupadas`, `taxa_ocupacao`, `confianca_*`, `deteccoes` | ocupação (o negócio) e confiança; 7 vagas fixas: total diferente indica câmera deslocada |
| Operação | `status_http`, `erro`, `latencia_total_ms`, `latencia_modelo_ms`, `modelo`, `limiar_confianca` | erros e tempo de resposta por pedido |
| Diagnóstico | `alertas` | `borrada`, `escura`, `estourada`, `vagas_divergentes` |

</details>

<details>
<summary><b>Nitidez e imagens suspeitas</b></summary>

A **nitidez** é a variância do Laplaciano (numa cópia com 640 px de largura).
O modelo depende das linhas finas das vagas; foco ruim ou lente suja apagam
essas linhas, e a nitidez cai antes de o modelo errar.

Uma imagem é marcada como suspeita quando sai da faixa das 245 fotos de
treino (`referencia/resumo.json`). Os limites são configuráveis pelo `.env`:

| Motivo | Regra | Origem |
|---|---|---|
| `borrada` | nitidez < 15 | p1 da referência |
| `escura` | luminância média < 100 | p1 da referência |
| `estourada` | mais de 1% dos pixels ≥ 250 | máximo da referência: 0,07% |
| `vagas_divergentes` | vagas detectadas ≠ 7 | regra da maquete |

Limitação: compressão JPEG extrema não derruba a nitidez (os blocos criam
bordas). Ela aparece nos bytes por pixel, que também vão para o log.

</details>

<details>
<summary><b><code>/metrics</code> e Prometheus</b></summary>

O `GET /metrics` é o do BentoML (pedidos por endpoint e código HTTP,
histograma de latência), acrescido das séries `blu_*` (nitidez, luminância,
vagas, confiança, ocupação e imagens suspeitas). Como calcular histograma,
boxplot da latência e taxa de erros: [`docs/metrics.md`](docs/metrics.md),
com a planilha [`docs/analise_metrics.xlsx`](docs/analise_metrics.xlsx).

O Prometheus coleta o serviço em `host.docker.internal:3000` (o mesmo alvo
para os dois modos de rodar, para não contar o serviço em dobro) e o
exportador de drift em `estatisticas:9101`.

</details>

<details>
<summary><b>Painéis do Grafana</b></summary>

São três dashboards (`monitoramento/grafana/dashboards/`), com links entre eles
no topo.

**BLU - Estacionamento** (`blu_estacionamento.json`), o painel inicial, com o
que o modelo vê, vaga a vaga:

| Parte | Painéis |
|---|---|
| Situação atual | mapa da maquete com cada vaga verde (livre) ou vermelha (ocupada); vagas livres e ocupadas; medidor da taxa de ocupação; há quanto tempo chegou a última foto; tabela com o estado de cada vaga e há quanto tempo está assim |
| Histórico e operação (período do topo) | ocupação média e pico; tempo médio de permanência e de ociosidade; chegadas (giro) e a vaga mais disputada; ocupação ao longo do tempo; linha do tempo de cada vaga; mapas de calor da maquete (% do tempo ocupada e chegadas por vaga); permanência e ociosidade por vaga |

Para ver o painel com dados, rode `uv run just simular` (seção 2).

**BLU - Monitoramento (técnico)** (`blu.json`), a saúde do serviço e do modelo:

| Painel | O que mostra |
|---|---|
| Cartões | pedidos, erros 4xx, falhas 5xx, p95 estimado, p95 exato e confiança média; p95 vermelho acima de 400 ms |
| Pedidos por segundo | volume por endpoint e status |
| Taxa de erros | 4xx (erro de quem chama) separado de 5xx (falha do serviço) |
| Latência | p50/p95/p99 estimados pelas faixas do histograma × p95 exato |
| Heatmap da latência | a distribuição minuto a minuto |
| Nitidez e luminância | mediana e p10, com a faixa de problema em vermelho |
| Imagens com problema | % das imagens dos últimos 5 min por motivo, com a linha de 30% do alerta |
| Vagas detectadas e confiança | a resposta do modelo ao longo do tempo |

**BLU - Estatísticas (AV2)** (`blu_estatisticas.json`): KS, PSI e percentis
exatos ao vivo (ver [seção 5](#5-estatísticas-de-monitoramento-av2-parte-2)).

</details>

<details>
<summary><b>Alertas por e-mail</b></summary>

Regras em `monitoramento/alertas.yml`, avaliadas pelo Prometheus:

| Alerta | Dispara quando, nos últimos 5 min | Causa provável |
|---|---|---|
| `CameraImagemBorrada` | mais de 30% das imagens com nitidez < 15 | foco, lente suja |
| `CameraImagemEscura` | mais de 30% com luminância < 100 | pouca luz, câmera coberta |
| `CameraImagemEstourada` | mais de 30% com mais de 1% dos pixels estourados | reflexo, sol na lente |

Para não alertar à toa, cada regra exige pelo menos 5 imagens e precisa durar
1 minuto. A regra "vagas ≠ 7" ficou de fora: a referência são fotos de
celular de perto (só 27% mostram as 7 vagas). Vale ativar quando a referência
for refeita com fotos da câmera fixa.

O e-mail vai por padrão para o Mailpit (local, sem conta), com o assunto
`[BLU] ALERTA: ...` ou `[BLU] Resolvido: ...`, o percentual de imagens
afetadas e links para o Grafana.

</details>

<details>
<summary><b>Conjunto de referência e drift do log (<code>just analisar</code>)</b></summary>

`referencia/referencia.jsonl` passa as 245 fotos de treino pelas mesmas
funções do log e pelo modelo; `referencia/resumo.json` traz os percentis de
cada variável. Os dois são versionados (refazer com `just referencia`).

O `just analisar` compara o log com a referência, variável a variável: KS
(`scipy.stats.ks_2samp`), PSI com 10 faixas pelos quantis da referência, e
histograma e boxplot em `analise/`. Com a carga padrão, o PSI aponta drift em
quase tudo, porque as 3 fotos de `samples/` não representam as 245 de treino.

</details>

---

## 5. Estatísticas de monitoramento (AV2 Parte 2)

Pedidos reais ao serviço para medir: os percentis do tempo de resposta de
`POST /prever_ocupacao`, e o drift entre um conjunto de **referência** e um de
**produção** numa variável de entrada (`nitidez`, por KS) e numa de saída
(`ocupadas`, por PSI).

- **Relatório de entrega (2 páginas):** [`docs/relatorio_av2.pdf`](docs/relatorio_av2.pdf)
- **Relatório gerado pelo script:** [`estatisticas/relatorio.md`](estatisticas/relatorio.md)
- **Scripts e manual de uso:** [`scripts/README.md`](scripts/README.md)
- **Como rodar:** `uv run just av2` (ver [seção 2](#2-como-executar))

<details>
<summary><b>Os dois conjuntos</b></summary>

| Conjunto | Imagens | Origem |
|---|---:|---|
| Referência | 245 | fotos de treino do modelo (`train-maquete/images`): celular, de perto |
| Produção | 120 | 40 variações de cada uma das 3 fotos de `samples/` (maquete inteira vista de cima, como a câmera fixa) |

As variações simulam um dia de operação: brilho e contraste, rotação de até
±3°, desfoque leve (e forte em 12 imagens, como lente suja), ruído e JPEG com
qualidade de 60 a 95. Os 365 pedidos voltaram com status 200.

</details>

<details>
<summary><b>Tempo de resposta: p90, p95 e p99</b></summary>

Um pedido por vez, serviço em Docker e CPU, tempo medido no cliente, 3
pedidos de aquecimento descartados.

| Conjunto | n | p50 | p90 | p95 | p99 | máx. | IC 95% do p95 |
|---|---:|---:|---:|---:|---:|---:|---|
| referência | 245 | 76,1 | 109,8 | 125,1 | 144,2 | 261,3 | 116,9 a 132,2 |
| produção | 120 | 78,4 | 116,7 | 126,3 | 136,3 | 138,7 | 116,7 a 132,0 |
| **todos** | **365** | **76,9** | **114,7** | **125,6** | **142,9** | **261,3** | **120,1 a 131,5** |

Valores em ms.

- **SLA atendido com folga:** 95% dos pedidos levaram até 126 ms, cerca de um
  terço de um SLA de exemplo de 400 ms.
- **Cauda curta:** p90 e p99 ficam perto do p95. Com n = 365, o p99 é o 4º ou
  5º maior tempo e varia muito entre rodadas; o p95 é mais estável.
- **Percentil, e não média:** a distribuição é assimétrica à direita; a média
  (82 ms) não diz quantos pedidos passaram de um limite.
- **O estado da máquina pesa:** uma rodada logo após ligar o Docker deu p95 de
  224 ms. Os números acima são de uma segunda rodada, com o ambiente estável.

</details>

<details>
<summary><b>Boxplot e gráfico de violino</b></summary>

![Boxplot e violino do tempo de resposta](estatisticas/latencia_boxplot_violino.png)

- **Boxplot:** caixa estreita (metade dos pedidos entre 71 e 86 ms) e cauda só
  para cima; 14% dos pedidos aparecem como atípicos acima do bigode.
- **O violino mostra o que o boxplot esconde:** os "atípicos" formam um
  segundo grupo, entre 110 e 140 ms. Nesses pedidos o modelo leva o mesmo
  tempo; os ~60 ms extras acontecem fora da inferência, em rajadas. A causa
  provável é disputa de CPU na máquina (não confirmada). **É esse grupo que
  define o p95.**
- **Grupo rápido (~57 ms) só na referência:** as 45 fotos com proporção de 1:2
  ou mais estreita viram uma matriz menor no modelo, e a inferência cai de
  ~52 para 37 ms.

</details>

<details>
<summary><b>Entrada: <code>nitidez</code> (contínua → KS)</b></summary>

| Conjunto | Q1 | mediana | Q3 |
|---|---:|---:|---:|
| referência | 105,0 | 148,9 | 300,9 |
| produção | 141,3 | 221,3 | 311,7 |

**D = 0,253** (D crítico para α = 0,05: 0,151), p-valor = 5·10⁻⁵ → **as
distribuições são diferentes.** As fotos de produção são mais nítidas: a
vista de cima mostra as linhas das 7 vagas por inteiro.

![Nitidez](estatisticas/nitidez.png)

</details>

<details>
<summary><b>Saída: <code>ocupadas</code> (discreta, 0 a 7 → PSI)</b></summary>

`ocupadas` tem 8 valores possíveis, muito abaixo dos 100 que o enunciado usa
como limite para tratar uma variável como contínua; por isso o PSI, com uma
faixa por valor.

| ocupadas | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| referência | 13% | 28% | 36% | 11% | 9% | 2% | 0% | 0% |
| produção | 33% | 0% | 0% | 0% | 33% | 0% | 0% | 33% |

**PSI = 14,4 → drift** (< 0,1 estável; 0,1 a 0,25 moderado; > 0,25 drift). O
número é inflado porque as categorias vazias recebem 10⁻⁶ para o logaritmo
existir; a conclusão não muda.

![Ocupadas](estatisticas/ocupadas.png)

**Interpretação:** o drift vem da diferença de cenário, não de erro do
modelo. As fotos de treino mostram em geral 1 ou 2 vagas; as de produção, a
maquete inteira (0, 4 ou 7 ocupadas, conforme a cena). O modelo deu a mesma
resposta nas 40 variações de cada cena. O próximo passo é refazer a
referência com fotos da câmera fixa.

</details>

<details>
<summary><b>Dashboard ao vivo no Grafana (no lugar do Streamlit)</b></summary>

O contêiner `estatisticas` roda o
[`scripts/exportador_drift.py`](scripts/exportador_drift.py): a cada 10 s, lê
o log, compara os **últimos 100 pedidos** com a referência (KS da nitidez,
PSI de ocupadas), calcula os percentis exatos da latência e publica tudo para
o Prometheus. O painel **BLU - Estatísticas (AV2)** mostra:

- cartões com p95 exato e o veredito "estável" ou "DRIFT" para KS e PSI;
- percentis e um **boxplot da latência ao longo do tempo**;
- KS contra o D crítico e PSI com os limites 0,1 e 0,25;
- quartis da nitidez e distribuição de vagas ocupadas, referência × janela.

| Últimos 100 pedidos vindos de | KS | D crítico | PSI | Painel |
|---|---:|---:|---:|---|
| fotos de referência | 0,118 | 0,161 | 0,019 | estável / estável |
| fotos de produção | 0,311 | 0,161 | 15,3 | DRIFT / DRIFT |

O violino não existe no Grafana; está no relatório. O painel mede a latência
no servidor, e o relatório, no cliente.

</details>

---

## 6. Estrutura do repositório

<details>
<summary><b>Ver a árvore de arquivos</b></summary>

```
src/blu_service/      serviço: service.py (endpoints), model.py, logic.py (regra de negócio),
                      render.py (imagem anotada), monitoramento.py (log, nitidez, métricas blu_*)
tests/                testes (pytest), sem carregar o modelo
scripts/              estatísticas da AV2, câmera simulada, exportadores do Grafana (drift e
                      estacionamento), carga, referência, análise e planilha (ver scripts/README.md)
referencia/           conjunto de referência (245 fotos de treino) e resumo com percentis
estatisticas/         respostas da AV2 (CSV), relatorio.md e gráficos
monitoramento/        prometheus.yml, alertas.yml, alertmanager/, grafana/ (2 dashboards),
                      exportador/ (Dockerfile dos exportadores), grafana/img/ (fundo do mapa)
docs/                 metrics.md, analise_metrics.xlsx, relatorio_av2.pdf (e .html de origem)
samples/              3 fotos de exemplo + 1 arquivo inválido
best.pt               pesos do modelo
bentofile.yaml        build da imagem do BentoML
docker-compose.yml    serviço, Prometheus, Grafana, Alertmanager, Mailpit e exportador
justfile              atalhos (just --list)
requirements.txt      instala só o uv
.env.alertas.example  modelo para mandar os alertas a um e-mail real
```

</details>

---

## 7. Diferenciais

- **Contêiner Docker:** `just docker` gera a imagem do serviço e `just up`
  sobe o serviço com todo o monitoramento. A imagem usa o PyTorch só para CPU,
  bem menor que a versão com GPU.
- Prometheus e Grafana com dois painéis prontos.
- Alertas por e-mail quando as imagens indicam problema na câmera.
- Métrica de nitidez e métricas próprias `blu_*` no `/metrics`.
- KS e PSI calculados ao vivo sobre o log (exportador de drift).
- `X-Request-ID` em cada resposta, ligando o pedido à sua linha no log.
- `ruff` em CI (`.github/workflows/ci.yml`) e testes com pytest.

## 8. Uso de IA

Utilização do Claude Opus 5.5 para criação inicial do esqueleto do código e
correção de erros, e do Copilot do VS Code para verificar o funcionamento de
algumas funcionalidades do projeto.

## 9. Licença

**GNU AGPL v3.0** (ver [LICENSE](LICENSE)): `best.pt` deriva dos pesos
`yolov8n-obb.pt` da ultralytics, distribuídos sob AGPL-3.0.
