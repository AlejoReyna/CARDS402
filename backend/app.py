#!/usr/bin/env python3
import os

import aws_cdk as cdk

from infra.stack import TarjetitasStack

app = cdk.App()
entorno = str(app.node.try_get_context("entorno") or "simulacion").strip().lower()
sufijo = entorno.capitalize()
TarjetitasStack(
    app,
    f"Tarjetitas{sufijo}",
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT") or "111111111111",
        region=os.environ.get("CDK_DEFAULT_REGION") or "us-east-2",
    ),
)
app.synth()
