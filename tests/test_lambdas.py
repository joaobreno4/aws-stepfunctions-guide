"""
Testes unitários das funções Lambda.
Execute: python -m pytest tests/test_lambdas.py -v
"""
import json
import pytest
from unittest.mock import patch, MagicMock
from decimal import Decimal
import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../lambdas"))


# ─────────────────────────────────────────────
# validar_arquivo
# ─────────────────────────────────────────────

class TestValidarArquivo:

    @patch("validar_arquivo.s3")
    def test_arquivo_valido(self, mock_s3):
        from validar_arquivo import lambda_handler

        mock_s3.head_object.return_value = {
            "ContentType": "text/csv",
            "ETag": '"abc123"',
        }
        mock_s3.get_object.return_value = {
            "Body": MagicMock(read=lambda: b"id,nome,valor,data\n1,Joao,100.0,2024-01-01\n")
        }

        resultado = lambda_handler(
            {"bucket": "meu-bucket", "key": "uploads/dados.csv", "tamanho": 1000},
            {}
        )

        assert resultado["valido"] is True
        assert resultado["motivo"] is None
        assert "colunas" in resultado["metadados"]

    @patch("validar_arquivo.s3")
    def test_extensao_invalida(self, mock_s3):
        from validar_arquivo import lambda_handler

        resultado = lambda_handler(
            {"bucket": "meu-bucket", "key": "uploads/dados.exe", "tamanho": 100},
            {}
        )

        assert resultado["valido"] is False
        assert "extensão" in resultado["motivo"].lower()
        mock_s3.head_object.assert_not_called()

    @patch("validar_arquivo.s3")
    def test_arquivo_muito_grande(self, mock_s3):
        from validar_arquivo import lambda_handler

        with patch.dict(os.environ, {"TAMANHO_MAXIMO_MB": "10"}):
            resultado = lambda_handler(
                {"bucket": "meu-bucket", "key": "dados.csv", "tamanho": 200 * 1024 * 1024},
                {}
            )

        assert resultado["valido"] is False
        assert "grande" in resultado["motivo"].lower()

    @patch("validar_arquivo.s3")
    def test_colunas_faltando(self, mock_s3):
        from validar_arquivo import lambda_handler

        mock_s3.head_object.return_value = {"ContentType": "text/csv", "ETag": '"xyz"'}
        mock_s3.get_object.return_value = {
            "Body": MagicMock(read=lambda: b"coluna_errada,outra\n1,2\n")
        }

        resultado = lambda_handler(
            {"bucket": "meu-bucket", "key": "dados.csv", "tamanho": 100},
            {}
        )

        assert resultado["valido"] is False
        assert "obrigatórias" in resultado["motivo"].lower()


# ─────────────────────────────────────────────
# processar_arquivo
# ─────────────────────────────────────────────

class TestProcessarArquivo:

    @patch.dict(os.environ, {"TABELA_RESULTADOS": "Tabela-test", "BUCKET_DESTINO": "bucket-test"})
    @patch("processar_arquivo.dynamodb")
    @patch("processar_arquivo.s3")
    def test_processamento_sucesso(self, mock_s3, mock_dynamodb):
        from processar_arquivo import lambda_handler

        csv_content = "id,nome,valor,data\n1,João,100.50,2024-01-01\n2,Maria,200.00,2024-01-02\n"
        mock_s3.get_object.return_value = {
            "Body": MagicMock(read=lambda: csv_content.encode())
        }

        tabela_mock = MagicMock()
        mock_dynamodb.Table.return_value = tabela_mock
        tabela_mock.get_item.return_value = {}  # não foi processado antes

        resultado = lambda_handler(
            {"bucket": "b", "key": "dados.csv", "metadados": {"etag": "hash1"}},
            MagicMock(get_remaining_time_in_millis=lambda: 900000)
        )

        assert resultado["registrosProcessados"] == 2
        assert resultado["registrosComErro"] == 0
        assert "resumo" in resultado

    @patch.dict(os.environ, {"TABELA_RESULTADOS": "Tabela-test", "BUCKET_DESTINO": "bucket-test"})
    @patch("processar_arquivo.dynamodb")
    @patch("processar_arquivo.s3")
    def test_idempotencia(self, mock_s3, mock_dynamodb):
        """Se ETag já foi processado, retorna resultado anterior sem reprocessar."""
        from processar_arquivo import lambda_handler

        tabela_mock = MagicMock()
        mock_dynamodb.Table.return_value = tabela_mock
        tabela_mock.get_item.return_value = {
            "Item": {
                "pk": "IDEMPOTENCIA#hash1",
                "sk": "META",
                "resultado": json.dumps({"registrosProcessados": 999, "registrosComErro": 0, "resumo": {}}),
            }
        }

        resultado = lambda_handler(
            {"bucket": "b", "key": "dados.csv", "metadados": {"etag": "hash1"}},
            {}
        )

        assert resultado["registrosProcessados"] == 999
        mock_s3.get_object.assert_not_called()  # não leu o arquivo de novo

    @patch.dict(os.environ, {"TABELA_RESULTADOS": "Tabela-test", "BUCKET_DESTINO": "bucket-test"})
    @patch("processar_arquivo.dynamodb")
    @patch("processar_arquivo.s3")
    def test_arquivo_removido_levanta_erro_corrompido(self, mock_s3, mock_dynamodb):
        from processar_arquivo import lambda_handler, ArquivoCorrompidoError
        from botocore.exceptions import ClientError

        tabela_mock = MagicMock()
        mock_dynamodb.Table.return_value = tabela_mock
        tabela_mock.get_item.return_value = {}

        mock_s3.get_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Not Found"}}, "GetObject"
        )

        with pytest.raises(ArquivoCorrompidoError):
            lambda_handler(
                {"bucket": "b", "key": "desapareceu.csv", "metadados": {}},
                {}
            )


# ─────────────────────────────────────────────
# agregar_resultados
# ─────────────────────────────────────────────

class TestAgregarResultados:

    @patch.dict(os.environ, {"BUCKET_RELATORIOS": "relatorios-test"})
    @patch("agregar_resultados.s3")
    def test_agregacao_completa(self, mock_s3):
        from agregar_resultados import lambda_handler

        mock_s3.put_object.return_value = {}

        resultado = lambda_handler(
            {
                "loteId": "lote-001",
                "totalArquivos": 3,
                "resultados": [
                    {"arquivo": "a.csv", "status": "SUCESSO", "registros": 100},
                    {"arquivo": "b.csv", "status": "SUCESSO", "registros": 200},
                    {"arquivo": "c.csv", "status": "FALHOU", "erro": {"Error": "timeout"}},
                ],
                "executionId": "arn:exec:123",
                "iniciouEm": "2024-01-01T00:00:00Z",
            },
            {}
        )

        assert resultado["totalSucesso"] == 2
        assert resultado["totalFalha"] == 1
        assert resultado["totalRegistros"] == 300
        assert "s3://relatorios-test/" in resultado["relatorioUrl"]
        assert mock_s3.put_object.call_count == 2  # CSV + JSON
