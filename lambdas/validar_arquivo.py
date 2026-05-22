"""
Lambda: Validação de Arquivo S3
Responsabilidade: verificar se o arquivo existe, tem formato correto e tamanho aceitável.
"""
import json
import boto3
import csv
import io
import os
import logging
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")

TAMANHO_MAXIMO_BYTES = int(os.environ.get("TAMANHO_MAXIMO_MB", 100)) * 1024 * 1024
EXTENSOES_PERMITIDAS = {".csv", ".tsv", ".txt"}
COLUNAS_OBRIGATORIAS = {"id", "nome", "valor", "data"}


def lambda_handler(event, context):
    """
    Entrada esperada:
    {
      "bucket": "meu-bucket",
      "key": "uploads/dados.csv",
      "tamanho": 1048576
    }

    Saída:
    {
      "valido": true,
      "motivo": null,
      "metadados": { "colunas": [...], "encoding": "utf-8", "linhas_amostra": 5 }
    }
    """
    bucket = event["bucket"]
    key = event["key"]
    tamanho = event.get("tamanho", 0)

    logger.info(json.dumps({"acao": "inicio_validacao", "bucket": bucket, "key": key}))

    # 1. Verificar extensão
    extensao = "." + key.rsplit(".", 1)[-1].lower() if "." in key else ""
    if extensao not in EXTENSOES_PERMITIDAS:
        return _resultado_invalido(f"Extensão '{extensao}' não permitida. Aceitas: {EXTENSOES_PERMITIDAS}")

    # 2. Verificar tamanho
    if tamanho > TAMANHO_MAXIMO_BYTES:
        return _resultado_invalido(
            f"Arquivo muito grande: {tamanho / (1024*1024):.1f}MB. Máximo: {TAMANHO_MAXIMO_BYTES / (1024*1024)}MB"
        )

    # 3. Verificar existência e obter metadados do S3
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if e.response["Error"]["Code"] == "404":
            return _resultado_invalido(f"Arquivo não encontrado: s3://{bucket}/{key}")
        raise

    content_type = head.get("ContentType", "")
    etag = head.get("ETag", "").strip('"')

    # 4. Ler amostra para validar colunas (primeiros 8KB)
    try:
        resp = s3.get_object(Bucket=bucket, Key=key, Range="bytes=0-8191")
        amostra = resp["Body"].read().decode("utf-8", errors="replace")
    except ClientError as e:
        return _resultado_invalido(f"Erro ao ler arquivo: {str(e)}")

    # 5. Validar estrutura CSV
    try:
        reader = csv.DictReader(io.StringIO(amostra))
        colunas = reader.fieldnames or []
        linhas = [row for _, row in zip(range(5), reader)]
    except Exception as e:
        return _resultado_invalido(f"Arquivo não é um CSV válido: {str(e)}")

    colunas_set = {c.lower().strip() for c in colunas}
    faltando = COLUNAS_OBRIGATORIAS - colunas_set
    if faltando:
        return _resultado_invalido(f"Colunas obrigatórias ausentes: {faltando}")

    metadados = {
        "colunas": colunas,
        "encoding": "utf-8",
        "linhas_amostra": len(linhas),
        "content_type": content_type,
        "etag": etag,
        "tamanho_bytes": tamanho,
    }

    logger.info(json.dumps({"acao": "validacao_ok", "metadados": metadados}))
    return {"valido": True, "motivo": None, "metadados": metadados}


def _resultado_invalido(motivo: str) -> dict:
    logger.warning(json.dumps({"acao": "validacao_falhou", "motivo": motivo}))
    return {"valido": False, "motivo": motivo, "metadados": {}}
