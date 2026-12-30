# Conduit

Contract, DAG, prompt, and license validation CLI for multi-agent workflows.

## What It Does

* `validate-schema`: Validates JSON payloads against strict schema contracts before tool or agent execution.
* `lint-dag`: Detects cycles (with bounded `isBackEdge` loops), duplicate edges, trigger-reachability deadlocks, orphan nodes, and missing idempotency keys in workflow graphs.
* `handoff-lint`: Verifies agent handoff payloads enforce bounded retries, idempotency keys, timeout budgets, trust boundaries, domain allowlists, header hygiene, and payload size limits.
* `prompt-lint`: Checks prompt contracts for explicit roles, schemas, verification gates, and contradictory instructions.
* `license-check`: Audits dependency and source manifests against target distribution rules.

## Usage

```bash
python conduit.py validate-schema ./schema.json ./payload.json
python conduit.py lint-dag ./workflow.json
python conduit.py handoff-lint ./handoff.json
python conduit.py prompt-lint ./AGENT.md
```

## Tests

```bash
python -m unittest -v
```
