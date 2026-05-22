"""
Lambda: Processamento de Arquivo CSV
Responsabilidade: ler CSV do S3, transformar dados, gravar no DynamoDB em batch.

Erros customizados para o Step Functions tratar diferencialmente:
  - ProcessamentoTemporarioError  → retry automático (transitório)
  - ArquivoCorrompidoError        → sem retry, vai para DLQ/Fail
"""
import json
import csv
import io
import os
import time
import uuid
import logging
import boto3
from decimal import Decimal
from datetime import datetime
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")
TABELA_RESULTADOS = os.environ["TABELA_RESULTADOS"]
BUCKET_DESTINO = os.environ.get("BUCKET_DESTINO", "")


class ProcessamentoTemporarioError(Exception):
    """Erro transitório — Step Functions vai fazer retry."""
    pass


class ArquivoCorrompidoError(Exception):
    """Arquivo não pode ser recuperado — deve ir para Fail."""
    pass


def lambda_handler(event, context):
    """
    Entrada suportada (Direta ou via EventBridge/SFN):
    {
      "bucket": "meu-bucket",
      "key": "uploads/dados.csv",
      "metadados": { "colunas": [...], "etag": "abc123" }
    }

    Saída:
    {
      "registrosProcessados": 1500,
      "registrosComErro": 3,
      "resumo": { "duracao_ms": 2300, "lote_id": "uuid" }
    }
    """
    inicio = time.time()
    
    # Tratamento defensivo de payload para evitar KeyError no Step Functions
    if "detail" in event:
        bucket = event["detail"].get("bucket", {}).get("name")
        key = event["detail"].get("object", {}).get("key")
    else:
        bucket = event.get("bucket")
        key = event.get("key")

    metadados = event.get("metadados", {})

    # Validação de segurança antes de iniciar o S3
    if not bucket or not key:
        raise ValueError(f"Payload inválido enviado para a Lambda. Evento recebido: {json.dumps(event)}")

    logger.info(json.dumps({"acao": "inicio_processamento", "bucket": bucket, "key": key}))

    # Verificar idempotência: já processamos este ETag?
    etag = metadados.get("etag", "")
    if etag and _ja_processado(etag):
        logger.info(json.dumps({"acao": "ja_processado", "etag": etag}))
        return _buscar_resultado_anterior(etag)

    # Ler arquivo completo do S3
    try:
        resp = s3.get_object(Bucket=bucket, Key=key)
        conteudo = resp["Body"].read().decode("utf-8")
    except ClientError as e:
        codigo = e.response["Error"]["Code"]
        if codigo in ("NoSuchKey", "NoSuchBucket"):
            raise ArquivoCorrompidoError(f"Arquivo removido durante processamento: {key}") from e
        raise ProcessamentoTemporarioError(f"Erro S3 transitório: {str(e)}") from e

    # Processar linhas
    tabela = dynamodb.Table(TABELA_RESULTADOS)
    registros_ok = 0
    registros_erro = 0
    lote_id = str(uuid.uuid4())
    batch_items = []

    try:
        reader = csv.DictReader(io.StringIO(conteudo))
    except Exception as e:
        raise ArquivoCorrompidoError(f"CSV inválido: {str(e)}") from e

    for i, linha in enumerate(reader):
        try:
            item = _transformar_linha(linha, lote_id, i)
            batch_items.append(item)
            registros_ok += 1

            # Gravar em batches de 25 (limite do DynamoDB batch_write)
            if len(batch_items) == 25:
                _gravar_batch(tabela, batch_items)
                batch_items = []

        except ValueError as e:
            registros_erro += 1
            logger.warning(json.dumps({"acao": "linha_invalida", "linha": i, "erro": str(e)}))

    # Gravar itens restantes
    if batch_items:
        _gravar_batch(tabela, batch_items)

    duracao_ms = int((time.time() - inicio) * 1000)

    resultado = {
        "registrosProcessados": registros_ok,
        "registrosComErro": registros_erro,
        "resumo": {
            "lote_id": lote_id,
            "arquivo": key,
            "duracao_ms": duracao_ms,
            "etag": etag,
        },
    }

    # Registrar resultado para idempotência futura
    if etag:
        _registrar_resultado(etag, resultado)

    logger.info(json.dumps({"acao": "processamento_concluido", **resultado}))
    return resultado


def _transformar_linha(linha: dict, lote_id: str, indice: int) -> dict:
    """Valida e transforma uma linha do CSV em item DynamoDB."""
    try:
        valor = Decimal(str(linha["valor"]))
    except Exception:
        raise ValueError(f"Campo 'valor' inválido na linha {indice}: '{linha.get('valor')}'")

    return {
        "pk": f"LOTE#{lote_id}",
        "sk": f"ITEM#{indice:06d}",
        "id": linha.get("id", "").strip(),
        "nome": linha.get("nome", "").strip(),
        "valor": valor,
        "data": linha.get("data", "").strip(),
        "processadoEm": datetime.utcnow().isoformat(),
    }


def _gravar_batch(tabela, items: list):
    """Grava batch no DynamoDB com retry em UnprocessedItems."""
    with tabela.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)


def _ja_processado(etag: str) -> bool:
    """Verifica se este ETag já foi processado (idempotência)."""
    tabela = dynamodb.Table(TABELA_RESULTADOS)
    resp = tabela.get_item(Key={"pk": f"IDEMPOTENCIA#{etag}", "sk": "META"})
    return "Item" in resp


def _buscar_resultado_anterior(etag: str) -> dict:
    tabela = dynamodb.Table(TABELA_RESULTADOS)
    resp = tabela.get_item(Key={"pk": f"IDEMPOTENCIA#{etag}", "sk": "META"})
    return json.loads(resp["Item"].get("resultado", "{}"))


def _registrar_resultado(etag: str, resultado: dict):
    tabela = dynamodb.Table(TABELA_RESULTADOS)
    tabela.put_item(Item={
        "pk": f"IDEMPOTENCIA#{etag}",
        "sk": "META",
        "resultado": json.dumps(resultado),
        "ttl": int(time.time()) + 7 * 24 * 3600,  # expira em 7 dias
    })
