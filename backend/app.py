#!/usr/bin/env python3
import os

import aws_cdk as cdk

from infra.stack import TarjetitasStack

app = cdk.App()
TarjetitasStack(app, "Tarjetitas", env=cdk.Environment(
    account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-2"))
app.synth()
