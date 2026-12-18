# TicketMEI · Guia de testes

O projeto inclui **41 testes Python**, um teste de integração de ponta a ponta, **9 scripts k6** e uma auditoria às bases de dados de Order, Payment e Inventory.

| O que consultar | Onde verificar |
|---|---|
| Código e resultados da integração contínua | [Testes Python](#testes-python) e [execuções do GitHub Actions](#github-actions) |
| Carga, falhas e compensações | [Cenários k6](#cenários-k6) |
| Resultados das Sagas | [Docker Compose](../README.md#resultados-observados-em-docker-compose--17122026) e [Kubernetes local](../README.md#resultados-no-kubernetes-local) |
| Estado do deployment na UMa | [Cluster global UMa](../README.md#cluster-global-uma) |

## GitHub Actions

Na revisão [`a3d956a`](https://github.com/PedroGoncalves00/TicketMEI/commit/a3d956a2693cc19894d71f22fa62c5fee5265c4e), em 18/12/2026, as duas pipelines executaram a mesma bateria de 41 testes Python. Todos passaram. O pytest emitiu um aviso de descontinuação de uma dependência.

| Execução | Validação adicional em Docker Compose | Verificações k6 aprovadas |
|---|---|---:|
| [Fase 1](https://github.com/PedroGoncalves00/TicketMEI/actions/runs/50280689005) | Eventos, métricas e `smoke-test.js` | 468/468 |
| [Fase 2](https://github.com/PedroGoncalves00/TicketMEI/actions/runs/50280689192) | Compra, RabbitMQ, notificação, métricas e `smoke-order.js` | 16/16 |

Os valores da última coluna contam verificações individuais de respostas. A [Fase 1](../.github/workflows/phase1.yml) e a [Fase 2](../.github/workflows/phase2.yml) executam apenas os dois testes curtos do k6. Os ensaios de carga e de compensação têm execuções próprias.

## Testes Python

Executar na raiz do repositório, com Python 3.12 num ambiente virtual.

```powershell
python -m pip install -r catalog/requirements.txt -r api-gateway/requirements.txt -r order/requirements.txt -r notification/requirements.txt -r payment/requirements.txt -r inventory/requirements.txt pytest
python -m pytest -q tests
```

| Ficheiro | Testes | Comportamento verificado |
|---|---:|---|
| [test_catalog.py](test_catalog.py) | 3 | Lista e detalhe dos eventos, ID inexistente e métricas |
| [test_gateway.py](test_gateway.py) | 2 | Encaminhamento para Catalog, métricas e indisponibilidade |
| [test_gateway_phase2.py](test_gateway_phase2.py) | 2 | Rotas de encomendas, métricas e erro de ligação ao Order |
| [test_rate_limiter.py](test_rate_limiter.py) | 1 | Pedido permitido e bloqueio com HTTP 429 e `Retry-After` |
| [test_order.py](test_order.py) | 7 | Criação e consulta, validação, falta de stock, falha e confirmação tardia do pagamento |
| [test_payment.py](test_payment.py) | 8 | Cobrança, persistência, falhas, latência, idempotência, cancelamento e métricas |
| [test_circuit_breaker.py](test_circuit_breaker.py) | 4 | Abertura por erro ou timeout, falha rápida, recuperação e reabertura |
| [test_inventory.py](test_inventory.py) | 7 | Reserva e libertação, concorrência, idempotência, validação e persistência |
| [test_saga_core.py](test_saga_core.py) | 5 | Sucesso, rejeição, circuito aberto, pagamento tardio e recuperação de compensação pendente |
| [test_notification.py](test_notification.py) | 2 | Consumo idempotente, métricas e rejeição de mensagem inválida |
| **Total** | **41** | |

Para repetir apenas os testes de resiliência e coordenação das Sagas, executar `python -m pytest -q tests/test_circuit_breaker.py tests/test_saga_core.py tests/test_order.py`.

## Integração em Docker Compose

Usar uma instância de teste isolada. Estes comandos preparam stock e criam encomendas. Executar na raiz do projeto com o Docker Desktop ativo.

```powershell
docker compose up -d --build --wait
python scripts/e2e_phase2.py
docker compose --profile testing run --rm k6 run smoke-test.js
docker compose --profile testing run --rm k6 run smoke-order.js
```

O [teste de integração](../scripts/e2e_phase2.py) prepara 100 bilhetes para o primeiro evento, compra dois, confirma o preço e o estado `CONFIRMED` e consulta a encomenda. Verifica ainda a rejeição de cinco bilhetes com HTTP 422, aguarda a notificação `SENT` para a mesma encomenda e consulta as métricas dos seis microsserviços e do RabbitMQ.

## Cenários k6

| Script | Cenário | Execução |
|---|---|---|
| [smoke-test.js](../k6/smoke-test.js) | Consulta de eventos com 3 utilizadores virtuais durante 12 s | CI e local |
| [smoke-order.js](../k6/smoke-order.js) | Quatro compras de dois bilhetes e consulta de cada encomenda | CI e local |
| [load-test.js](../k6/load-test.js) | Carga progressiva no catálogo até 500 utilizadores virtuais | Manual |
| [load-order.js](../k6/load-order.js) | Compras concorrentes no `evt-102` com até 10 utilizadores virtuais | Manual |
| [rate-limit-test.js](../k6/rate-limit-test.js) | 15 pedidos/s durante 10 s para observar respostas HTTP 429 | Manual |
| [payment-test.js](../k6/payment-test.js) | Cobranças, injeção de falhas, recuperação, latência, idempotência e métricas | Manual |
| [circuit-breaker-test.js](../k6/circuit-breaker-test.js) | 50 pedidos/s durante 210 s com degradação do Payment durante 120 s | Manual |
| [saga-test.js](../k6/saga-test.js) | 1 000 utilizadores virtuais, uma tentativa por utilizador e 20 bilhetes | Manual |
| [saga-compensation-test.js](../k6/saga-compensation-test.js) | Cinco encomendas com falha de pagamento e verificação do stock após cada tentativa | Manual |

Executar os cenários que alteram o Payment separadamente. Antes de um teste de carga, confirmar que o evento tem stock suficiente para o cenário. Em caso de interrupção, [repor a configuração do Payment](../README.md#configuração-e-resiliência).

## Como interpretar os resultados das Sagas

1. Seguir os [comandos k6](../README.md#testes-k6) com eventos de teste sem reservas anteriores. Guardar o `RUN_ID` que cada execução imprime.
2. Distinguir a rejeição por falta de stock (HTTP 409) da compensação após reserva. Uma resposta HTTP 503, por si só, não prova que o bilhete foi devolvido.
3. Depois de as Sagas estabilizarem, executar a [auditoria](../README.md#auditoria-de-consistência) para o evento, o `RUN_ID` e o modo correspondentes.

O [validador](../scripts/validar_saga.py) compara os identificadores das encomendas confirmadas, dos pagamentos bem-sucedidos e das reservas ativas. Verifica ainda se há encomendas pendentes e se o stock corresponde ao total menos as reservas ativas. Em `compensation`, exige cinco reservas libertadas e os 20 bilhetes disponíveis.

## Utilização de IA

O grupo utilizou o ChatGPT (OpenAI) como apoio na organização do trabalho, no código inicial do API Gateway e do Catalog, nos testes automatizados, na infraestrutura, nos dashboards e na documentação. A professora forneceu os dados dos eventos e o teste de carga original.
