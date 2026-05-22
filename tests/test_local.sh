#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# Testes locais e comandos AWS CLI para Step Functions
# Pré-requisitos: aws-cli v2, jq, sam-cli (para Lambda local)
# ─────────────────────────────────────────────────────────────────────────────

set -euo pipefail

STATE_MACHINE_ARN="${STATE_MACHINE_ARN:-arn:aws:states:us-east-1:123456789012:stateMachine:processamento-arquivos-dev}"
BUCKET_ORIGEM="${BUCKET_ORIGEM:-arquivo-origem-dev-123456789012}"
REGION="${AWS_REGION:-us-east-1}"

# ─────────────────────────────────────────────────────────────────────────────
# 1. TESTAR LAMBDA LOCALMENTE (SAM)
# ─────────────────────────────────────────────────────────────────────────────

test_lambda_local() {
  echo "=== Testando Lambda validar_arquivo localmente ==="

  # Evento de teste
  cat > /tmp/evento_validar.json <<'EOF'
{
  "bucket": "meu-bucket-teste",
  "key": "uploads/dados.csv",
  "tamanho": 1048576
}
EOF

  sam local invoke "FuncaoValidar" \
    --event /tmp/evento_validar.json \
    --env-vars /tmp/env_local.json \
    --region "$REGION"
}

# ─────────────────────────────────────────────────────────────────────────────
# 2. EXECUTAR STATE MACHINE MANUALMENTE
# ─────────────────────────────────────────────────────────────────────────────

executar_workflow() {
  echo "=== Iniciando execução da State Machine ==="

  # Entrada que simula evento S3 via EventBridge
  INPUT=$(cat <<'EOF'
{
  "version": "0",
  "source": "aws.s3",
  "detail-type": "Object Created",
  "detail": {
    "bucket": { "name": "arquivo-origem-dev-123456789012" },
    "object": {
      "key": "uploads/dados_teste.csv",
      "size": 524288
    }
  }
}
EOF
)

  EXECUTION_ARN=$(aws stepfunctions start-execution \
    --state-machine-arn "$STATE_MACHINE_ARN" \
    --name "teste-manual-$(date +%Y%m%d-%H%M%S)" \
    --input "$INPUT" \
    --region "$REGION" \
    --query executionArn \
    --output text)

  echo "Execução iniciada: $EXECUTION_ARN"
  echo "$EXECUTION_ARN"
}

# ─────────────────────────────────────────────────────────────────────────────
# 3. AGUARDAR E VERIFICAR RESULTADO
# ─────────────────────────────────────────────────────────────────────────────

aguardar_resultado() {
  local EXECUTION_ARN="$1"
  echo "=== Aguardando conclusão: $EXECUTION_ARN ==="

  for i in {1..30}; do
    STATUS=$(aws stepfunctions describe-execution \
      --execution-arn "$EXECUTION_ARN" \
      --region "$REGION" \
      --query status \
      --output text)

    echo "[$(date +%H:%M:%S)] Status: $STATUS"

    if [[ "$STATUS" == "SUCCEEDED" ]]; then
      echo "SUCESSO!"
      aws stepfunctions describe-execution \
        --execution-arn "$EXECUTION_ARN" \
        --region "$REGION" \
        --query output \
        --output text | jq .
      return 0
    elif [[ "$STATUS" == "FAILED" || "$STATUS" == "TIMED_OUT" || "$STATUS" == "ABORTED" ]]; then
      echo "FALHA: $STATUS"
      aws stepfunctions describe-execution \
        --execution-arn "$EXECUTION_ARN" \
        --region "$REGION" | jq '{status, error: .error, cause: .cause}'
      return 1
    fi
    sleep 5
  done

  echo "Timeout aguardando resultado"
  return 1
}

# ─────────────────────────────────────────────────────────────────────────────
# 4. INSPECIONAR HISTÓRICO DE EVENTOS
# ─────────────────────────────────────────────────────────────────────────────

ver_historico() {
  local EXECUTION_ARN="$1"
  echo "=== Histórico de eventos ==="

  aws stepfunctions get-execution-history \
    --execution-arn "$EXECUTION_ARN" \
    --region "$REGION" \
    --query 'events[*].{
      id: id,
      tipo: type,
      timestamp: timestamp,
      state: taskStateEnteredEventDetails.name,
      erro: taskFailedEventDetails.error
    }' \
    --output table
}

# ─────────────────────────────────────────────────────────────────────────────
# 5. LISTAR EXECUÇÕES RECENTES
# ─────────────────────────────────────────────────────────────────────────────

listar_execucoes() {
  echo "=== Últimas 10 execuções ==="

  aws stepfunctions list-executions \
    --state-machine-arn "$STATE_MACHINE_ARN" \
    --region "$REGION" \
    --max-results 10 \
    --query 'executions[*].{
      nome: name,
      status: status,
      inicio: startDate,
      fim: stopDate
    }' \
    --output table
}

# ─────────────────────────────────────────────────────────────────────────────
# 6. UPLOAD DE ARQUIVO PARA DISPARAR O WORKFLOW
# ─────────────────────────────────────────────────────────────────────────────

upload_arquivo_teste() {
  echo "=== Criando e enviando arquivo CSV de teste ==="

  # Cria CSV de teste
  cat > /tmp/dados_teste.csv <<'EOF'
id,nome,valor,data
1,João Silva,150.50,2024-01-15
2,Maria Santos,200.00,2024-01-15
3,Pedro Costa,75.25,2024-01-15
4,Ana Lima,300.00,2024-01-16
5,Carlos Rocha,125.75,2024-01-16
EOF

  aws s3 cp /tmp/dados_teste.csv \
    "s3://${BUCKET_ORIGEM}/uploads/dados_teste_$(date +%Y%m%d_%H%M%S).csv" \
    --region "$REGION"

  echo "Arquivo enviado. EventBridge vai disparar a State Machine em instantes."
}

# ─────────────────────────────────────────────────────────────────────────────
# 7. TESTE COM LOCALSTACK
# ─────────────────────────────────────────────────────────────────────────────

teste_localstack() {
  echo "=== Iniciando LocalStack ==="

  # docker-compose.yml mínimo para LocalStack:
  cat > /tmp/docker-compose-localstack.yml <<'EOF'
version: "3.8"
services:
  localstack:
    image: localstack/localstack:3
    ports:
      - "4566:4566"
    environment:
      - SERVICES=s3,dynamodb,lambda,sns,stepfunctions,events,logs,iam
      - DEBUG=0
      - LAMBDA_EXECUTOR=docker
      - DOCKER_HOST=unix:///var/run/docker.sock
    volumes:
      - "/var/run/docker.sock:/var/run/docker.sock"
      - "./infra/localstack/init:/etc/localstack/init/ready.d"
EOF

  docker compose -f /tmp/docker-compose-localstack.yml up -d

  echo "LocalStack disponível em http://localhost:4566"
  echo "Configure: export AWS_ENDPOINT_URL=http://localhost:4566"
  echo "           export AWS_ACCESS_KEY_ID=test"
  echo "           export AWS_SECRET_ACCESS_KEY=test"
  echo ""
  echo "Então rode: terraform apply -var='ambiente=local'"
  echo "       ou:  aws --endpoint-url=http://localhost:4566 s3 ls"
}

# ─────────────────────────────────────────────────────────────────────────────
# 8. VALIDAR DEFINIÇÃO DA STATE MACHINE
# ─────────────────────────────────────────────────────────────────────────────

validar_definicao() {
  local ARQUIVO="${1:-workflows/02-file-processing.json}"
  echo "=== Validando definição: $ARQUIVO ==="

  # Substitui placeholders para validação
  DEFINICAO=$(sed \
    -e 's/\${ValidarArquivoFunctionArn}/arn:aws:lambda:us-east-1:123456789012:function:validar/g' \
    -e 's/\${ProcessarArquivoFunctionArn}/arn:aws:lambda:us-east-1:123456789012:function:processar/g' \
    -e 's/\${TabelaProcessamentosName}/Processamentos-dev/g' \
    -e 's/\${TopicArn}/arn:aws:sns:us-east-1:123456789012:alertas/g' \
    "$ARQUIVO")

  echo "$DEFINICAO" | python3 -c "import json,sys; json.load(sys.stdin); print('JSON válido!')"

  # Validação via AWS CLI (se conectado)
  aws stepfunctions validate-state-machine-definition \
    --definition "$DEFINICAO" \
    --type STANDARD \
    --region "$REGION" 2>/dev/null \
    && echo "Definição válida pela API AWS!" \
    || echo "(Sem conexão AWS — apenas validação JSON realizada)"
}

# ─────────────────────────────────────────────────────────────────────────────
# MENU PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

case "${1:-help}" in
  "lambda-local")   test_lambda_local ;;
  "executar")
    EXEC=$(executar_workflow)
    aguardar_resultado "$EXEC"
    ver_historico "$EXEC"
    ;;
  "upload")         upload_arquivo_teste ;;
  "listar")         listar_execucoes ;;
  "localstack")     teste_localstack ;;
  "validar")        validar_definicao "${2:-}" ;;
  "historico")      ver_historico "${2:?'Forneça o ARN da execução'}" ;;
  *)
    echo "Uso: $0 <comando> [args]"
    echo ""
    echo "Comandos:"
    echo "  lambda-local   Testa Lambda com SAM CLI local"
    echo "  executar       Inicia execução e aguarda resultado"
    echo "  upload         Faz upload de CSV para disparar workflow"
    echo "  listar         Lista execuções recentes"
    echo "  localstack     Inicia LocalStack com Docker"
    echo "  validar [arq]  Valida JSON da State Machine"
    echo "  historico ARN  Mostra histórico de uma execução"
    ;;
esac
