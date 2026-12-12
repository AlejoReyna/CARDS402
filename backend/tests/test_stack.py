import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from infra.stack import TarjetitasStack


def test_stack_tiene_las_piezas_del_bounty():
    app = cdk.App(context={"demo_cent_mode": "1"})
    t = Template.from_stack(TarjetitasStack(app, "Prueba", env=cdk.Environment(account="123456789012", region="us-east-2")))
    t.resource_count_is("AWS::Lambda::Function", 4)
    t.all_resources_properties("AWS::Lambda::Function", {"Runtime": "python3.12"})
    t.resource_count_is("AWS::ApiGatewayV2::Api", 1)
    t.has_resource_properties("AWS::ApiGatewayV2::Api", {"ProtocolType": "HTTP"})
    t.resource_count_is("AWS::DynamoDB::Table", 1)
    t.has_resource_properties("AWS::DynamoDB::Table", {"BillingMode": "PAY_PER_REQUEST",
                                                        "GlobalSecondaryIndexes": Match.any_value()})
    t.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "tarjetitas.handlers.pey_webhook.handler",
        "Environment": {"Variables": Match.object_like({"DEMO_CENT_MODE": "1", "EMISOR": "giftcard_api"})}})
    for ruta in ("GET /app/{client_id}", "POST /webhooks/pey/{cuenta}", "GET /t/{token}"):
        t.has_resource_properties("AWS::ApiGatewayV2::Route", {"RouteKey": ruta})
