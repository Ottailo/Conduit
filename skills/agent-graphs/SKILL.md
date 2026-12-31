---
name: agent-graphs
description: Design acyclic, idempotent multi-agent DAG pipelines and verify them with conduit.py lint-dag.
---

# Agent Graphs Skill

## Workflow
1. Start from `templates/dag-workflow/pipeline.json`.
2. Ensure every mutating node declares an idempotency key and zero back-edges exist.
3. Validate with `python conduit.py lint-dag <pipeline.json>`.
