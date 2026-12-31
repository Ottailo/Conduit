<p align="center">
  <img src="assets/banner.svg" alt="Conduit Agent Studio Banner" width="100%" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-2.0.0-f59e0b?style=flat-square" alt="Version 2.0.0" />
  <img src="https://img.shields.io/badge/tier-build--studio-fbbf24?style=flat-square" alt="Build Studio" />
  <img src="https://img.shields.io/badge/license-MIT-10b981?style=flat-square" alt="MIT License" />
</p>

# Conduit

**Agent graphs, stdio MCP servers, and workflow contracts — with cycle, idempotency, and license gates.**

Multi-agent workflows break in boring, expensive ways: cyclic DAG edges, missing idempotency keys on mutating steps, unbounded retries, or someone sneaking an AGPL/non-commercial package into a commercial repo. **Conduit** gives your agent clean starters (`stdio_server.py`, `pipeline.json`, `handoff.json`) and deterministic Python gates to catch all of that upfront.

```mermaid
flowchart LR
  T[templates/dag + handoff + stdio_server] --> V[pipelines/validate_stack.py]
  V -->|lint-dag + handoff-lint| L[pipelines/license_audit.py]
  L -->|license-check| OK[Ship Ready]
```

## Quickstart

```bash
git clone https://github.com/Ottailo/Conduit.git
cd Conduit
python setup/install.py --check
python setup/install.py core
```

## Deterministic Gates (`conduit.py`)

* `validate-schema`: Validates JSON payloads against JSON Schema or tool contracts.
* `lint-dag`: Detects cycles, orphan nodes, and missing `idempotency_key` fields on mutating nodes.
* `handoff-lint`: Enforces `max_retries`, `timeout_ms`, `idempotency_key`, and untrusted-data isolation on agent handoffs.
* `prompt-lint` / `triage-lint`: Validates Markdown prompt contracts and telemetry-to-issue triage payloads.
* `license-check`: Flags incompatible SPDX licenses against `personal`, `commercial`, `mit`, or `apache-2.0` targets.

## Works Anywhere

Runs on stdlib Python with zero required third-party packages. Clone into `~/Downloads/Conduit` or any project directory and run immediately.

## Tests

```bash
python -m unittest
```
