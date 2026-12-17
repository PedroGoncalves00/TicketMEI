# TicketMEI

Sistema distribuido de venda de bilhetes implementado no ambito da unidade curricular **Sistemas Distribuidos (MEI), 2026/2027**.

O projeto demonstra uma arquitetura baseada em microsservicos, API Gateway, mensagens assíncronas, resiliencia, observabilidade, Docker Compose, Kubernetes, GitHub Actions e GitOps com Argo CD.

## Arquitetura

```text
Cliente
  |
  v
API Gateway (:8000) ---- Redis (:6379)
  |
  +---- Catalog (:8001)
  |
  +---- Order (:8002) ---- Payment (:8004)
                 |
                 v
              RabbitMQ (:5672)
                 |
                 v
             Notification (:8003)

Prometheus (:9090) <---- metricas dos serviços
Grafana (:3000)     <---- Prometheus
```

- **Catalog**: consulta os eventos e devolve os detalhes disponiveis.
- **API Gateway**: expõe os endpoints publicos, encaminha pedidos e aplica rate limiting por IP com Redis.
- **Order**: cria compras, consulta o Catalog, chama o Payment e envia eventos `OrderCreated` para o RabbitMQ.
- **Payment**: processa pagamentos simulados, persiste pagamentos no SQLite e permite configurar falhas.
- **Notification**: consome `OrderCreated` no RabbitMQ e guarda notificacoes enviadas num SQLite.
- **RabbitMQ**: mensageria duravel entre Order e Notification.
- **Prometheus/Grafana**: recolha e visualizacao de metricas.
- **k6**: testes de carga, smoke tests e verificacao de resiliencia.

## Estrutura do projeto

```text
TicketMEI/
├── api-gateway/       API Gateway, proxy e rate limiter
├── catalog/           API de eventos
├── order/             Compras, circuit breaker e outbox
├── payment/           Processamento simulado de pagamentos
├── notification/      Consumidor RabbitMQ e notificacoes
├── prometheus/        Configuracao de scraping
├── grafana/           Datasource e dashboards provisionados
├── k6/                Scripts de carga e smoke tests
├── tests/             Testes pytest
├── scripts/           Testes de integracao e automatizacao
├── k8s/               Manifestos Kubernetes e Argo CD
├── rabbitmq/          Dockerfile da imagem RabbitMQ
├── .github/workflows/ Pipelines CI/CD
├── docker-compose.yml Ambiente Docker local
└── .env.example       Exemplo de configuracoes locais
```

## Requisitos

### Execucao com Docker Compose

- Docker Desktop com Linux containers
- Docker Compose v2
- PowerShell no Windows
- k6 usa a imagem Docker incluida no Compose; nao precisa de instalacao local

Para confirmar a instalacao:

```powershell
docker --version
docker compose version
```

### Execucao dos testes Python localmente

- Python 3.12
- pip

## Inicio rapido com Docker Compose

Na raiz do repositorio:

```powershell
docker compose config
docker compose up -d --build
docker compose ps
```

A primeira execução pode demorar enquanto descarrega imagens e instala dependencias Python.

Parar os serviços sem apagar volumes:

```powershell
docker compose down
```

Parar os serviços e apagar os dados persistentes do ambiente Compose:

```powershell
docker compose down -v --remove-orphans
```

## Endpoints

| Serviço | URL local | Funcao |
|---|---|---|
| API Gateway | http://localhost:8000 | Endereco publico da aplicacao |
| Catalog | http://localhost:8001 | API direta de eventos |
| Order | http://localhost:8002 | API direta de compras |
| Notification | http://localhost:8003 | Consultas de notificacoes |
| Payment | http://localhost:8004 | API direta de pagamentos |
| Prometheus | http://localhost:9090 | Targets e consultas PromQL |
| Grafana | http://localhost:3000 | Dashboards (`admin` / `admin`) |
| RabbitMQ | http://localhost:15672 | Interface de gestao |
| RabbitMQ metrics | http://localhost:15692/metrics | Metricas RabbitMQ |
| Redis | localhost:6379 | Limite de pedidos por IP |

### Operacoes principais

Listar eventos:

```powershell
curl.exe -i http://localhost:8000/events
```

Consultar um evento:

```powershell
curl.exe -i http://localhost:8000/events/evt-101
```

Criar uma compra:

```powershell
$body = @{
  customer_id = "customer-1"
  event_id = "evt-101"
  quantity = 2
  email = "customer@example.com"
} | ConvertTo-Json

curl.exe -i -X POST http://localhost:8000/orders `
  -H "Content-Type: application/json" `
  -d $body
```

A quantidade permitida vai de 1 a 4. Campos vazios, email invalido e eventos inexistentes são rejeitados.

Consultar uma compra:

```powershell
curl.exe -i http://localhost:8000/orders/<ORDER_ID>
```

Consultar uma notificacao:

```powershell
curl.exe -i http://localhost:8003/notifications/<ORDER_ID>
```

O fluxo de uma compra confirmada deve terminar com a notificacao no estado `SENT`.

## Configuracao

O ficheiro `.env.example` contem credenciais de demonstracao. O Compose atual usa valores seguros para o ambiente local diretamente no ficheiro; nao publica estas credenciais em ambientes reais.

Configuracoes importantes do Gateway:

| Variavel | Valor Compose | Descricao |
|---|---|---|
| `RATE_LIMIT_REQUESTS` | `5` | Pedidos permitidos por janela |
| `RATE_LIMIT_WINDOW` | `1` | Janela em segundos |
| `CATALOG_URL` | `http://catalog:8001` | URL interna do Catalog |
| `ORDER_URL` | `http://order:8002` | URL interna do Order |
| `REDIS_URL` | `redis://redis:6379/0` | Ligacao ao Redis |

Configuracoes importantes do Circuit Breaker do Order:

| Variavel | Valor Compose | Descricao |
|---|---|---|
| `CB_FAILURE_THRESHOLD` | `5` | Falhas consecutivas antes de abrir |
| `CB_RECOVERY_TIMEOUT` | `15` | Segundos em OPEN antes de HALF-OPEN |
| `CB_REQUEST_TIMEOUT` | `1` | Timeout de cada pedido ao Payment |
| `CB_MAX_RETRIES` | `2` | Numero de retries adicionais |

Para alterar as falhas do Payment durante uma demonstracao:

```powershell
$faults = @{
  error_rate = 100
  latency_seconds = 2
} | ConvertTo-Json

curl.exe -i -X POST http://localhost:8004/payments/configure-faults `
  -H "Content-Type: application/json" `
  -d $faults
```

O `error_rate` pode ser uma probabilidade entre `0` e `1` ou uma percentagem entre `0` e `100`.

## Testes Python

Instalar todas as dependencias e executar os testes:

```powershell
python -m pip install --upgrade pip
python -m pip install `
  -r catalog/requirements.txt `
  -r api-gateway/requirements.txt `
  -r order/requirements.txt `
  -r notification/requirements.txt `
  -r payment/requirements.txt `
  pytest

python -m pytest -q tests
```

Os testes cobrem Catalog, Gateway, Rate Limiter, circuit breaker, fluxo de compras, pagamentos, notificacoes e persistencia.

## Teste de integracao completo

Com o Compose iniciado:

```powershell
python scripts/e2e_phase2.py
```

Este teste verifica eventos, criacao de uma compra, persistencia da compra, entrega via RabbitMQ, notificacao `SENT` e endpoints de metricas.

## Testes k6

Executar smoke test simples:

```powershell
docker compose --profile testing run --rm k6 run smoke-test.js
```

Testar o fluxo de compras:

```powershell
docker compose --profile testing run --rm k6 run smoke-order.js
```

Testar carga geral:

```powershell
docker compose --profile testing run --rm k6 run load-test.js
```

Outros scripts disponiveis:

| Script | Objetivo |
|---|---|
| `circuit-breaker-test.js` | Ver comportamento de falha e recuperacao do circuito |
| `payment-test.js` | Exercer o servico Payment |
| `rate-limit-test.js` | Verificar respostas HTTP `429` |
| `load-order.js` | Gerar carga no fluxo de compras |

O teste de carga longo pode consumir muitos recursos; use-o apenas quando tiver Docker Desktop com capacidade suficiente.

## Observabilidade

### Prometheus

Abrir http://localhost:9090/targets. Os targets do Catalog, Gateway, Order, Payment, Notification e RabbitMQ devem aparecer como `UP`.

Consultas PromQL uteis:

```promql
sum(rate(gateway_requests_total[1m]))
```

```promql
histogram_quantile(0.95,
  sum(rate(gateway_request_duration_seconds_bucket[1m])) by (le)
)
```

```promql
circuit_breaker_state
```

```promql
sum(rate(payment_requests_total[1m])) by (http_status)
```

### Grafana

Abrir http://localhost:3000 e iniciar sessao com `admin` / `admin`.

Os datasources e dashboards sao provisionados a partir de `grafana/provisioning/` e `grafana/dashboards/`.

## Kubernetes

Os manifestos encontram-se em `k8s/`. Para instalar num cluster local com `kubectl` configurado:

```powershell
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/
kubectl get all -n ticketmei
```

Verificar a disponibilidade dos pods:

```powershell
kubectl get pods -n ticketmei
kubectl get deployments -n ticketmei
kubectl get services -n ticketmei
```

Consultar logs:

```powershell
kubectl logs -n ticketmei deployment/api-gateway
kubectl logs -n ticketmei deployment/order
kubectl logs -n ticketmei deployment/notification
```

Aceder ao Gateway localmente, sem criar um Ingress:

```powershell
kubectl port-forward -n ticketmei service/api-gateway 8000:8000
```

Depois, http://localhost:8000/events fica disponivel.

O ficheiro `k8s/argocd-application.yaml` configura o Argo CD para monitorizar a pasta `k8s/` no branch `main` e sincronizar automaticamente:

```powershell
kubectl apply -f k8s/argocd-application.yaml
```

## CI/CD

As pipelines em `.github/workflows/` executam:

- testes Python;
- validacao do Docker Compose;
- testes de integracao;
- smoke tests k6;
- build e publicacao de imagens no GitHub Container Registry;
- atualizacao das tags dos manifestos Kubernetes.

A pipeline de CD constrói apenas os servicos cujas pastas foram alteradas e publica imagens com o SHA do commit.

Para contribuir:

```powershell
git switch -c feature/nome-da-alteracao
# editar e testar
git add .
git commit -m "feat: descricao da alteracao"
git push -u origin feature/nome-da-alteracao
```

Abrir depois um Pull Request para `main`.

## Resolucao de problemas

### Container nao inicia ou fica unhealthy

```powershell
docker compose ps
docker compose logs --tail=100
docker compose logs --tail=100 api-gateway order payment notification
```

### Reconstruir tudo sem cache

```powershell
docker compose build --no-cache
docker compose up -d --force-recreate
```

### Limpar e recomeçar

```powershell
docker compose down -v --remove-orphans
docker compose up -d --build
```

### O Pedido recebe 502

- confirmar que Catalog, Order ou Payment estão `healthy`;
- verificar `docker compose ps`;
- consultar logs do serviço upstream;
- verificar ligacoes internas na rede `ticketmei-net`.

### O pedido recebe 429

O rate limiter permite 5 pedidos por segundo por IP no Gateway. Esperar a janela expirar ou alterar `RATE_LIMIT_REQUESTS` e `RATE_LIMIT_WINDOW` no Compose.

### Notification fica em PENDING

- confirmar que RabbitMQ esta `healthy`;
- consultar logs de Order e Notification;
- confirmar que a compra foi confirmada;
- aguardar a reconexao periodica dos consumidores RabbitMQ.

### Docker Desktop nao consegue iniciar

- ativar WSL 2;
- selecionar **Linux containers**;
- reiniciar Docker Desktop;
- confirmar que virtualizacao esta ativa no BIOS.

### Erro `failed to connect to the docker API` / `dockerDesktopLinuxEngine`

O Docker CLI nao conseguiu contactar o daemon Linux do Docker Desktop. Inicie o Docker Desktop e espere ate indicar que o motor esta em execucao. Confirme depois no PowerShell:

```powershell
docker context ls
docker info
```

Se `docker context ls` mostrar o contexto `desktop-linux`, mas o contexto ativo for outro, selecione-o:

```powershell
docker context use desktop-linux
docker info
```

Se o Docker Desktop estiver aberto mas o erro persistir, confirme que esta a usar **Linux containers** e que a integracao WSL 2 esta ativa nas definicoes do Docker Desktop. Quando `docker info` conseguir apresentar informacao do servidor, tente novamente:

```powershell
docker compose up -d --build
```

## Credenciais de demonstracao

Estas credenciais existem apenas para ambiente local:

| Recurso | Utilizador | Password |
|---|---|---|
| Grafana | `admin` | `admin` |
| RabbitMQ | `ticketmei` | `ticketmei_dev` |

Nao devem ser reutilizadas em ambientes publicados ou de producao.

## Registo de utilização de IA 

Foi utilizado **ChatGPT (OpenAI)** para auxiliar a organização do trabalho, a preparação de código inicial dos serviços API Gateway e Catalog, os testes automatizados, os ficheiros de infraestrutura, o dashboard de monitorização e este guia. Os membros do grupo reveram, executaram e validaram todas as contribuições antes de as entregar. Os ficheiros de eventos e o teste de carga original foram fornecidos pela professora e reaproveitados. O enunciado identifica o Google Gemini como ferramenta usada na preparação dos materiais iniciais.