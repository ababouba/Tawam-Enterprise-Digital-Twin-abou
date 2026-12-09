# Security Policy

SPDX-License-Identifier: Apache-2.0

## Supported versions

Tawam is currently an Alpha reference project. Security fixes are applied to the latest `main`
branch and the latest published pre-release. No long-term support or production SLA is offered.

## Reporting a vulnerability

Please do **not** publish an exploitable vulnerability in a public issue. Use GitHub's private
vulnerability reporting feature if it is enabled for this repository, or contact the repository
maintainers through the private channel configured by the owning GitHub organization. Include the
affected version/commit, impact, reproduction steps, and any safe proof of concept. Do not include
real customer records, credentials, or production telemetry.

If private reporting is not enabled yet, contact the repository owner privately before disclosing
details publicly. A public issue may be used after a fix or coordinated disclosure is agreed.

## Security boundaries

- Built-in personas are demonstration identities, not OIDC/SSO/MFA or verified employees.
- The application is intended for synthetic or anonymized development data.
- The ERPNext adapter is read-only; no production OT actuator is shipped.
- The SQLite file and its triggers are not a security boundary against a process that can edit the
  file or schema.
- Compose is a local development profile. It is not a hardened production deployment.
- Do not expose the development server to untrusted networks. The default listener is loopback.
- Never commit `.env`, database files, credentials, API keys, customer data, or plant telemetry.

Please see `docs/ARCHITECTURE.md` and `docs/RUNBOOK.md` for trust boundaries and operational
procedures.
