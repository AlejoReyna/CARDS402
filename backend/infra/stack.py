"""Stack de Tarjetitas: HTTP API + Lambdas en Python 3.12 + DynamoDB de tabla única + Secrets Manager.

Entornos separados (`simulacion`, `staging`, `produccion`) en recursos, llaves, datos y permisos.
Por defecto NINGÚN entorno habilita cobro real ni emisión de valor real.
"""
from __future__ import annotations

import json
from pathlib import Path

from aws_cdk import ArnFormat, CfnOutput, Duration, Fn, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integ
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_dynamodb as ddb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as targets
from aws_cdk import aws_secretsmanager as sm
from constructs import Construct

SRC = Path(__file__).resolve().parent.parent / "src"
BUILD_MCP = Path(__file__).resolve().parent.parent / "build" / "mcp-lambda"
SRC_STR = str(SRC)
ENTORNOS_VALIDOS = ("simulacion", "staging", "produccion")


class TarjetitasStack(Stack):
    def __init__(self, scope: Construct, id_: str, **kwargs) -> None:
        super().__init__(scope, id_, **kwargs)
        ctx = self.node.try_get_context

        entorno_nombre = str(ctx("entorno") or "simulacion").strip().lower()
        if entorno_nombre not in ENTORNOS_VALIDOS:
            raise ValueError(f"entorno inválido: {entorno_nombre!r}; usa {ENTORNOS_VALIDOS}")

        emisor_tipo = str(ctx("emisor") or "giftcard_api").strip()
        plan_b = str(ctx("plan_b_habilitado") or "0").strip()
        if emisor_tipo == "orden_borrador" and plan_b != "1":
            raise ValueError("EMISOR=orden_borrador está bloqueado por defecto; exige plan_b_habilitado=1 explícito")

        tarifa = str(ctx("tarifa_centavos") or "0")
        version = str(ctx("shopify_api_version") or "2026-10")
        tope_tarjeta = str(ctx("tope_tarjeta_centavos") or "50000")
        tope_lote = str(ctx("tope_lote_centavos") or "100000")
        tope_acumulado = str(ctx("tope_acumulado_centavos") or "200000")

        # Por defecto ningún entorno puede mover dinero ni emitir valor real.
        operacion_real = str(ctx("operacion_real_habilitada") or "0")
        cobro_real = str(ctx("cobro_real_habilitado") or "0")
        emision_real = str(ctx("emision_real_habilitada") or "0")
        piloto = str(ctx("piloto_habilitado") or "0")
        piloto_vigencia = str(ctx("piloto_vigencia_hasta") or "")
        apagado = str(ctx("apagado_emergencia") or "0")
        staging_solo_lectura = str(ctx("staging_solo_lectura") or ("1" if entorno_nombre == "staging" else "0"))
        tiendas_defecto = "monetta-staging.myshopify.com" if entorno_nombre == "staging" else ""
        tiendas_autorizadas = str(ctx("tiendas_autorizadas") if ctx("tiendas_autorizadas") is not None else tiendas_defecto)
        operadores_autorizados = str(ctx("operadores_autorizados") or "")
        modo_vender = str(ctx("modo_vender_habilitado") or "0")
        qr_habilitado = str(ctx("qr_habilitado") or "0")
        demo_habilitado = "1" if entorno_nombre == "simulacion" else "0"
        mcp_http_token = str(ctx("mcp_http_token") or "").strip()

        prefijo_tienda = f"tarjetitas/{entorno_nombre}/tienda/"
        nombre_secreto_app = f"tarjetitas/{entorno_nombre}/app"
        politica_retencion = RemovalPolicy.RETAIN if entorno_nombre == "produccion" else RemovalPolicy.DESTROY

        tabla = ddb.Table(
            self,
            "Tabla",
            table_name=f"tarjetitas-{entorno_nombre}",
            partition_key=ddb.Attribute(name="PK", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="SK", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            time_to_live_attribute="ttl",
            removal_policy=politica_retencion,
        )
        tabla.add_global_secondary_index(
            index_name="gsi1",
            partition_key=ddb.Attribute(name="gsi1pk", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="gsi1sk", type=ddb.AttributeType.STRING),
        )

        secreto = sm.Secret(
            self,
            "SecretoApp",
            secret_name=nombre_secreto_app,
            description=f"Tarjetitas ({entorno_nombre}): apps Shopify, pey y llave de códigos. Separado por entorno.",
            generate_secret_string=sm.SecretStringGenerator(
                secret_string_template=json.dumps({
                    "apps": {},
                    "pey": {"api_key": "", "webhook_secret": "", "bank_account_id": ""},
                    "variantes_plan_b": {},
                }),
                generate_string_key="llave_codigos",
                exclude_punctuation=True,
                password_length=64,
            ),
            removal_policy=politica_retencion,
        )
        arn_tiendas = self.format_arn(
            service="secretsmanager",
            resource="secret",
            resource_name=prefijo_tienda + "*",
            arn_format=ArnFormat.COLON_RESOURCE_NAME,
        )

        codigo = lambda_.Code.from_asset(SRC_STR, exclude=["**/__pycache__", "**/*.pyc"])
        if not (BUILD_MCP / "tarjetitas" / "handlers" / "mcp_disenador.py").is_file():
            raise FileNotFoundError(
                "Falta el bundle de la Lambda MCP. Ejecuta: scripts/bundle_mcp_lambda.sh (o make bundle-mcp-lambda)"
            )
        codigo_mcp = lambda_.Code.from_asset(
            str(BUILD_MCP),
            exclude=["**/__pycache__", "**/*.pyc"],
        )
        entorno = {
            "ENTORNO": entorno_nombre,
            "TABLE_NAME": tabla.table_name,
            "APP_SECRET_ID": secreto.secret_name,
            "STORE_SECRET_PREFIX": prefijo_tienda,
            "EMISOR": emisor_tipo,
            "PLAN_B_HABILITADO": plan_b,
            "TARIFA_CENTAVOS": tarifa,
            "TOPE_TARJETA_CENTAVOS": tope_tarjeta,
            "TOPE_LOTE_CENTAVOS": tope_lote,
            "TOPE_ACUMULADO_CENTAVOS": tope_acumulado,
            "SHOPIFY_API_VERSION": version,
            "MONEDA": "MXN",
            "OPERACION_REAL_HABILITADA": operacion_real,
            "COBRO_REAL_HABILITADO": cobro_real,
            "EMISION_REAL_HABILITADA": emision_real,
            "STAGING_SOLO_LECTURA": staging_solo_lectura,
            "PILOTO_HABILITADO": piloto,
            "PILOTO_VIGENCIA_HASTA": piloto_vigencia,
            "APAGADO_EMERGENCIA": apagado,
            "TIENDAS_AUTORIZADAS": tiendas_autorizadas,
            "OPERADORES_AUTORIZADOS": operadores_autorizados,
            "MODO_VENDER_HABILITADO": modo_vender,
            "QR_HABILITADO": qr_habilitado,
            "DEMO_HABILITADO": demo_habilitado,
            "EXPORTAR_CODIGOS_CSV": "0",
            "VIGENCIA_ENLACE_DIAS": "30",
        }

        def funcion(nombre: str, handler: str, timeout: int, memoria: int = 256) -> lambda_.Function:
            f = lambda_.Function(
                self,
                nombre,
                runtime=lambda_.Runtime.PYTHON_3_12,
                architecture=lambda_.Architecture.ARM_64,
                handler=handler,
                code=codigo,
                timeout=Duration.seconds(timeout),
                memory_size=memoria,
                environment=dict(entorno),
                log_group=logs.LogGroup(
                    self,
                    f"Logs{nombre}",
                    retention=logs.RetentionDays.TWO_WEEKS,
                    removal_policy=RemovalPolicy.DESTROY,
                ),
            )
            secreto.grant_read(f)
            return f

        emisor = funcion("Emisor", "tarjetitas.handlers.emisor.handler", 300)
        app = funcion("App", "tarjetitas.handlers.app.handler", 20)
        webhook = funcion("PeyWebhook", "tarjetitas.handlers.pey_webhook.handler", 15)
        pagina = funcion("Tarjeta", "tarjetitas.handlers.tarjeta.handler", 5, 128)
        mcp_disenador = lambda_.Function(
            self,
            "McpDisenador",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="tarjetitas.handlers.mcp_disenador.handler",
            code=codigo_mcp,
            timeout=Duration.seconds(60),
            memory_size=512,
            environment={
                **entorno,
                "TARJETITAS_MCP_ALMACEN": "aws",
                "TARJETITAS_MCP_IMAGEN": "0",
                "TARJETITAS_MCP_VISTA_PREVIA": "0",
                "MCP_HTTP_TOKEN": mcp_http_token,
            },
            log_group=logs.LogGroup(
                self,
                "LogsMcpDisenador",
                retention=logs.RetentionDays.TWO_WEEKS,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )

        tabla.grant_read_write_data(emisor)
        tabla.grant_read_write_data(app)
        tabla.grant_read_write_data(webhook)
        tabla.grant_read_write_data(pagina)
        tabla.grant_read_write_data(mcp_disenador)
        secreto.grant_read(mcp_disenador)

        for f in (app, webhook):
            f.add_environment("EMISOR_FUNCTION_NAME", emisor.function_name)
            emisor.grant_invoke(f)

        # Lectura de tokens offline de Shopify y secretos por tienda aislados por entorno
        for f in (app, webhook, emisor):
            f.add_to_role_policy(iam.PolicyStatement(actions=["secretsmanager:GetSecretValue"], resources=[arn_tiendas]))
        for f in (app, emisor):
            f.add_to_role_policy(iam.PolicyStatement(
                actions=["secretsmanager:CreateSecret", "secretsmanager:PutSecretValue"],
                resources=[arn_tiendas],
            ))

        api = apigw.HttpApi(
            self,
            "Api",
            api_name=f"tarjetitas-{entorno_nombre}",
            description=f"Tarjetitas ({entorno_nombre}): panel embebido, API, webhooks de pey y tarjeta revocable",
        )
        rutas = [
            ("GET", "/app/{client_id}", app),
            ("GET", "/assets/{proxy+}", app),
            ("GET", "/api/{proxy+}", app),
            ("POST", "/api/{proxy+}", app),
            ("POST", "/webhooks/shopify/uninstalled", app),
            ("POST", "/webhooks/pey/{cuenta}", webhook),
            ("GET", "/t/{token}", pagina),
            ("POST", "/t/{token}/revelar", pagina),
            ("GET", "/activos/{activo_id}", pagina),
            ("GET", "/mcp", mcp_disenador),
            ("POST", "/mcp", mcp_disenador),
            ("DELETE", "/mcp", mcp_disenador),
            ("GET", "/health/mcp", mcp_disenador),
            # OAuth 2.1 + PKCE (S256) + DCR (RFC 7591) para Gemini/Claude/ChatGPT
            ("GET", "/.well-known/oauth-protected-resource", mcp_disenador),
            ("GET", "/.well-known/oauth-protected-resource/mcp", mcp_disenador),
            ("GET", "/.well-known/oauth-authorization-server", mcp_disenador),
            ("POST", "/oauth/register", mcp_disenador),
            ("GET", "/oauth/authorize", mcp_disenador),
            ("POST", "/oauth/authorize", mcp_disenador),
            ("POST", "/oauth/token", mcp_disenador),
            ("POST", "/oauth/revoke", mcp_disenador),
        ]
        if demo_habilitado == "1":
            rutas.extend([
                ("GET", "/", app),
                ("GET", "/docs", app),
                ("GET", "/docs/{proxy+}", app),
                ("GET", "/demo", app),
                ("GET", "/demo/{proxy+}", app),
                ("POST", "/demo/{proxy+}", app),
            ])
        for idx, (metodo, ruta, f) in enumerate(rutas):
            api.add_routes(
                path=ruta,
                methods=[apigw.HttpMethod[metodo]],
                integration=integ.HttpLambdaIntegration(f"Int{f.node.id}{metodo}{idx}", f),
            )

        CfnOutput(self, "Entorno", value=entorno_nombre)
        CfnOutput(self, "ApiUrl", value=api.api_endpoint)
        CfnOutput(
            self,
            "AppUrl",
            value=api.api_endpoint + "/app/<client_id>",
            description="application_url de la app de Shopify para este entorno",
        )
        CfnOutput(self, "WebhookTarjetitas", value=api.api_endpoint + "/webhooks/pey/tarjetitas")
        CfnOutput(self, "WebhookShopifyUninstalled", value=api.api_endpoint + "/webhooks/shopify/uninstalled")
        CfnOutput(self, "NombreSecretoApp", value=secreto.secret_name)
        CfnOutput(self, "NombreTabla", value=tabla.table_name)
        CfnOutput(
            self,
            "McpUrl",
            value=api.api_endpoint + "/mcp",
            description="MCP Diseñador (Streamable HTTP); Authorization: Bearer + MCP_HTTP_TOKEN",
        )
        if demo_habilitado == "1":
            CfnOutput(self, "DemoUrl", value=api.api_endpoint + "/demo",
                      description="Demo interactiva pública para el jurado (sin invitación ni dinero real)")

        sitio_dominio = str(ctx("sitio_dominio") or "").strip().lower().rstrip(".")
        if sitio_dominio:
            if demo_habilitado != "1":
                raise ValueError(
                    f"sitio_dominio={sitio_dominio!r} requiere rutas públicas / y /docs; "
                    "usa entorno=simulacion (demo_habilitado=1)."
                )
            incluir_www = str(ctx("sitio_incluir_www") or "1").strip() == "1"
            self._configurar_dominio_sitio_publico(api, sitio_dominio, incluir_www)

    def _configurar_dominio_sitio_publico(
        self,
        api: apigw.HttpApi,
        dominio: str,
        incluir_www: bool,
    ) -> None:
        zona = route53.HostedZone(
            self,
            "SitioDns",
            zone_name=dominio,
            comment=f"Tarjetitas: sitio público ({dominio})",
        )
        nombres_cert = [dominio]
        if incluir_www:
            nombres_cert.append(f"www.{dominio}")
        certificado = acm.Certificate(
            self,
            "SitioCert",
            domain_name=dominio,
            subject_alternative_names=nombres_cert[1:] or None,
            validation=acm.CertificateValidation.from_dns(zona),
        )

        def _alias_api(dom: str, id_: str) -> apigw.DomainName:
            nombre = apigw.DomainName(
                self,
                id_,
                domain_name=dom,
                certificate=certificado,
            )
            apigw.ApiMapping(
                self,
                f"{id_}Map",
                api=api,
                domain_name=nombre,
            )
            route53.ARecord(
                self,
                f"{id_}Alias",
                zone=zona,
                record_name="" if dom == dominio else "www",
                target=route53.RecordTarget.from_alias(
                    targets.ApiGatewayv2DomainProperties(
                        nombre.regional_domain_name,
                        nombre.regional_hosted_zone_id,
                    )
                ),
            )
            return nombre

        _alias_api(dominio, "SitioApex")
        if incluir_www:
            _alias_api(f"www.{dominio}", "SitioWww")

        base_https = f"https://{dominio}"
        CfnOutput(
            self,
            "SitioUrl",
            value=base_https,
            description="Landing pública (/) y documentación (/docs) en el dominio configurado",
        )
        CfnOutput(
            self,
            "SitioDnsDelegacion",
            value=Fn.join(",", zona.hosted_zone_name_servers),
            description=(
                f"En GoDaddy → DNS → Nameservers: cambia a estos 4 servidores de Route 53 "
                f"para {dominio} (luego espera la emisión del certificado ACM, ~5–30 min)"
            ),
        )
