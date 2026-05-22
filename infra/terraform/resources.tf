# ==============================================================================
# RECURSOS DE INFRAESTRUTURA - PIPELINE DE PROCESSAMENTO SERVERLESS
# Projeto: AWS Step Functions Guide & Lab
# Ambiente: dev
# Gerenciado Por: Terraform
# ==============================================================================

# ------------------------------------------------------------------------------
# 1. ARMAZENAMENTO (S3 BUCKETS)
# ------------------------------------------------------------------------------

resource "aws_s3_bucket" "origem" {
  bucket        = "proc-${var.ambiente}-origem-728723627963"
  force_destroy = true

  tags = merge(local.common_tags, {
    Name = "proc-${var.ambiente}-origem-728723627963"
    Tipo = "Input"
  })
}

resource "aws_s3_bucket_versioning" "origem" {
  bucket = aws_s3_bucket.origem.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "origem" {
  bucket = aws_s3_bucket.origem.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket" "relatorios" {
  bucket        = "proc-${var.ambiente}-relatorios-728723627963"
  force_destroy = true

  tags = merge(local.common_tags, {
    Name = "proc-${var.ambiente}-relatorios-728723627963"
    Tipo = "Output"
  })
}

resource "aws_s3_bucket_lifecycle_configuration" "relatorios" {
  bucket = aws_s3_bucket.relatorios.id

  rule {
    id     = "expirar-relatorios-velhos"
    status = "Enabled"

    expiration {
      days = 30
    }
  }
}

# ------------------------------------------------------------------------------
# 2. PERSISTÊNCIA (DYNAMODB SINGLE-TABLE DESIGN)
# ------------------------------------------------------------------------------

resource "aws_dynamodb_table" "processamentos" {
  name         = "Processamentos-${var.ambiente}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "ttl"
    enabled        = true
  }

  tags = merge(local.common_tags, {
    Name        = "Processamentos-${var.ambiente}"
    DataPattern = "Single-Table-Design"
  })
}

# ------------------------------------------------------------------------------
# 3. COMUNICAÇÃO E ALERTAS (SNS TOPIC & SUBSCRIPTION)
# ------------------------------------------------------------------------------

resource "aws_sns_topic" "alertas" {
  name = "proc-${var.ambiente}-alertas"

  tags = local.common_tags
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alertas.arn
  protocol  = "email"
  endpoint  = var.email_alertas
}

# ------------------------------------------------------------------------------
# 4. COMPUTAÇÃO (LAMBDA FUNCTIONS)
# ------------------------------------------------------------------------------

resource "aws_lambda_function" "validar" {
  filename         = data.archive_file.validar.output_path
  source_code_hash = data.archive_file.validar.output_base64sha256
  function_name    = "proc-${var.ambiente}-validar"
  role             = aws_iam_role.lambda.arn
  handler          = "validar_arquivo.lambda_handler"
  runtime          = "python3.12"
  timeout          = 60
  memory_size      = 128

  tags = local.common_tags
}

resource "aws_lambda_function" "processar" {
  filename         = data.archive_file.processar.output_path
  source_code_hash = data.archive_file.processar.output_base64sha256
  function_name    = "proc-${var.ambiente}-processar"
  role             = aws_iam_role.lambda.arn
  handler          = "processar_arquivo.lambda_handler"
  runtime          = "python3.12"
  timeout          = 900
  memory_size      = 1024

  # Variáveis de ambiente configuradas para o runtime do script Python
  environment {
    variables = {
      TABELA_RESULTADOS = aws_dynamodb_table.processamentos.name
      BUCKET_DESTINO    = aws_s3_bucket.relatorios.id
    }
  }

  tags = local.common_tags
}

resource "aws_lambda_function" "agregar" {
  filename         = data.archive_file.agregar.output_path
  source_code_hash = data.archive_file.agregar.output_base64sha256
  function_name    = "proc-${var.ambiente}-agregar"
  role             = aws_iam_role.lambda.arn
  handler          = "agregar_resultados.lambda_handler"
  runtime          = "python3.12"
  timeout          = 300
  memory_size      = 256

  environment {
    variables = {
      TABELA_PROCESSAMENTOS = aws_dynamodb_table.processamentos.name
      BUCKET_DESTINO        = aws_s3_bucket.relatorios.id
    }
  }

  tags = local.common_tags
}

# ------------------------------------------------------------------------------
# 5. ORQUESTRAÇÃO (AWS STEP FUNCTIONS STATE MACHINE)
# ------------------------------------------------------------------------------

resource "aws_sfn_state_machine" "processamento" {
  name     = "proc-${var.ambiente}-processamento"
  role_arn = aws_iam_role.sfn.arn

  definition = templatefile("${path.module}/../../workflows/02-file-processing.json", {
    ValidarArquivoFunctionArn   = aws_lambda_function.validar.arn
    ProcessarArquivoFunctionArn = aws_lambda_function.processar.arn
    TabelaProcessamentosName    = aws_dynamodb_table.processamentos.name
    TopicArn                    = aws_sns_topic.alertas.arn
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.sfn.arn}:*"
    include_execution_data = true
    level                  = "ALL"
  }

  tags = local.common_tags
}

resource "aws_cloudwatch_log_group" "sfn" {
  name              = "/aws/states/proc-${var.ambiente}-processamento"
  retention_in_days = 7
}

# ------------------------------------------------------------------------------
# 6. GATILHOS (EVENTBRIDGE AUTOMATION RULE)
# ------------------------------------------------------------------------------

resource "aws_cloudwatch_event_rule" "s3_upload" {
  name        = "proc-${var.ambiente}-s3-upload"
  description = "Captura uploads de CSV na pasta uploads/ do S3 de Origem"

  event_pattern = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Created"]
    detail = {
      bucket = {
        name = [aws_s3_bucket.origem.id]
      }
      object = {
        key = [{ prefix = "uploads/" }]
      }
    }
  })

  tags = local.common_tags
}

resource "aws_cloudwatch_event_target" "sfn" {
  rule      = aws_cloudwatch_event_rule.s3_upload.name
  target_id = "DispararStepFunctions"
  arn       = aws_sfn_state_machine.processamento.arn
  role_arn  = aws_iam_role.eventbridge.arn
}

resource "aws_s3_bucket_notification" "origem" {
  bucket      = aws_s3_bucket.origem.id
  eventbridge = true
}

# ------------------------------------------------------------------------------
# 7. PERMISSÕES E PERFIS DE ACESSO (IAM ROLES & POLICIES)
# ------------------------------------------------------------------------------

resource "aws_iam_role" "lambda" {
  name               = "proc-${var.ambiente}-lambda-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "lambda_basic" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "lambda_permissoes" {
  name = "proc-${var.ambiente}-lambda-policy"
  role = aws_iam_role.lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:ListBucket"
        ]
        Resource = [
          aws_s3_bucket.origem.arn,
          "${aws_s3_bucket.origem.arn}/*",
          aws_s3_bucket.relatorios.arn,
          "${aws_s3_bucket.relatorios.arn}/*"
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:PutItem",
          "dynamodb:GetItem",
          "dynamodb:UpdateItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:BatchWriteItem"  # 🚀 CORREÇÃO: Permissão necessária para o batch_writer()
        ]
        Resource = [
          aws_dynamodb_table.processamentos.arn
        ]
      }
    ]
  })
}

resource "aws_iam_role" "sfn" {
  name               = "proc-${var.ambiente}-sfn-role"
  assume_role_policy = data.aws_iam_policy_document.sfn_assume.json
}

resource "aws_iam_role_policy" "sfn_permissoes" {
  name = "proc-${var.ambiente}-sfn-policy"
  role = aws_iam_role.sfn.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "lambda:InvokeFunction"
        ]
        Resource = [
          aws_lambda_function.validar.arn,
          aws_lambda_function.processar.arn,
          aws_lambda_function.agregar.arn
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:PutItem"
        ]
        Resource = [
          aws_dynamodb_table.processamentos.arn
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "sns:Publish"
        ]
        Resource = [
          aws_sns_topic.alertas.arn
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogDelivery",
          "logs:GetLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery",
          "logs:ListLogDeliveries",
          "logs:PutLogEvents",
          "logs:PutResourcePolicy",
          "logs:DescribeResourcePolicies",
          "logs:DescribeLogGroups"
        ]
        Resource = ["*"]
      }
    ]
  })
}

resource "aws_iam_role" "eventbridge" {
  name = "proc-${var.ambiente}-eventbridge-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "events.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "eventbridge" {
  name = "proc-${var.ambiente}-eventbridge-policy"
  role = aws_iam_role.eventbridge.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "states:StartExecution"
        ]
        Resource = [
          aws_sfn_state_machine.processamento.arn
        ]
      }
    ]
  })
}
