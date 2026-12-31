# Conduit

AI agents, stdio MCP servers, and workflow orchestration studio — wired with deterministic schema, DAG cycle/idempotency, handoff, and OSS license verification (`conduit.py`).

## Quickstart

```bash
python setup/install.py --check
python setup/install.py core
```

## Deterministic Gates

* `validate-schema`, `lint-dag`, `handoff-lint`, `prompt-lint`, `triage-lint`, `license-check`.

## Tests

```bash
python -m unittest
```
