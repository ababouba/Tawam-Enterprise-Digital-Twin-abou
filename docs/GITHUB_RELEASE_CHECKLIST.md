# GitHub Repository and First Release Checklist

SPDX-License-Identifier: Apache-2.0

This repository is packaged for GitHub publication, but it has **not** been pushed to a remote
repository from this session. Follow these steps after creating the repository under the account
or organization that owns the project.

## Before creating the repository

- [ ] Review `LICENSE` and `NOTICE`; confirm the intended copyright holder and all third-party notices.
- [ ] Confirm the product name “Tawam” may be used; no trademark clearance is claimed.
- [ ] Review `SPEC.md` section 13 and assign owners for unresolved business decisions.
- [ ] Review the two partial items F-201 (OIDC) and F-202 (React) in `harness/features.json`.
- [ ] Run the local checks in `CONTRIBUTING.md` from a clean clone.
- [ ] Do not include `.env`, database files, customer records, credentials, API keys, or real plant telemetry.

## Create the GitHub repository

1. Create an empty repository named `tawam` (or the approved project name). Choose the correct
   owner: personal account or organization.
2. Do not initialize it with an additional README, licence, or `.gitignore`; this package already
   contains them.
3. Extract the release archive and inspect `git status --short` after initializing the repository.
4. Replace any `OWNER/REPOSITORY` placeholders in badges or documentation if you later add them.
5. Push the initial `main` branch using the standard Git workflow described below.

```bash
git init -b main
git add .
git status --short
git diff --cached --check
git commit -m "chore: publish Tawam digital twin alpha"
git remote add origin https://github.com/OWNER/tawam.git
git push -u origin main
```

## Repository settings

- [ ] Set the repository description to: “Event-sourced digital twin reference application with governed BDI agents and SimPy simulation.”
- [ ] Add topics such as `digital-twin`, `manufacturing`, `bdi-agents`, `simpy`, `event-sourcing`, and `apache-2.0`.
- [ ] Enable Issues and Discussions only if maintainers will actively moderate them.
- [ ] Enable private vulnerability reporting (or document the private security contact for the organization).
- [ ] Enable Dependabot alerts and grouped version updates.
- [ ] Enable CodeQL scanning and review every alert; do not dismiss alerts merely to obtain a green badge.
- [ ] Protect `main`: require pull requests, passing CI, and at least one review where the team size allows it.
- [ ] Require conversation resolution and prevent force pushes/deletion of `main`.
- [ ] Review GitHub Actions permissions; workflows here use read-only permissions unless an artifact/release requires more.

## First CI run

- [ ] Confirm the Python matrix passes on 3.12 and 3.13.
- [ ] Confirm PostgreSQL contract tests run against the disposable service in CI.
- [ ] Confirm browser-module parsing and the real Chromium workflow pass.
- [ ] Confirm the licence/secret scan is understood; review MPL and all transitive notices.
- [ ] Confirm the installed-wheel smoke test finds web assets and migrations outside the checkout.
- [ ] Resolve failures at source; do not edit feature status to hide failing evidence.

## First alpha tag

When all release jobs are green and the owner approves the partial-item disclosure:

```bash
git tag -a v0.1.0-alpha -m "Tawam 0.1.0 alpha"
git push origin v0.1.0-alpha
```

The release workflow builds a wheel and source distribution, uploads the build artifacts, and
opens a **draft GitHub Release** for version tags. Inspect the generated files and `NOTICE`, verify
the changelog and release notes, then publish the draft deliberately. The workflow does not sign
artifacts; add an organisation-approved signing and provenance process before claiming signed
releases. This repository archive itself is a source package, not a signed binary release.

## Branch and release policy

- `main` should always represent the latest reviewed, CI-checked source.
- Use focused pull requests; include test evidence and migration/rollback notes.
- Tag releases with SemVer-compatible names. Alpha releases must remain clearly marked as
  pre-production.
- Do not create a “stable” release while OIDC, React acceptance, PostgreSQL CI, or required
  security review remains unresolved.
