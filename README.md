# TicketMEI

Sistema distribuído de venda de bilhetes desenvolvido no âmbito da unidade curricular **Sistemas Distribuídos (MEI), 2026/2027**. A Parte II, Fase 2 acrescenta o Inventory e o padrão Saga Orquestrado à arquitetura de microsserviços, com resiliência, observabilidade e GitOps.

## Arquitetura

```text
Cliente -> API Gateway (8000) -> Catalog (8001)
                  |                    ^
                  +-> Redis (6379)     |
                  +-> Order (8002) ----+
                         |---> Inventory (8005)
                         |---> Payment (8004)
                         +---> RabbitMQ (5672) -> Notification (8003)

Prometheus (9090) <- métricas dos serviços
Grafana (3000)    <- Prometheus
```

- **Catalog:** consulta de eventos e preços.
- **API Gateway:** encaminhamento dos pedidos públicos e rate limiting por IP com Redis.
- **Order:** orquestração do checkout, Circuit Breaker, recuperação de Sagas pendentes e outbox persistente.
- **Inventory:** controlo de stock, reservas atómicas, libertação idempotente e prevenção de overbooking.
- **Payment:** pagamentos simulados, persistência SQLite, cancelamento idempotente e injeção de falhas.
- **Notification:** consumo assíncrono de `OrderCreated` e persistência de notificações.
- **RabbitMQ:** transporte dos eventos de encomendas confirmadas.
- **Prometheus/Grafana:** recolha e visualização de métricas.

### Saga Orquestrada

1. O Order valida o pedido e regista uma encomenda pendente.
2. O Inventory tenta reservar os bilhetes. Se não existir stock, a compra é rejeitada sem pagamento nem libertação de uma reserva inexistente.
3. Se a reserva for aceite, o Order solicita o pagamento através do Circuit Breaker.
4. Se o pagamento tiver sucesso, o Order confirma a encomenda e regista o evento na outbox para publicação no RabbitMQ.
5. Se o pagamento falhar, o Order resolve o estado do pagamento e liberta a reserva quando apropriado. Operações incertas podem ficar pendentes para recuperação posterior.

O Inventory utiliza transações SQLite e identificadores de encomenda para garantir atomicidade e idempotência. O estado persistente da Saga permite recuperar operações interrompidas. A Notification recebe apenas eventos de encomendas confirmadas.

## Estrutura do repositório

```text
TicketMEI/
├── api-gateway/       Gateway e rate limiter
├── catalog/           Eventos
├── order/             Saga, Circuit Breaker e outbox
├── inventory/         Stock e reservas
├── payment/           Pagamentos e cancelamentos
├── notification/      Notificações RabbitMQ
├── rabbitmq/          Imagem RabbitMQ local
├── prometheus/        Configuração de scraping
├── grafana/           Dashboards locais e global
├── k6/                Testes de carga e resiliência
├── tests/             Testes pytest
├── scripts/           Integração e auditoria
├── k8s/               Kubernetes local e Argo CD
├── k8s-global/        Manifestos do cluster UMa
├── .github/workflows/ CI/CD
├── docker-compose.yml
└── .env.example
```

## Execução local

Requisitos: Docker Desktop (Linux containers), Docker Compose v2 e Python 3.12 para os testes Python. Os comandos seguintes usam PowerShell. O k6 é fornecido como imagem Docker.

```powershell
docker info
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

Para parar sem eliminar os dados:

```powershell
docker compose down
```

**Atenção:** `docker compose down -v` elimina os volumes e as bases de dados. Não utilizar para repetir testes num ambiente com dados importantes.

### Serviços e endpoints

| Serviço | Endereço local | Função |
|---|---|---|
| API Gateway | http://localhost:8000 | API pública de demonstração |
| Catalog | http://localhost:8001 | Eventos |
| Order | http://localhost:8002 | Encomendas |
| Notification | http://localhost:8003 | Notificações |
| Payment | http://localhost:8004 | Pagamentos |
| Inventory | http://localhost:8005 | Stock e reservas |
| Prometheus | http://localhost:9090 | Métricas |
| Grafana | http://localhost:3000 | Dashboards |
| RabbitMQ | http://localhost:15672 | Gestão local |
| RabbitMQ metrics | http://localhost:15692/metrics | Métricas RabbitMQ |
| Redis | localhost:6379 | Rate limiting |

As portas diretas são disponibilizadas para desenvolvimento e testes locais. No Kubernetes os serviços internos utilizam ClusterIP.

### Operações principais

```powershell
Invoke-RestMethod http://localhost:8000/events
Invoke-RestMethod http://localhost:8000/events/evt-101
```

Preparar stock para um evento de teste (a operação preserva as reservas existentes):

```powershell
Invoke-RestMethod -Method Post http://localhost:8005/inventory/stock -ContentType application/json -Body '{"event_id":"evt-101","total_tickets":100}'
Invoke-RestMethod http://localhost:8005/inventory/evt-101
```

Criar uma compra (quantidade de 1 a 4):

```powershell
$body = @{
    customer_id = 'customer-1'
    event_id = 'evt-101'
    quantity = 2
    email = 'customer@example.com'
} | ConvertTo-Json
$order = Invoke-RestMethod -Method Post http://localhost:8000/orders -ContentType application/json -Body $body
$order
Invoke-RestMethod "http://localhost:8000/orders/$($order.id)"
Invoke-RestMethod "http://localhost:8003/notifications/$($order.id)"
```

A notificação é assíncrona e pode demorar a ficar disponível. Uma compra bem-sucedida deve terminar em `CONFIRMED` e a notificação em `SENT`.

### API do Inventory

| Método | Endpoint | Dados / finalidade |
|---|---|---|
| POST | `/inventory/stock` | `event_id`, `total_tickets` |
| POST | `/inventory/reserve` | `order_id`, `event_id`, `quantity` |
| POST | `/inventory/release` | `order_id` |
| GET | `/inventory/{event_id}` | Stock total e disponível |
| GET | `/health` | Estado do serviço |
| GET | `/metrics` | Métricas Prometheus |

Modelo de stock: `event_id`, `total_tickets`, `available_tickets`. Reservas são identificadas por `order_id`. Não invocar diretamente reserva/libertação num fluxo normal de compra: essa responsabilidade pertence ao Order.

## Configuração e resiliência

| Variável | Valor de demonstração | Função |
|---|---|---|
| `RATE_LIMIT_REQUESTS` | 5 | Pedidos por janela e IP |
| `RATE_LIMIT_WINDOW` | 1 | Janela em segundos |
| `ORDER_PROXY_TIMEOUT` | 90 s | Timeout Gateway–Order |
| `INVENTORY_URL` | `http://inventory:8005` | URL interna |
| `INVENTORY_REQUEST_TIMEOUT` | 30 s | Timeout Order–Inventory |
| `CB_FAILURE_THRESHOLD` | 5 | Limiar de falhas |
| `CB_RECOVERY_TIMEOUT` | 15 s | Recuperação do circuito |
| `CB_REQUEST_TIMEOUT` | 1 s | Timeout de pedido ao Payment |
| `CB_MAX_RETRIES` | 2 | Retries adicionais |

Injetar falhas apenas em ambiente de teste autorizado:

```powershell
Invoke-RestMethod -Method Post http://localhost:8004/payments/configure-faults -ContentType application/json -Body '{"error_rate":1,"latency_seconds":0}'
```

Restaurar o Payment após o teste:

```powershell
Invoke-RestMethod -Method Post http://localhost:8004/payments/configure-faults -ContentType application/json -Body '{"error_rate":0,"latency_seconds":0}'
```

## Testes automatizados

O [guia de testes](tests/README.md) reúne os 41 testes Python, os nove cenários k6 e as ligações para os resultados do GitHub Actions. Consultar também os [ensaios no Kubernetes local](#resultados-no-kubernetes-local) e a [validação no cluster global](#cluster-global-uma).

```powershell
python -m pip install -r catalog/requirements.txt -r api-gateway/requirements.txt -r order/requirements.txt -r notification/requirements.txt -r payment/requirements.txt -r inventory/requirements.txt pytest
python -m pytest -q tests
python scripts/e2e_phase2.py
```

O E2E prepara stock e confirma o fluxo Gateway → Order → Inventory/Payment → RabbitMQ → Notification, bem como os endpoints de métricas.

### Testes k6

```powershell
docker compose --profile testing run --rm k6 run smoke-test.js
docker compose --profile testing run --rm k6 run smoke-order.js
```

Outros scripts: `load-test.js`, `load-order.js`, `payment-test.js`, `rate-limit-test.js`, `circuit-breaker-test.js`.

**Concorrência (1000 VUs, 20 bilhetes):**

```powershell
docker compose --profile testing run --rm k6 run `
  -e BASE_URL=http://api-gateway:8000 `
  -e INVENTORY_URL=http://inventory:8005 `
  -e PAYMENT_URL=http://payment:8004 `
  saga-test.js
```

**Compensações (5 tentativas com falha):**

```powershell
docker compose --profile testing run --rm k6 run `
  -e BASE_URL=http://api-gateway:8000 `
  -e INVENTORY_URL=http://inventory:8005 `
  -e PAYMENT_URL=http://payment:8004 `
  saga-compensation-test.js
```

Os testes usam por defeito `evt-103` e `evt-104`, respetivamente. Devem começar com 20 bilhetes disponíveis e sem reservas anteriores nesses eventos; utilizar dados de teste isolados. Não eliminar volumes de um ambiente com dados importantes. Guardar o `RUN_ID` de cada execução. O teste de concorrência usa IPs simulados distintos no ambiente controlado para isolar o comportamento do checkout do rate limiter.

### Resultados observados em Docker Compose — 17/12/2026

| Indicador | Concorrência | Compensações |
|---|---:|---:|
| VUs máximos | 1000 | 1 |
| Encomendas | 1000 | 5 |
| Confirmadas | 20 | 0 |
| Falhadas/rejeitadas | 980 | 5 |
| Pendentes | 0 | 0 |
| Pagamentos bem-sucedidos | 20 | 0 |
| Reservas ativas | 20 | 0 |
| Reservas libertadas | 0 | 5 |
| Stock final | 0/20 | 20/20 |
| Checks k6 | 100% | 100% |
| Auditoria das três BDs | PASS | PASS |

- Testes Python no GitHub Actions: **41 aprovados**.
- Concorrência: 0 respostas inesperadas; 1000 iterações completas em 61,3 s.
- Latência média das compras confirmadas: 21,02 s; rejeitadas: 42,85 s; compensadas: 201,34 ms.
- As latências foram medidas em cenários com cargas diferentes; a comparação não é uma avaliação sob condições idênticas.
- As 980 rejeições por stock insuficiente não constituem compensações efetivas, pois não houve reserva. As cinco libertações de reservas foram verificadas separadamente.
- O k6 classifica por defeito HTTP 409 e 503 como falhas HTTP, mesmo quando são os resultados funcionais esperados pelos scripts.

### Auditoria de consistência

O script `scripts/validar_saga.py` consulta as três bases de dados via `kubectl`. Deve ser usado após os testes, quando as Sagas estiverem estabilizadas:

```powershell
python scripts/validar_saga.py --namespace ticketmei --event evt-103 --run ID_DO_TESTE --mode burst
python scripts/validar_saga.py --namespace ticketmei --event evt-104 --run ID_DO_TESTE --mode compensation
```

Para Docker Compose, gerar uma cópia temporária com o transporte adaptado:

```powershell
$audit = Get-Content scripts/validar_saga.py -Raw
$audit = $audit -replace '(?m)^    cmd=.*$', "    cmd=['docker','compose','exec','-T',service,'python','-c',code]"
$auditPath = "$env:TEMP\validar_saga_compose.py"
Set-Content -Path $auditPath -Value $audit -Encoding UTF8
python $auditPath --event evt-103 --run ID_DO_TESTE --mode burst
python $auditPath --event evt-104 --run ID_DO_TESTE --mode compensation
```

A auditoria verifica os identificadores das encomendas confirmadas, pagamentos bem-sucedidos e reservas ativas, ausência de pendências e coerência do stock. Os resultados de 17/12/2026 foram obtidos com `RUN_ID` 1797542892454 e 1797543072989.

## Observabilidade

Prometheus: http://localhost:9090/targets. Devem existir sete targets: API Gateway, Catalog, Order, Payment, Notification, Inventory e RabbitMQ.

Métricas das Sagas:

- `saga_transactions_initiated_total`
- `saga_transactions_success_total`
- `saga_transactions_aborted_total`
- `saga_compensations_executed_total{outcome="success"|"failed"}`
- `saga_duration_seconds`
- `inventory_available_tickets`
- `inventory_reservations_total`

Grafana: http://localhost:3000. O dashboard `TicketMEI - Parte II - Fase 2` contém 14 painéis para Sagas, compensações, stock, reservas, latência, encomendas, Circuit Breaker, Payment e outbox. Os dashboards locais são provisionados a partir de `grafana/dashboards/` e `grafana/provisioning/`. O dashboard global encontra-se em `grafana/global/dashboard3.json` e filtra `namespace="grupo03"`.

A taxa de sucesso das compensações só é significativa quando existem compensações no intervalo. As métricas internas de duração das Sagas não são equivalentes à latência HTTP total medida pelo k6; os histogramas também têm resolução limitada pelos buckets.

## Kubernetes e GitOps

### Cluster local

Os manifestos em `k8s/` usam o namespace `ticketmei`. As bases de dados usam PVCs, os serviços de aplicação executam como non-root e os serviços SQLite usam uma réplica e estratégia Recreate. Antes de migrar bases antigas de emptyDir para PVC ou alterar permissões, fazer backup dos dados importantes.

O Argo CD acompanha a branch `main` e o caminho `k8s/`. Num cluster com a aplicação já configurada, utilizar a sincronização GitOps, sem aplicar manualmente os manifestos dos serviços.

```powershell
kubectl config current-context
kubectl get application ticketmei-app -n argocd
kubectl annotate application ticketmei-app -n argocd argocd.argoproj.io/refresh=hard --overwrite
kubectl get pods -n ticketmei
kubectl get pvc -n ticketmei
kubectl get deployments -n ticketmei
kubectl get services -n ticketmei
```

Num cluster local ainda sem a aplicação Argo CD (e com Argo CD instalado), o manifesto de bootstrap é `k8s/argocd-application.yaml`. Confirmar primeiro o contexto e as permissões.

Acesso local ao Gateway, sem conflito com a porta do Compose:

```powershell
kubectl port-forward -n ticketmei service/api-gateway 18000:8000
```

Consultar `http://localhost:18000/events` noutro terminal. Para testes de integração no Kubernetes, abrir também os port-forwards necessários para Inventory, Payment, Notification, Prometheus e Grafana.

### Resultados no Kubernetes local

Em 17/12/2026, o grupo executou os testes de Sagas no contexto `docker-desktop`, namespace `ticketmei`. Cada evento começou com 20 bilhetes disponíveis. A tabela distingue o resultado HTTP de cada tentativa da verificação posterior dos dados.

| Ensaio | Evento | Tentativas | Confirmadas (201) | Sem stock (409) | Indisponível (503) | Resultado k6 | Auditoria das três bases |
|---|---|---:|---:|---:|---:|---|---|
| Concorrência, primeira execução | `evt-103` | 1 000 | 20 | 975 | 5 | Falhou | PASS |
| Concorrência, segunda execução | `evt-102` | 1 000 | 20 | 980 | 0 | Passou | PASS |
| Compensação com falha de pagamento | `evt-104` | 5 | 0 | 0 | 5 | Passou | PASS |

Na primeira execução, o [teste de concorrência](k6/saga-test.js) falhou porque recebeu cinco respostas HTTP 503 inesperadas. A [auditoria](scripts/validar_saga.py) confirmou a consistência dos dados mesmo assim. Na segunda execução, o Job `ticketmei-saga-burst-02` atingiu os valores esperados com 1 000 utilizadores virtuais e uma tentativa de compra por utilizador.

| Verificação após o ensaio | Concorrência (`evt-102`) | Compensação (`evt-104`) |
|---|---:|---:|
| Encomendas pendentes | 0 | 0 |
| Pagamentos bem-sucedidos | 20 | 0 |
| Reservas ativas | 20 | 0 |
| Reservas libertadas | 0 | 5 |
| Bilhetes disponíveis / total | 0/20 | 20/20 |

No `evt-102`, o Inventory rejeitou 980 pedidos antes do pagamento por falta de stock. Esses pedidos nunca chegaram a reservar bilhetes. No [ensaio de compensação](k6/saga-compensation-test.js), o Job `ticketmei-saga-compensation` provocou falhas após a reserva. O sistema libertou as cinco reservas e recuperou todo o stock. Após a recriação dos pods, a repetição da auditoria confirmou a persistência dos dados.

No Grafana local, o [dashboard de Sagas](grafana/dashboards/dashboard3.json) permite comparar as Sagas iniciadas, concluídas e abortadas com as compensações por resultado e o stock de cada evento. Os totais da tabela correspondem a execuções individuais. Os painéis em operações por segundo apresentam taxas.

### Cluster global UMa

Os [manifestos globais](k8s-global/) usam o namespace `grupo03`, armazenamento `nfs-csi`, SQLite em modo DELETE, uma réplica por base de dados, execução sem privilégios de root, NetworkPolicies e ServiceMonitors. A ligação ao RabbitMQ partilhado utiliza os Secrets do grupo.

**Validação de 18/12/2026**

| Componente | Observação |
|---|---|
| Argo CD | A aplicação `grupo03-ticketmei` ficou `Healthy` e `Synced` na revisão [`65db317`](https://github.com/PedroGoncalves00/TicketMEI/commit/65db31713abc1e9ee820c5eeda2ae5da1ddfcd10). A sincronização foi manual. A opção de sincronização automática estava desativada. |
| RabbitMQ | A fila `order_created` do vhost `/grupo03` tinha um consumidor ativo e zero mensagens pendentes no momento da consulta. |
| Grafana e Prometheus | O grupo importou o [dashboard global](grafana/global/dashboard3.json) para a pasta `Grupo03`. Os painéis apresentaram séries de Sagas e compensações filtradas por `namespace="grupo03"`, com taxas a zero no intervalo observado. |

**A compra de ponta a ponta no cluster global ficou por confirmar.** Na segunda tentativa, o Job temporário `ticketmei-compra-grupo03-v2` resolveu os nomes DNS dos seis serviços, mas recebeu `Connection refused` ao consultar os endpoints `/health`. O Job terminou antes de enviar `POST /orders`. O grupo [removeu o manifesto temporário](https://github.com/PedroGoncalves00/TicketMEI/pull/32). Os resultados de compras acima pertencem aos ambientes locais.

## CI/CD e colaboração

Os workflows da Fase 1 e Fase 2 executam testes Python, validação Compose, integração e smoke tests. Os testes completos de Sagas descritos acima foram executados localmente. O workflow `deploy.yml` testa Pull Requests para `dev`/`main` e, em push para `main`, identifica serviços alterados, constrói e publica imagens GHCR com SHA e `latest`, atualizando as referências dos manifestos local e global.

Fluxo: branch de trabalho → Pull Request para `dev` → testes e revisão → Pull Request para `main` → GHCR → atualização dos manifestos → Argo CD. Confirmar o sucesso do build, acesso às imagens e estado dos pods após o merge. A primeira publicação do Inventory pode exigir configurar a visibilidade do pacote ou credenciais de pull autorizadas.

## Resolução de problemas

```powershell
docker compose ps -a
docker compose logs --tail=100 inventory order payment notification api-gateway
```

- **503 Inventory unavailable:** verificar serviço Inventory, configuração `INVENTORY_URL` e health checks.
- **409 stock insuficiente:** rejeição funcional esperada quando não existem bilhetes disponíveis.
- **429:** limite por IP atingido.
- **502:** verificar serviço upstream e os logs do Gateway.
- **Notification ausente:** verificar RabbitMQ, outbox e logs; aguardar a entrega assíncrona.
- **Docker indisponível:** abrir Docker Desktop, verificar `docker context ls`, `docker info` e integração WSL 2.

### Migração dos volumes antigos para non-root

Se o Payment apresentar `attempt to write a readonly database` após a mudança para UID 10001, parar o serviço e fazer backup do volume antes de corrigir permissões. No Compose local, a seguinte operação pontual corrige a propriedade do volume sem apagar a base de dados:

```powershell
docker compose stop payment
docker compose run --rm --no-deps --user 0:0 --entrypoint sh payment -c "chown -R 10001:10001 /data && chmod -R u+rwX /data"
docker compose up -d --wait
docker compose exec payment id
```

Aplicar a outros serviços apenas se os logs confirmarem o mesmo problema. Não utilizar esta operação de root no cluster global sujeito às políticas de segurança da universidade; seguir os procedimentos autorizados de armazenamento.

## Credenciais de demonstração local

Grafana: `admin` / `admin`. RabbitMQ local: `ticketmei` / `ticketmei_dev`. São valores de demonstração, não credenciais de produção. Não reutilizar no ambiente global.

A Fase 3 (consenso Raft) é opcional e não está incluída nesta implementação.
