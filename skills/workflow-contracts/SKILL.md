---
name: workflow-contracts
description: Validate JSON schemas, multi-agent handoff payloads, prompt contracts, and OSS license compatibility via Conduit pipelines.
---

# Workflow Contracts Skill

## Workflow
1. Run full stack validation over a workflow directory:
   ```bash
   python pipelines/validate_stack.py templates
   ```
2. Audit project dependencies against target license policies (`personal`, `commercial`, `mit`, `apache-2.0`):
   ```bash
   python pipelines/license_audit.py . --target personal
   ```
