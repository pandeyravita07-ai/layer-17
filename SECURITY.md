# Security Policy

This repository (`layer-17`) is the **public Layer 1** of a two-layer architecture. It contains **only generic, reusable build infrastructure** and **never** stores proprietary source code, internal architecture, prompts, business logic, API keys, `.env` files, tokens, or credentials.

## Core Security Rules

1. **Zero Secrets in Code or History**
   - Never commit `.env` files, API keys, private keys, service account JSONs, or tokens.
   - All pushes and pull requests are automatically scanned by `.github/workflows/secret-scan.yml` (Gitleaks).

2. **Two-Layer Separation**
   - **Public (`layer-17`)**: Generic CI/CD workflows, reusable build runners, dependency installation, and non-sensitive configuration.
   - **Private (separate repository)**: Business Orchestrator, Mini App source code, agent logic, Orchestrator Bridge, internal architecture, prompts, business intelligence, and sensitive configuration.

3. **Least-Privilege Access to Private Sources**
   - If a workflow in this repository ever needs to check out or reference a private repository, use a **fine-grained, read-only, single-repository token** (or a short-lived GitHub App installation token) stored as a repository secret—never a broad personal access token.
   - Never print, echo, or upload private source code or secrets as public build artifacts or logs.

4. **Untrusted Pull Requests & Forks**
   - Workflows triggered by `pull_request` run with `permissions: contents: read` and do **not** receive repository secrets.
   - Never use `pull_request_target` to check out and execute untrusted fork code.

5. **No Security by Obscurity**
   - Repository names are never treated as a security boundary. Access control relies on repository visibility, branch protection, least-privilege tokens, and automated secret scanning.

## Reporting a Vulnerability

If you discover a potential secret leak or security issue in this repository, please contact the repository owner privately before opening a public issue.
