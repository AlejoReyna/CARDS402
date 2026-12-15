#!/usr/bin/env python3
"""Completa el dominio cards402.xyz: API Gateway + alias Route 53 tras certificado ACM ISSUED.

Uso habitual tras delegar el dominio en GoDaddy a los nameservers de Route 53 (ver SitioDnsDelegacion del stack
o .cards402-dns/state.json):
  python scripts/cards402_finalizar_dominio.py
  python scripts/cards402_finalizar_dominio.py --esperar-cert 45
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / ".cards402-dns" / "state.json"
DEFAULT_API_ID = "q1l0zj2lpb"
REGION = "us-east-2"


def _cargar_estado() -> dict:
    if STATE_PATH.is_file():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {}


def _guardar_estado(data: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _esperar_certificado(acm, arn: str, minutos: int) -> str:
    limite = time.time() + minutos * 60
    while time.time() < limite:
        cert = acm.describe_certificate(CertificateArn=arn)["Certificate"]
        estado = cert["Status"]
        if estado == "ISSUED":
            return estado
        if estado == "FAILED":
            raise SystemExit(f"Certificado ACM en FAILED: {cert.get('FailureReason')}")
        print(f"  ACM: {estado}…", flush=True)
        time.sleep(20)
    raise SystemExit(f"Tiempo agotado ({minutos} min); ACM sigue sin ISSUED. ¿Delegaste NS en GoDaddy?")


def _domain_existe(apigw, nombre: str) -> dict | None:
    try:
        return apigw.get_domain_name(DomainName=nombre)
    except apigw.exceptions.NotFoundException:
        return None


def _asegurar_dominio_api(apigw, nombre: str, cert_arn: str) -> dict:
    existente = _domain_existe(apigw, nombre)
    if existente:
        return existente
    return apigw.create_domain_name(
        DomainName=nombre,
        DomainNameConfigurations=[{"CertificateArn": cert_arn, "EndpointType": "REGIONAL"}],
    )


def _asegurar_mapping(apigw, dominio: str, api_id: str) -> None:
    mappings = apigw.get_api_mappings(DomainName=dominio).get("Items", [])
    if any(m.get("ApiId") == api_id for m in mappings):
        return
    apigw.create_api_mapping(DomainName=dominio, ApiId=api_id, Stage="$default")


def _alias_regional(r53, zona_id: str, record_name: str, target_dns: str, target_zone: str) -> None:
    r53.change_resource_record_sets(
        HostedZoneId=zona_id,
        ChangeBatch={
            "Changes": [
                {
                    "Action": "UPSERT",
                    "ResourceRecordSet": {
                        "Name": record_name,
                        "Type": "A",
                        "AliasTarget": {
                            "HostedZoneId": target_zone,
                            "DNSName": target_dns,
                            "EvaluateTargetHealth": False,
                        },
                    },
                }
            ]
        },
    )


def main() -> int:
    p = argparse.ArgumentParser(description="Finaliza API Gateway + DNS para cards402.xyz")
    p.add_argument("--esperar-cert", type=int, default=0, metavar="MIN",
                   help="Esperar hasta N minutos a que ACM quede ISSUED")
    p.add_argument("--dominio", default="cards402.xyz")
    p.add_argument("--api-id", default=DEFAULT_API_ID)
    args = p.parse_args()

    estado = _cargar_estado()
    cert_arn = estado.get("certificate_arn")
    zone_id = estado.get("hosted_zone_id")
    if not cert_arn or not zone_id:
        print(f"Falta {STATE_PATH.relative_to(ROOT)} (certificate_arn, hosted_zone_id).", file=sys.stderr)
        return 1

    acm = boto3.client("acm", region_name=REGION)
    apigw = boto3.client("apigatewayv2", region_name=REGION)
    r53 = boto3.client("route53")

    if args.esperar_cert:
        _esperar_certificado(acm, cert_arn, args.esperar_cert)
    else:
        st = acm.describe_certificate(CertificateArn=cert_arn)["Certificate"]["Status"]
        if st != "ISSUED":
            print(f"ACM está en {st}; delega NS en GoDaddy y ejecuta con --esperar-cert 45", file=sys.stderr)
            return 2

    dom = args.dominio
    www = f"www.{dom}"

    for nombre in (dom, www):
        info = _asegurar_dominio_api(apigw, nombre, cert_arn)
        _asegurar_mapping(apigw, nombre, args.api_id)
        cfg = info["DomainNameConfigurations"][0]
        apex = nombre == dom
        record = dom if apex else www
        _alias_regional(r53, zone_id, record, cfg["ApiGatewayDomainName"], cfg["HostedZoneId"])
        print(f"OK {nombre} → {cfg['ApiGatewayDomainName']}")

    estado["api_id"] = args.api_id
    estado["sitio_url"] = f"https://{dom}"
    _guardar_estado(estado)
    print(f"\nSitio listo: https://{dom}/ y https://{dom}/docs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())