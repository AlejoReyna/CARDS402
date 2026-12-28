**English** · [Español](README.es.md)

# CARDS402

CARDS402 is a Shopify app that sends a batch of native gift cards after the store approves a single CoDi payment (Mexico's bank-to-bank QR and push payments). Batches can be pasted from a spreadsheet or prepared by an AI assistant through the project's MCP server.

[Website](https://www.cards402.xyz) · [Interactive demo](https://www.cards402.xyz/demo) · [Docs](https://www.cards402.xyz/docs) · [Demo video](https://www.cards402.xyz/#demo-mcp)

<img src="docs/capturas-redesign/09_tarjeta_movil.png" alt="CARDS402 demo: a batch of three issued gift cards on the left and the recipient's phone view with a revealed sample code on the right" width="760">

The interface and documentation are in Spanish. In the code, the project goes by its working name, Tarjetitas. It was built for the Shopify bounty at Hackatón México 2026.

## How it works

1. The store pastes recipients and a total. The server splits it to the cent: $100.00 for three people becomes $33.34, $33.33 and $33.33.
2. The store approves one CoDi request, by push notification or, where enabled, by QR.
3. The payment provider, pey, sends a signed webhook. The backend checks it and records the payment.
4. The backend creates each card in Shopify with `giftCardCreate`.
5. The store sends each person a private link, for example over WhatsApp. The code stays hidden until the recipient chooses to reveal it.

## Architecture

```text
Shopify admin (embedded panel) ──► API Gateway ──► Lambda: app ─────────┐
AI assistant (MCP client) ───────► API Gateway ──► Lambda: MCP server ──┤
                                                                        │ requests the charge
                                                                        ▼
Store's bank app ◄────────────── CoDi request ───────────────────────  pey
        │                                                               ▲
        └───────────────────────── approves ────────────────────────────┘

pey ── signed webhook ──► Lambda: payment webhook ──► Lambda: issuer ── giftCardCreate ──► Shopify

Recipient ── private link /t/{token} ──► Lambda: gift page

All five Lambdas share one DynamoDB table and AWS Secrets Manager.
```

The Lambdas run Python 3.12 on Arm. Everything is defined with AWS CDK in [`stack.py`](backend/infra/stack.py). Simulation, staging and production are separate stacks with their own tables, secrets and permissions.

## What is interesting technically

**One payment, no duplicate cards**

The hard part is keeping a bank payment, a database and Shopify in agreement when any of them can time out.

- **Charging.** Each request carries an idempotency key tied to the store and the exact contents of the batch. The amounts come from a quote signed by the server, so the price cannot change between preview and approval.
- **Uncertain payments.** If pey times out, the batch moves to an "uncertain charge" state and is reconciled later. The server never sends a second request blindly.
- **Webhooks.** Signatures are checked over the original bytes. Account, reference and amount must match. The payment and the pending work are then written in one DynamoDB transaction, so a repeated webhook has no effect: [`webhooks.py`](backend/src/tarjetitas/webhooks.py), [`repo.py`](backend/src/tarjetitas/repo.py).
- **Issuing.** A worker takes a lease on the batch and claims each card atomically. If it dies, the lease expires and another run issues only the missing cards.
- **Card codes.** Each code is derived with HMAC from the batch and the card's position, so a retry sends Shopify the same code instead of a new one. If Shopify says the code exists, the server looks for the card by note, last four characters, amount and currency. Anything ambiguous goes to manual review: [`codigos.py`](backend/src/tarjetitas/codigos.py), [`emisores.py`](backend/src/tarjetitas/emisores.py).

**An MCP server for a real workflow**

- An assistant can design a card, parse a pasted recipient list, get a quote and request the CoDi charge, through the same backend rules as the panel: [`mcp_disenador`](backend/src/tarjetitas/mcp_disenador).
- It runs over stdio locally and over Streamable HTTP on Lambda. The HTTP version supports OAuth 2.1 with PKCE and dynamic client registration, and stores only hashes of its tokens: [`oauth.py`](backend/src/tarjetitas/mcp_disenador/oauth.py).
- Tokens can be limited to one store. The MCP Lambda has no permission to invoke the issuer.

**Limits and privacy**

- Real charges and real cards are off by default in every environment. Turning them on takes explicit flags, an authorized store and operator, an end date and caps per card, per batch and in total. An emergency switch stops charging and issuing.
- The Shopify app asks for a single permission, `write_gift_cards`.
- Full card codes are never stored in DynamoDB. Recipient links are signed, expire and can be revoked.

## Current state

- **The public site and demo are simulations.** They run the real backend logic with simulated Shopify and bank adapters. No money moves and the cards have no value.
- **The CoDi charge is currently fixed at MXN $0.01.** This was set for evaluation, and it applies whatever the batch is worth; the cards are created for their full amount. See `monto_a_cobrar` in [`dominio.py`](backend/src/tarjetitas/dominio.py). The website and some documents still describe a charge equal to the card balance, or a fee per card.
- **Live-store results are not published.** The [measurement sheet](docs/MEDICION_AHORRO.md) has figures from local simulation and marks the live ones as pending.

## Run it locally

You need Python 3.12. The demo does not use AWS, Shopify or a bank.

```sh
make demo             # creates backend/.venv, then serves http://127.0.0.1:8765/demo
```

In the demo you can make one card fail, recover it, and replay the webhook to see that nothing is charged or issued twice.

```sh
make mcp-disenador    # MCP server over stdio
make ci               # full suite, the same command GitHub Actions runs
```

`make ci` runs pytest with simulated AWS services, browser tests with Playwright, a rehearsal of the Shopify connection with the network blocked, and an offline CDK synth of the three environments. It also needs Node.js and the Shopify CLI; see [`ci.yml`](.github/workflows/ci.yml).

## Repository map

| Path | What it is |
| --- | --- |
| [`backend/src/tarjetitas`](backend/src/tarjetitas) | Domain rules, Lambda handlers, pey and Shopify clients, MCP server and web panel |
| [`backend/infra`](backend/infra) | AWS CDK stack |
| [`backend/tests`](backend/tests) | Unit, integration and browser tests |
| [`shopify-app`](shopify-app/README.md) | Shopify app configuration for each environment |
| [`scripts`](scripts) | Store onboarding, staging connection and deployment helpers |
| [`docs`](docs) | Guides and screenshots |

## More documentation

All of these are in Spanish.

- [MCP server](docs/MCP_DISENADOR.md): tools, client setup and deployment.
- [Deployment](docs/DESPLIEGUE.md) and [CI/CD](docs/CICD.md): environments, flags and workflows.
- [Card design](docs/DISENO_MARCA.md): store branding and how each batch keeps its own copy.
- [Installing in a store](docs/INSTALACION_COMERCIO.md).
- [Third-party components](docs/DECLARACION_COMPONENTES.md).
- [Dated update log](README.es.md): at the top of the Spanish README.
