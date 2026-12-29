# layer-17

**Layer 1 (Public)** — Generic, reusable CI/CD and build infrastructure for the two-layer repository architecture.

> **Important:** This repository is **public**. It must contain **only** generic, reusable build workflows, non-sensitive configuration, and automated security checks. Never commit proprietary source code, internal architecture, prompts, API keys, `.env` files, or credentials here.

## Two-Layer Architecture

| Layer | Visibility | Purpose |
| :--- | :--- | :--- |
| **Layer 1 (`layer-17`)** | Public | Generic, reusable GitHub Actions workflows, dependency setup, testing templates, secret scanning, and non-sensitive configuration. |
| **Layer 2 (Private Repo)** | Private | Proprietary Business Orchestrator & Mini App source code, agent logic, Orchestrator Bridge, internal architecture, prompts, business intelligence, and sensitive configuration. |

## Included Workflows

- [`.github/workflows/secret-scan.yml`](.github/workflows/secret-scan.yml) — Automated secret scanning (Gitleaks) on every push and pull request with least-privilege (`contents: read`) permissions.
- [`.github/workflows/generic-build.yml`](.github/workflows/generic-build.yml) — Reusable (`workflow_call`) generic build/test workflow with optional read-only checkout for private sources when called from trusted workflows.

## Recommended GitHub Settings (Manual Checklist)

To enforce maximum protection in the GitHub UI:
1. **Settings → Actions → General**:
   - Set *Workflow permissions* to **Read repository contents and packages permissions**.
   - Keep *Allow GitHub Actions to create and approve pull requests* **disabled**.
2. **Settings → Code security**:
   - Enable **Secret scanning** and **Push protection** (available for free on public repos).
   - Enable **Dependabot alerts**.
3. **Settings → Rules / Branches**:
   - Protect `main` (require status checks including `secret-scan`, block force pushes).

See [`SECURITY.md`](SECURITY.md) for the full security policy.
