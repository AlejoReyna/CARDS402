import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

from infra.stack import TarjetitasStack


@pytest.mark.parametrize("entorno", ["simulacion", "staging", "produccion"])
def test_stack_separa_entornos_y_bloquea_operacion_real_por_defecto(entorno):
    app = cdk.App(context={"entorno": entorno})
    t = Template.from_stack(
        TarjetitasStack(app, f"Prueba{entorno.capitalize()}",
                        env=cdk.Environment(account="123456789012", region="us-east-2"))
    )
    t.resource_count_is("AWS::Lambda::Function", 4)
    t.all_resources_properties("AWS::Lambda::Function", {"Runtime": "python3.12"})
    t.resource_count_is("AWS::ApiGatewayV2::Api", 1)
    t.has_resource_properties("AWS::ApiGatewayV2::Api", {"ProtocolType": "HTTP", "Name": f"tarjetitas-{entorno}"})
    t.resource_count_is("AWS::DynamoDB::Table", 1)
    t.has_resource_properties("AWS::DynamoDB::Table", {
        "TableName": f"tarjetitas-{entorno}",
        "BillingMode": "PAY_PER_REQUEST",
        "GlobalSecondaryIndexes": Match.any_value(),
    })
    t.has_resource_properties("AWS::SecretsManager::Secret", {"Name": f"tarjetitas/{entorno}/app"})
    t.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "tarjetitas.handlers.pey_webhook.handler",
        "Environment": {"Variables": Match.object_like({
            "ENTORNO": entorno,
            "OPERACION_REAL_HABILITADA": "0",
            "COBRO_REAL_HABILITADO": "0",
            "EMISION_REAL_HABILITADA": "0",
            "PILOTO_HABILITADO": "0",
            "MODO_VENDER_HABILITADO": "0",
            "QR_HABILITADO": "0",
            "EMISOR": "giftcard_api",
            "EXPORTAR_CODIGOS_CSV": "0",
        })},
    })
    for ruta in (
        "GET /app/{client_id}",
        "POST /webhooks/pey/{cuenta}",
        "POST /webhooks/shopify/uninstalled",
        "GET /t/{token}",
        "POST /t/{token}/revelar",
    ):
        t.has_resource_properties("AWS::ApiGatewayV2::Route", {"RouteKey": ruta})
    if entorno == "simulacion":
        t.has_resource_properties("AWS::ApiGatewayV2::Route", {"RouteKey": "GET /demo"})
    else:
        rutas_demo = [
            r for r in t.find_resources("AWS::ApiGatewayV2::Route").values()
            if r["Properties"]["RouteKey"] == "GET /demo"
        ]
        assert rutas_demo == []


def test_stack_rechaza_orden_borrador_sin_habilitacion_explicita():
    app = cdk.App(context={"entorno": "simulacion", "emisor": "orden_borrador"})
    with pytest.raises(ValueError, match="orden_borrador"):
        TarjetitasStack(app, "PruebaPlanB", env=cdk.Environment(account="123456789012", region="us-east-2"))
