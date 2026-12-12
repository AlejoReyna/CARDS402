"""Stack de Tarjetitas: HTTP API + 4 Lambdas en Python 3.12 + DynamoDB de tabla única + Secrets Manager."""
from __future__ import annotations

import json
from pathlib import Path

from aws_cdk import ArnFormat, CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integ
from aws_cdk import aws_dynamodb as ddb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as sm
from constructs import Construct

SRC = str(Path(__file__).resolve().parent.parent / "src")
PREFIJO_TIENDA = "tarjetitas/tienda/"


class TarjetitasStack(Stack):
    def __init__(self, scope: Construct, id_: str, **kwargs) -> None:
        super().__init__(scope, id_, **kwargs)
        ctx = self.node.try_get_context
        demo = str(ctx("demo_cent_mode") or "1")
        emisor_tipo = str(ctx("emisor") or "giftcard_api")
        tarifa = str(ctx("tarifa_centavos") or "1500")
        version = str(ctx("shopify_api_version") or "2026-10")

        tabla = ddb.Table(
            self, "Tabla", partition_key=ddb.Attribute(name="PK", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="SK", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.RETAIN,
        )
        tabla.add_global_secondary_index(
            index_name="gsi1", partition_key=ddb.Attribute(name="gsi1pk", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="gsi1sk", type=ddb.AttributeType.STRING),
        )

        secreto = sm.Secret(
            self, "SecretoApp", secret_name="tarjetitas/app",
            description="Tarjetitas: apps de Shopify, pey de Tarjetitas, llave de códigos. Llenar a mano tras el deploy.",
            generate_secret_string=sm.SecretStringGenerator(
                secret_string_template=json.dumps({
                    "apps": {}, "pey": {"api_key": "", "webhook_secret": "", "bank_account_id": ""},
                    "variantes_plan_b": {}}),
                generate_string_key="llave_codigos", exclude_punctuation=True, password_length=64),
            removal_policy=RemovalPolicy.RETAIN,
        )
        arn_tiendas = self.format_arn(service="secretsmanager", resource="secret",
                                      resource_name=PREFIJO_TIENDA + "*", arn_format=ArnFormat.COLON_RESOURCE_NAME)

        codigo = lambda_.Code.from_asset(SRC, exclude=["**/__pycache__", "**/*.pyc"])
        entorno = {
            "TABLE_NAME": tabla.table_name, "APP_SECRET_ID": secreto.secret_name,
            "STORE_SECRET_PREFIX": PREFIJO_TIENDA, "DEMO_CENT_MODE": demo, "EMISOR": emisor_tipo,
            "TARIFA_CENTAVOS": tarifa, "SHOPIFY_API_VERSION": version, "MONEDA": "MXN",
        }

        def funcion(nombre: str, handler: str, timeout: int, memoria: int = 256) -> lambda_.Function:
            f = lambda_.Function(
                self, nombre, runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
                handler=handler, code=codigo, timeout=Duration.seconds(timeout), memory_size=memoria,
                environment=dict(entorno),
                log_group=logs.LogGroup(self, f"Logs{nombre}", retention=logs.RetentionDays.TWO_WEEKS,
                                        removal_policy=RemovalPolicy.DESTROY),
            )
            secreto.grant_read(f)
            return f

        emisor = funcion("Emisor", "tarjetitas.handlers.emisor.handler", 300)
        app = funcion("App", "tarjetitas.handlers.app.handler", 20)
        webhook = funcion("PeyWebhook", "tarjetitas.handlers.pey_webhook.handler", 15)
        pagina = funcion("Tarjeta", "tarjetitas.handlers.tarjeta.handler", 5, 128)

        tabla.grant_read_write_data(emisor)
        tabla.grant_read_write_data(app)
        tabla.grant_read_write_data(webhook)
        tabla.grant_read_data(pagina)
        for f in (app, webhook):
            f.add_environment("EMISOR_FUNCTION_NAME", emisor.function_name)
            emisor.grant_invoke(f)
            f.add_to_role_policy(iam.PolicyStatement(actions=["secretsmanager:GetSecretValue"], resources=[arn_tiendas]))
        app.add_to_role_policy(iam.PolicyStatement(
            actions=["secretsmanager:CreateSecret", "secretsmanager:PutSecretValue"], resources=[arn_tiendas]))

        api = apigw.HttpApi(self, "Api", api_name="tarjetitas",
                            description="Tarjetitas: panel embebido, API del panel, webhooks de pey y tarjetas")
        rutas = [
            ("GET", "/app/{client_id}", app), ("GET", "/api/{proxy+}", app), ("POST", "/api/{proxy+}", app),
            ("POST", "/webhooks/pey/{cuenta}", webhook), ("GET", "/t/{token}", pagina),
        ]
        for metodo, ruta, f in rutas:
            api.add_routes(path=ruta, methods=[apigw.HttpMethod[metodo]],
                           integration=integ.HttpLambdaIntegration(f"Int{f.node.id}{metodo}{len(ruta)}", f))

        CfnOutput(self, "ApiUrl", value=api.api_endpoint)
        CfnOutput(self, "AppUrl", value=api.api_endpoint + "/app/<client_id>",
                  description="application_url de cada app de Shopify, con su client_id")
        CfnOutput(self, "WebhookTarjetitas", value=api.api_endpoint + "/webhooks/pey/tarjetitas")
        CfnOutput(self, "NombreSecretoApp", value=secreto.secret_name)
        CfnOutput(self, "NombreTabla", value=tabla.table_name)
