# Monitoramento — Step Functions + CloudWatch

## Configuração de Logging na State Machine

O Step Functions envia logs para o CloudWatch quando `LoggingConfiguration.Level` está em `ALL`.
Cada execução gera eventos em: `/aws/states/<nome-da-state-machine>`

Tipos de evento nos logs:
- `ExecutionStarted`  — início da execução
- `ExecutionSucceeded` / `ExecutionFailed` / `ExecutionTimedOut` — resultado final
- `TaskStateEntered` / `TaskStateExited` — entrada e saída de cada state
- `TaskFailed` — falha em um task específico

---

## Métricas CloudWatch Nativas (namespace: `AWS/States`)

| Métrica                      | O que indica                              |
|------------------------------|-------------------------------------------|
| `ExecutionsStarted`          | Volume de novas execuções                 |
| `ExecutionsSucceeded`        | Taxa de sucesso                           |
| `ExecutionsFailed`           | Taxa de falha — alerta principal          |
| `ExecutionsTimedOut`         | Execuções que estouraram timeout          |
| `ExecutionThrottled`         | Throttling — ajustar concorrência         |
| `ExecutionTime`              | Duração P50/P90/P99 em milissegundos      |
| `LambdaFunctionsFailed`      | Falhas em tasks Lambda                    |
| `LambdaFunctionsTimedOut`    | Lambda estourou HeartbeatSeconds          |

---

## Alarmes recomendados

```bash
# Alarme: taxa de falha > 5% em 5 minutos
aws cloudwatch put-metric-alarm \
  --alarm-name "sfn-alta-taxa-falha" \
  --namespace "AWS/States" \
  --metric-name ExecutionsFailed \
  --dimensions Name=StateMachineArn,Value=<ARN> \
  --statistic Sum \
  --period 300 \
  --threshold 5 \
  --comparison-operator GreaterThanOrEqualToThreshold \
  --evaluation-periods 1 \
  --alarm-actions <SNS_TOPIC_ARN>

# Alarme: execução muito longa (P95 > 10 min)
aws cloudwatch put-metric-alarm \
  --alarm-name "sfn-execucao-lenta" \
  --namespace "AWS/States" \
  --metric-name ExecutionTime \
  --dimensions Name=StateMachineArn,Value=<ARN> \
  --extended-statistic p95 \
  --period 300 \
  --threshold 600000 \
  --comparison-operator GreaterThanThreshold \
  --evaluation-periods 2 \
  --alarm-actions <SNS_TOPIC_ARN>
```

---

## CloudWatch Logs Insights — Queries Práticas

### 1. Execuções que falharam nas últimas 24h

```
fields @timestamp, execution_arn, status, error, cause
| filter type = "ExecutionFailed"
| sort @timestamp desc
| limit 50
```

### 2. Tempo médio por state (identificar gargalos)

```
fields @timestamp, name, type, duration
| filter type in ["TaskStateExited", "WaitStateExited"]
| stats
    avg(duration) as media_ms,
    max(duration) as max_ms,
    count() as total
  by name
| sort media_ms desc
```

### 3. Erros mais frequentes por tipo

```
fields error, cause
| filter type = "TaskFailed"
| stats count() as ocorrencias by error
| sort ocorrencias desc
| limit 20
```

### 4. Taxa de sucesso vs. falha por hora

```
filter type in ["ExecutionSucceeded", "ExecutionFailed"]
| stats
    sum(type = "ExecutionSucceeded") as sucesso,
    sum(type = "ExecutionFailed") as falha,
    count() as total
  by bin(1h)
| sort @timestamp desc
```

### 5. Execuções com timeout em Lambda

```
fields @timestamp, execution_arn, name, error
| filter type = "TaskFailed" and error in ["States.Timeout", "Lambda.AWSLambdaException"]
| sort @timestamp desc
| limit 100
```

### 6. Rastrear execução específica completa

```
fields @timestamp, type, name, input, output
| filter execution_arn = "arn:aws:states:us-east-1:123456789:execution:minha-sm:exec-id"
| sort @timestamp asc
```

### 7. Identificar retries por state

```
fields @timestamp, name, retryCount
| filter type = "TaskStateEntered" and retryCount > 0
| stats
    avg(retryCount) as media_retries,
    max(retryCount) as max_retries,
    count() as total_retries
  by name
| sort total_retries desc
```

---

## Dashboard CloudFormation

```yaml
# Adicione ao stack.yaml
Dashboard:
  Type: AWS::CloudWatch::Dashboard
  Properties:
    DashboardName: !Sub "StepFunctions-${Ambiente}"
    DashboardBody: !Sub |
      {
        "widgets": [
          {
            "type": "metric",
            "properties": {
              "title": "Execuções por Resultado",
              "metrics": [
                ["AWS/States", "ExecutionsSucceeded", "StateMachineArn", "${StateMachineProcessamento}"],
                [".", "ExecutionsFailed", ".", "."],
                [".", "ExecutionsTimedOut", ".", "."]
              ],
              "period": 300,
              "stat": "Sum",
              "view": "timeSeries"
            }
          },
          {
            "type": "metric",
            "properties": {
              "title": "Duração P50/P95/P99 (ms)",
              "metrics": [
                ["AWS/States", "ExecutionTime", "StateMachineArn", "${StateMachineProcessamento}", {"stat": "p50"}],
                ["...", {"stat": "p95"}],
                ["...", {"stat": "p99"}]
              ],
              "period": 300,
              "view": "timeSeries"
            }
          }
        ]
      }
```

---

## X-Ray — Rastreamento Distribuído

Com `TracingConfiguration.Enabled = true`, o X-Ray cria um mapa de serviço
mostrando cada state → Lambda → DynamoDB/S3 com latência e erros.

```bash
# Ver traces das últimas 2h com erro
aws xray get-trace-summaries \
  --time-range-type EventTime \
  --start-time $(date -d '2 hours ago' +%s) \
  --end-time $(date +%s) \
  --filter-expression 'error = true AND annotation.StateMachine = "processamento-arquivos-dev"'
```
