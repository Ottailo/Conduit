# AGENTS.md — Conduit AI Agents, MCP & Workflow Studio

You are working inside **Conduit**, an AI agent orchestration, stdio MCP server, DAG contract, and OSS license verification studio.

## Golden Rules

1. **Start with `core` (`python setup/install.py core`).** Prototype MCP servers and DAG workflows with minimal dependencies first.
2. **Never vendor upstream repositories.** Upstream frameworks are installed from PyPI/npm via `setup/install.py`.
3. **Check licenses before commercial delivery.** Flag `PolyForm-Noncommercial-1.0.0` (`GitNexus`) and `Sustainable-Use-1.0` (`n8n`) before commercial packaging.
4. **Validate every contract.** Run `python pipelines/validate_stack.py templates` and `python pipelines/license_audit.py .` before shipping.

## Task-to-Tool Routing

| What you need | Primary Tool(s) | Skill |
| --- | --- | --- |
| Stateful agent DAGs & checkpoints | `templates/dag-workflow/pipeline.json` | `skills/agent-graphs/SKILL.md` |
| Stdio JSON-RPC MCP servers | `templates/mcp-server/stdio_server.py` | `skills/mcp-servers/SKILL.md` |
| Handoff contracts, schemas & license gates | `conduit.py`, `pipelines/validate_stack.py` | `skills/workflow-contracts/SKILL.md` |
