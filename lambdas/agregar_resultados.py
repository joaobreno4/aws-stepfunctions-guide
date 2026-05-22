"""
Lambda: Agregação de Resultados do Lote
Responsabilidade: consolidar resultados individuais, gerar relatório e persistir no S3.
"""
import json
import os
import io
import csv
import boto3
import logging
from datetime import datetime, timezone

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")
BUCKET_RELATORIOS = os.environ["BUCKET_RELATORIOS"]


def lambda_handler(event, context):
    """
    Entrada:
    {
      "loteId": "lote-20240115-001",
      "totalArquivos": 10,
      "resultados": [
        { "arquivo": "dados1.csv", "registros": 500, "status": "SUCESSO" },
        { "arquivo": "dados2.csv", "status": "FALHOU", "erro": {...} }
      ],
      "executionId": "arn:...",
      "iniciouEm": "2024-01-15T10:00:00Z"
    }
    """
    lote_id = event["loteId"]
    total_arquivos = event["totalArquivos"]
    resultados = event["resultados"]
    execution_id = event["executionId"]
    iniciou_em = event["iniciouEm"]

    # Agregar métricas
    total_sucesso = sum(1 for r in resultados if r.get("status") == "SUCESSO")
    total_falha = sum(1 for r in resultados if r.get("status") == "FALHOU")
    total_registros = sum(r.get("registros", 0) for r in resultados if r.get("status") == "SUCESSO")
    duracao_total_ms = sum(r.get("duracao", 0) for r in resultados)

    agora = datetime.now(timezone.utc)
    conclui_em = agora.isoformat()

    # Gerar relatório CSV
    relatorio_key = f"relatorios/{lote_id}/{agora.strftime('%Y%m%d_%H%M%S')}_relatorio.csv"
    relatorio_url = _gerar_relatorio_csv(
        relatorio_key, lote_id, resultados, iniciou_em, conclui_em
    )

    # Salvar resumo JSON
    resumo_key = f"relatorios/{lote_id}/resumo.json"
    resumo = {
        "loteId": lote_id,
        "totalArquivos": total_arquivos,
        "totalSucesso": total_sucesso,
        "totalFalha": total_falha,
        "totalRegistros": total_registros,
        "duracaoTotalMs": duracao_total_ms,
        "iniciouEm": iniciou_em,
        "concluiuEm": conclui_em,
        "executionId": execution_id,
        "relatorioUrl": relatorio_url,
    }
    s3.put_object(
        Bucket=BUCKET_RELATORIOS,
        Key=resumo_key,
        Body=json.dumps(resumo, ensure_ascii=False, indent=2),
        ContentType="application/json",
    )

    logger.info(json.dumps({"acao": "agregacao_concluida", "loteId": lote_id, "totalRegistros": total_registros}))

    return {
        "totalSucesso": total_sucesso,
        "totalFalha": total_falha,
        "totalRegistros": total_registros,
        "relatorioUrl": relatorio_url,
    }


def _gerar_relatorio_csv(key: str, lote_id: str, resultados: list, inicio: str, fim: str) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=["lote_id", "arquivo", "status", "registros", "duracao_ms", "erro"],
        extrasaction="ignore",
    )
    writer.writeheader()
    for r in resultados:
        writer.writerow({
            "lote_id": lote_id,
            "arquivo": r.get("arquivo", ""),
            "status": r.get("status", ""),
            "registros": r.get("registros", 0),
            "duracao_ms": r.get("duracao", 0),
            "erro": json.dumps(r.get("erro", "")) if r.get("erro") else "",
        })

    s3.put_object(
        Bucket=BUCKET_RELATORIOS,
        Key=key,
        Body=buffer.getvalue().encode("utf-8"),
        ContentType="text/csv",
    )
    return f"s3://{BUCKET_RELATORIOS}/{key}"
