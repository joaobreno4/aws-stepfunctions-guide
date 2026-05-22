# AWS Step Functions — Guia Prático Completo

> Profissional cloud: código pronto para produção, com IaC em 3 formatos, testes e observabilidade.

---

## Estrutura do Projeto

```
aws-stepfunctions-guide/
├── workflows/
│   ├── 01-hello-world.json            # Todos os tipos básicos de State
│   ├── 02-file-processing.json        # Validação + Lambda + DynamoDB + SNS
│   └── 03-parallel-orchestration.json # Map paralelo, timeout, fallback
├── lambdas/
│   ├── validar_arquivo.py             # Validação com S3 e CSV
│   ├── processar_arquivo.py           # Processamento com idempotência
│   └── agregar_resultados.py          # Consolidação e relatório
├── infra/
│   ├── cloudformation/stack.yaml      # CloudFormation completo
│   ├── terraform/                     # main.tf + variables + resources + outputs
│   └── cdk/app.py                     # CDK Python com constructs de alto nível
├── monitoring/cloudwatch-queries.md   # Queries, alarmes, dashboard
└── tests/
    ├── test_local.sh                  # CLI AWS para testar end-to-end
    └── test_lambdas.py                # Pytest unitário das Lambdas
```

---

## 1. Conceitos Fundamentais

### Tipos de State

| Tipo     | Uso principal                                    | Cobra por transição? |
|----------|--------------------------------------------------|----------------------|
| `Task`   | Invocar Lambda, DynamoDB, SNS, ECS, SQS, etc.   | Sim                  |
| `Choice` | Bifurcar fluxo baseado em condições              | Não                  |
| `Pass`   | Transformar/repassar dados sem chamar serviço    | Não                  |
| `Wait`   | Pausar por tempo fixo ou até timestamp           | Não                  |
| `Parallel` | Executar branches em paralelo, aguardar todos | Sim (por branch)     |
| `Map`    | Iterar sobre array com execuções paralelas       | Sim (por item)       |
| `Succeed`| Terminar com sucesso                             | Não                  |
| `Fail`   | Terminar com erro explícito                      | Não                  |

### STANDARD vs EXPRESS

| Característica     | Standard                  | Express                     |
|--------------------|---------------------------|-----------------------------|
| Duração máxima     | 1 ano                     | 5 minutos                   |
| Preço              | Por transição de estado   | Por execução + duração      |
| Histórico          | Console + GetHistory API  | CloudWatch Logs apenas      |
| Execução exatamente uma vez | Sim            | Pelo menos uma vez          |
| Ideal para         | Processos long-running    | Alta frequência, IoT, ETL   |

### Integração com Serviços (Resource Patterns)

```json
// 1. Request-Response (não aguarda) — mais rápido, sem retry automático
"Resource": "arn:aws:states:::lambda:invoke",

// 2. .sync (aguarda conclusão) — para Step Functions aninhadas, ECS, Glue
"Resource": "arn:aws:states:::ecs:runTask.sync",

// 3. .waitForTaskToken (aguarda callback) — para aprovações humanas, filas externas
"Resource": "arn:aws:states:::sqs:sendMessage.waitForTaskToken",
"Parameters": {
  "QueueUrl": "...",
  "MessageBody": { "taskToken.$": "$$.Task.Token" }
}
```

---

## 2. Hello World — Executando no Console

### Passo a passo

1. Acesse: **AWS Console → Step Functions → State Machines → Create**
2. Escolha **Standard**, cole o JSON de `workflows/01-hello-world.json`
3. Crie uma Role IAM básica (o console oferece criação automática)
4. Clique **Start Execution** com a entrada:
   ```json
   { "nome": "Maria" }
   ```
5. Observe o fluxo visual no **Graph Inspector**

### Entrada/Saída esperada

```json
// Entrada
{ "nome": "Maria" }

// Output final (estado "Finalizar")
{
  "status": "SUCESSO",
  "resultado": {
    "mensagem": "Olá, Maria! Bem-vindo ao Step Functions.",
    "nivel": "usuario"
  },
  "executadoEm": "2024-01-15T10:00:00.000Z"
}
```

---

## 3. Workflow de Processamento — Deploy e Teste

### Deploy via CloudFormation

```bash
# Empacotar e fazer upload dos artefatos Lambda
aws cloudformation package \
  --template-file infra/cloudformation/stack.yaml \
  --s3-bucket meu-bucket-artefatos \
  --output-template-file infra/cloudformation/stack-packaged.yaml

# Deploy
aws cloudformation deploy \
  --template-file infra/cloudformation/stack-packaged.yaml \
  --stack-name processamento-dev \
  --parameter-overrides \
    Ambiente=dev \
    EmailAlertas=ops@example.com \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1

# Ver outputs
aws cloudformation describe-stacks \
  --stack-name processamento-dev \
  --query 'Stacks[0].Outputs' \
  --output table
```

### Deploy via Terraform

```bash
cd infra/terraform

terraform init
terraform plan -var="email_alertas=ops@example.com" -out=plan.out
terraform apply plan.out

# Ver outputs
terraform output
```

### Deploy via CDK

```bash
cd infra/cdk
pip install -r requirements.txt  # aws-cdk-lib constructs

cdk bootstrap
cdk diff   -c ambiente=dev -c emailAlertas=ops@example.com
cdk deploy -c ambiente=dev -c emailAlertas=ops@example.com
```

---

## 4. Testando o Workflow

```bash
chmod +x tests/test_local.sh

# Validar JSON da State Machine sem deploy
./tests/test_local.sh validar workflows/02-file-processing.json

# Subir arquivo para disparar o workflow automaticamente
export BUCKET_ORIGEM="arquivo-origem-dev-$(aws sts get-caller-identity --query Account --output text)"
./tests/test_local.sh upload

# Executar diretamente e aguardar resultado
export STATE_MACHINE_ARN=$(aws cloudformation describe-stacks \
  --stack-name processamento-dev \
  --query "Stacks[0].Outputs[?OutputKey=='StateMachineArn'].OutputValue" \
  --output text)
./tests/test_local.sh executar

# Listar últimas execuções
./tests/test_local.sh listar

# Rodar testes unitários das Lambdas
pip install pytest boto3
python -m pytest tests/test_lambdas.py -v
```

---

## 5. Boas Práticas de Produção

### Tratamento de Erros

```json
"Retry": [
  {
    "ErrorEquals": ["Lambda.TooManyRequestsException"],
    "IntervalSeconds": 1,
    "MaxAttempts": 5,
    "BackoffRate": 2,
    "JitterStrategy": "FULL"    // evita thundering herd
  },
  {
    "ErrorEquals": ["States.TaskFailed"],
    "IntervalSeconds": 5,
    "MaxAttempts": 2,
    "BackoffRate": 1.5
  }
],
"Catch": [
  {
    "ErrorEquals": ["ErroEspecifico"],
    "ResultPath": "$.erro",     // preserva input original + adiciona erro
    "Next": "TratarErroEspecifico"
  },
  {
    "ErrorEquals": ["States.ALL"],  // captura qualquer erro restante
    "ResultPath": "$.erro",
    "Next": "FalhaGenerica"
  }
]
```

### Idempotência

A função `processar_arquivo.py` demonstra o padrão completo:
1. Calcular chave única baseada no conteúdo (ETag do S3)
2. Antes de processar, verificar se a chave já existe no DynamoDB
3. Se sim, retornar o resultado anterior
4. Registrar resultado com TTL para limpeza automática

Isso garante que re-execuções do Step Functions (por retry ou falha de rede) não dupliquem dados.

### ResultPath — preservar dados entre estados

```json
// ERRADO: substitui toda a entrada
"ResultPath": "$"

// CORRETO: merge do resultado em uma subchave
"ResultPath": "$.resultadoDoEstado"

// Para descartar output (somente efeito colateral)
"ResultPath": null
```

### Variáveis de Contexto ($$.xxx)

```json
// Disponíveis em qualquer state via $$.
"$$.Execution.Id"          // ARN da execução
"$$.Execution.Name"        // nome único (use como ID de correlação)
"$$.Execution.StartTime"   // timestamp ISO 8601
"$$.State.Name"            // nome do state atual
"$$.State.EnteredTime"     // quando entrou neste state
"$$.Map.Item.Index"        // índice atual (dentro de Map)
"$$.Map.Item.Value"        // valor atual (dentro de Map)
"$$.Task.Token"            // token para waitForTaskToken
```

### Versionamento

```bash
# Publicar versão imutável após testes
aws stepfunctions publish-state-machine-version \
  --state-machine-arn "$STATE_MACHINE_ARN" \
  --description "v2: adicionado tratamento de arquivos TSV"

# Criar alias apontando para versão específica (deploy blue/green)
aws stepfunctions create-state-machine-alias \
  --name producao \
  --routing-configuration \
    stateMachineVersionArn="$VERSION_ARN",weight=100

# Canary: 10% na nova versão, 90% na anterior
aws stepfunctions update-state-machine-alias \
  --state-machine-alias-arn "$ALIAS_ARN" \
  --routing-configuration \
    "[{\"stateMachineVersionArn\": \"$V1\", \"weight\": 90},
      {\"stateMachineVersionArn\": \"$V2\", \"weight\": 10}]"
```

### Segurança

- Use **IAM roles com least privilege** — a role do Step Functions só precisa invocar as Lambdas específicas
- Ative **X-Ray** para rastreamento distribuído em produção
- Use **KMS** para criptografar dados sensíveis no estado da execução
- Defina **TimeoutSeconds** em todos os Task states para evitar execuções presas indefinidamente
- Use **HeartbeatSeconds** para detectar Lambdas travadas mais rapidamente que o timeout total

---

## 6. Referências Oficiais AWS

| Recurso                                      | URL                                                                                  |
|----------------------------------------------|--------------------------------------------------------------------------------------|
| Documentação Step Functions                  | https://docs.aws.amazon.com/step-functions/                                          |
| Amazon States Language (ASL) spec            | https://states-language.net/spec.html                                                |
| Integrações com serviços AWS                 | https://docs.aws.amazon.com/step-functions/latest/dg/concepts-service-integrations.html |
| Funções de Intrínsecas (States.Format etc.)  | https://docs.aws.amazon.com/step-functions/latest/dg/amazon-states-language-intrinsic-functions.html |
| Cotas e limites                              | https://docs.aws.amazon.com/step-functions/latest/dg/limits-overview.html            |
| Workshop oficial                             | https://catalog.workshops.aws/stepfunctions/en-US                                    |
| CDK constructs                               | https://docs.aws.amazon.com/cdk/api/v2/python/aws_cdk.aws_stepfunctions.html        |
| Terraform provider                           | https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/sfn_state_machine |
