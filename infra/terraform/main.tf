terraform {
  required_version = ">= 1.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
}

# ─────────────────────────────────────────────────────────────────────────────
# DADOS GLOBAIS E MAPEAMENTOS (DATA SOURCES & LOCALS)
# ─────────────────────────────────────────────────────────────────────────────

data "aws_region" "atual" {}

data "aws_caller_identity" "atual" {}

# Definição das Tags locais que os recursos estão buscando
locals {
  common_tags = {
    Ambiente      = var.ambiente
    GerenciadoPor = "terraform"
    Projeto       = "stepfunctions-demo"
  }
}

# Assume Role Policy para o serviço do Lambda
data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

# Assume Role Policy para o serviço do Step Functions
data "aws_iam_policy_document" "sfn_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}

# ─────────────────────────────────────────────────────────────────────────────
# EMPACOTAMENTO DINÂMICO DOS CÓDIGOS DAS LAMBDAS
# ─────────────────────────────────────────────────────────────────────────────

data "archive_file" "validar" {
  type        = "zip"
  source_file = "${path.module}/../../lambdas/validar_arquivo.py"
  output_path = "/tmp/validar_arquivo.zip"
}

data "archive_file" "processar" {
  type        = "zip"
  source_file = "${path.module}/../../lambdas/processar_arquivo.py"
  output_path = "/tmp/processar_arquivo.zip"
}

data "archive_file" "agregar" {
  type        = "zip"
  source_file = "${path.module}/../../lambdas/agregar_resultados.py"
  output_path = "/tmp/agregar_resultados.zip"
}
