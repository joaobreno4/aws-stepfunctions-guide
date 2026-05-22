#!/usr/bin/env python3
"""
AWS CDK — Stack de processamento de arquivos com Step Functions
Requer: cdk >= 2.100, constructs >= 10.0

Instalação:
  pip install aws-cdk-lib constructs
  cdk bootstrap aws://ACCOUNT/REGION
  cdk deploy --all
"""
import json
import os
import aws_cdk as cdk
from aws_cdk import (
    Stack, Duration, RemovalPolicy, CfnOutput,
    aws_s3 as s3,
    aws_dynamodb as dynamodb,
    aws_sns as sns,
    aws_sns_subscriptions as subs,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
    aws_events as events,
    aws_events_targets as targets,
)
from constructs import Construct


class ProcessamentoStack(Stack):
    def __init__(self, scope: Construct, id: str, ambiente: str, email_alertas: str, **kwargs):
        super().__init__(scope, id, **kwargs)

        # ── S3 ────────────────────────────────────────
        bucket_origem = s3.Bucket(
            self, "BucketOrigem",
            versioned=True,
            encryption=s3.BucketEncryption.KMS_MANAGED,
            event_bridge_enabled=True,       # envia eventos para EventBridge
            removal_policy=RemovalPolicy.RETAIN if ambiente == "prod" else RemovalPolicy.DESTROY,
        )

        bucket_relatorios = s3.Bucket(
            self, "BucketRelatorios",
            lifecycle_rules=[
                s3.LifecycleRule(expiration=Duration.days(90))
            ],
            removal_policy=RemovalPolicy.RETAIN if ambiente == "prod" else RemovalPolicy.DESTROY,
        )

        # ── DynamoDB ───────────────────────────────────
        tabela = dynamodb.Table(
            self, "TabelaProcessamentos",
            table_name=f"Processamentos-{ambiente}",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",
            point_in_time_recovery=True,
            encryption=dynamodb.TableEncryption.AWS_MANAGED,
            removal_policy=RemovalPolicy.RETAIN if ambiente == "prod" else RemovalPolicy.DESTROY,
        )

        # ── SNS ────────────────────────────────────────
        topico = sns.Topic(self, "TopicAlertas", topic_name=f"processamento-alertas-{ambiente}")
        topico.add_subscription(subs.EmailSubscription(email_alertas))

        # ── Lambdas ────────────────────────────────────
        lambda_dir = os.path.join(os.path.dirname(__file__), "../../lambdas")

        lambda_validar = lambda_.Function(
            self, "FuncaoValidar",
            function_name=f"validar-arquivo-{ambiente}",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="validar_arquivo.lambda_handler",
            code=lambda_.Code.from_asset(lambda_dir),
            timeout=Duration.seconds(30),
            memory_size=256,
            environment={
                "TAMANHO_MAXIMO_MB": "100",
                "AMBIENTE": ambiente,
            },
        )

        lambda_processar = lambda_.Function(
            self, "FuncaoProcessar",
            function_name=f"processar-arquivo-{ambiente}",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="processar_arquivo.lambda_handler",
            code=lambda_.Code.from_asset(lambda_dir),
            timeout=Duration.seconds(900),
            memory_size=1024,
            reserved_concurrent_executions=50,
            environment={
                "TABELA_RESULTADOS": tabela.table_name,
                "BUCKET_DESTINO": bucket_relatorios.bucket_name,
                "AMBIENTE": ambiente,
            },
        )

        lambda_agregar = lambda_.Function(
            self, "FuncaoAgregar",
            function_name=f"agregar-resultados-{ambiente}",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="agregar_resultados.lambda_handler",
            code=lambda_.Code.from_asset(lambda_dir),
            timeout=Duration.seconds(120),
            memory_size=512,
            environment={
                "BUCKET_RELATORIOS": bucket_relatorios.bucket_name,
            },
        )

        # Permissões das Lambdas
        bucket_origem.grant_read(lambda_validar)
        bucket_origem.grant_read(lambda_processar)
        bucket_relatorios.grant_write(lambda_processar)
        bucket_relatorios.grant_write(lambda_agregar)
        tabela.grant_read_write_data(lambda_processar)

        # ── Step Functions Tasks ───────────────────────
        task_validar = tasks.LambdaInvoke(
            self, "ValidarArquivo",
            lambda_function=lambda_validar,
            payload=sfn.TaskInput.from_object({
                "bucket": sfn.JsonPath.string_at("$.detail.bucket.name"),
                "key":    sfn.JsonPath.string_at("$.detail.object.key"),
            }),
            result_selector={
                "valido":    sfn.JsonPath.string_at("$.Payload.valido"),
                "motivo":    sfn.JsonPath.string_at("$.Payload.motivo"),
                "metadados": sfn.JsonPath.string_at("$.Payload.metadados"),
            },
            result_path="$.validacao",
            retry_on_service_exceptions=True,
        )

        task_processar = tasks.LambdaInvoke(
            self, "ProcessarArquivo",
            lambda_function=lambda_processar,
            payload=sfn.TaskInput.from_object({
                "bucket":    sfn.JsonPath.string_at("$.detail.bucket.name"),
                "key":       sfn.JsonPath.string_at("$.detail.object.key"),
                "metadados": sfn.JsonPath.string_at("$.validacao.metadados"),
            }),
            result_selector={
                "registrosProcessados": sfn.JsonPath.string_at("$.Payload.registrosProcessados"),
                "registrosComErro":     sfn.JsonPath.string_at("$.Payload.registrosComErro"),
            },
            result_path="$.processamento",
            timeout=Duration.minutes(15),
            retry_on_service_exceptions=True,
        )

        task_notificar_sucesso = tasks.SnsPublish(
            self, "NotificarSucesso",
            topic=topico,
            subject="Arquivo Processado com Sucesso",
            message=sfn.TaskInput.from_json_path_at("$.processamento"),
            result_path=sfn.JsonPath.DISCARD,
        )

        task_notificar_falha = tasks.SnsPublish(
            self, "NotificarFalha",
            topic=topico,
            subject="FALHA no Processamento",
            message=sfn.TaskInput.from_json_path_at("$.erro"),
            result_path=sfn.JsonPath.DISCARD,
        )

        estado_sucesso  = sfn.Succeed(self, "Sucesso")
        estado_invalido = sfn.Fail(self, "ArquivoInvalido",
                                   error="ARQUIVO_INVALIDO",
                                   cause_path="$.validacao.motivo")
        estado_falha    = sfn.Fail(self, "ProcessamentoFalhou", error="PROCESSAMENTO_FALHOU")

        # ── Encadeamento da State Machine ──────────────
        condicao_valido = sfn.Choice(self, "ArquivoValido?")

        task_validar.add_catch(
            task_notificar_falha.next(estado_falha),
            errors=["States.ALL"],
            result_path="$.erro",
        )
        task_processar.add_catch(
            task_notificar_falha.next(estado_falha),
            errors=["States.ALL"],
            result_path="$.erro",
        )

        definicao = (
            task_validar
            .next(
                condicao_valido
                .when(sfn.Condition.boolean_equals("$.validacao.valido", True),
                      task_processar.next(task_notificar_sucesso.next(estado_sucesso)))
                .otherwise(estado_invalido)
            )
        )

        # ── Log Group ─────────────────────────────────
        log_group = logs.LogGroup(
            self, "LogGroupSfn",
            log_group_name=f"/aws/states/processamento-{ambiente}",
            retention=logs.RetentionDays.ONE_MONTH,
        )

        # ── State Machine ──────────────────────────────
        state_machine = sfn.StateMachine(
            self, "StateMachine",
            state_machine_name=f"processamento-arquivos-{ambiente}",
            definition_body=sfn.DefinitionBody.from_chainable(definicao),
            timeout=Duration.hours(1),
            tracing_enabled=True,
            logs=sfn.LogOptions(
                destination=log_group,
                level=sfn.LogLevel.ALL,
                include_execution_data=True,
            ),
        )

        # ── EventBridge ────────────────────────────────
        events.Rule(
            self, "RegraS3Upload",
            rule_name=f"s3-upload-trigger-{ambiente}",
            event_pattern=events.EventPattern(
                source=["aws.s3"],
                detail_type=["Object Created"],
                detail={
                    "bucket": {"name": [bucket_origem.bucket_name]},
                    "object": {"key": [{"prefix": "uploads/"}]},
                },
            ),
            targets=[targets.SfnStateMachine(state_machine)],
        )

        # ── Outputs ─────────────────────────────────────
        CfnOutput(self, "StateMachineArn", value=state_machine.state_machine_arn)
        CfnOutput(self, "BucketOrigem",    value=bucket_origem.bucket_name)
        CfnOutput(self, "TabelaName",      value=tabela.table_name)
        CfnOutput(self, "TopicArn",        value=topico.topic_arn)


app = cdk.App()
ProcessamentoStack(
    app, "ProcessamentoStack",
    ambiente=app.node.try_get_context("ambiente") or "dev",
    email_alertas=app.node.try_get_context("emailAlertas") or "ops@example.com",
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
        region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"),
    ),
)
app.synth()
