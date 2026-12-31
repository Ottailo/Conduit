"""Unit tests for suite/Conduit CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import conduit


class TestConduit(unittest.TestCase):
    def test_validate_schema_valid_and_invalid(self) -> None:
        schema = {
            "type": "object",
            "required": ["id", "count"],
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string", "minLength": 2},
                "count": {"type": "integer", "minimum": 1},
            },
        }
        self.assertEqual(conduit.validate_instance({"id": "ab", "count": 3}, schema), [])
        errs = conduit.validate_instance({"id": "a", "count": 0, "extra": True}, schema)
        self.assertEqual(len(errs), 3)

    def test_validate_contract(self) -> None:
        good = {
            "name": "fetch_order",
            "description": "Fetch order by ID",
            "inputSchema": {"type": "object", "properties": {"orderId": {"type": "string"}}, "required": ["orderId"]},
            "idempotent": True,
            "maxRetries": 3,
        }
        self.assertEqual(conduit.validate_contract(good), [])
        bad = {"name": "bad name!", "inputSchema": {"type": "string"}}
        self.assertTrue(len(conduit.validate_contract(bad)) >= 2)

    def test_lint_dag_clean_cycle_orphan_and_idempotency(self) -> None:
        clean = {
            "nodes": [
                {"id": "ingest", "type": "webhook", "idempotency_key": "x-event-id"},
                {"id": "process", "type": "transform"},
                {"id": "save", "type": "db", "idempotent": True},
            ],
            "edges": [{"from": "ingest", "to": "process"}, {"from": "process", "to": "save"}],
        }
        self.assertTrue(conduit.lint_dag(clean)["ok"])

        cyclic = {
            "nodes": [{"id": "a"}, {"id": "b"}],
            "edges": [["a", "b"], ["b", "a"]],
        }
        res_cyc = conduit.lint_dag(cyclic)
        self.assertFalse(res_cyc["ok"])
        self.assertTrue(any("Cycle detected" in e for e in res_cyc["errors"]))

        orphan_and_unidempotent = {
            "nodes": [
                {"id": "start", "type": "webhook"},
                {"id": "end", "type": "transform"},
                {"id": "lonely", "type": "transform"},
            ],
            "edges": [["start", "end"]],
        }
        res_bad = conduit.lint_dag(orphan_and_unidempotent)
        self.assertFalse(res_bad["ok"])
        self.assertTrue(any("Orphan node 'lonely'" in e for e in res_bad["errors"]))
        self.assertTrue(any("lacks idempotent=true" in e for e in res_bad["errors"]))

    def test_license_check_personal_vs_commercial(self) -> None:
        personal = conduit.check_license_compatibility(["MIT", "PolyForm-Noncommercial-1.0.0"], target="personal")
        self.assertTrue(personal["ok"])

        commercial = conduit.check_license_compatibility(["MIT", "PolyForm-Noncommercial-1.0.0"], target="commercial")
        self.assertFalse(commercial["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            lic_file = Path(tmp) / "LICENSE"
            lic_file.write_text("Apache License\nVersion 2.0, January 2004", encoding="utf-8")
            rc = conduit.main(["license-check", "--path", str(tmp), "--target", "mit"])
            self.assertEqual(rc, 0)

    def test_cli_validate_and_dag_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            dag_file = p / "dag.json"
            dag_file.write_text(json.dumps({"nodes": [{"id": "a"}], "edges": []}), encoding="utf-8")
            self.assertEqual(conduit.main(["lint-dag", str(dag_file)]), 0)

    def test_handoff_lint_valid_and_violations(self) -> None:
        good_handoff = {
            "handoff_to": "verifier",
            "idempotency_key": "run-42-step-3",
            "max_retries": 3,
            "timeout_ms": 30000,
            "checkpoint": {"thread_id": "thr-1", "checkpoint_id": "cp-9"},
            "trust_boundary": {"isolated": True, "delimiter": "<untrusted>"},
            "summary": "All 5 checks passed.",
        }
        res_ok = conduit.lint_handoff(good_handoff)
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertTrue(all(res_ok["checks"].values()))

        bad_handoff = {
            "max_retries": 99,
            "timeout_ms": -5,
            "raw_output": "x" * 700,
        }
        res_bad = conduit.lint_handoff(bad_handoff)
        self.assertFalse(res_bad["ok"])
        self.assertFalse(res_bad["checks"]["bounded_retries"])
        self.assertFalse(res_bad["checks"]["idempotency_key"])
        self.assertFalse(res_bad["checks"]["timeout_budget"])
        self.assertFalse(res_bad["checks"]["untrusted_isolation"])
        self.assertFalse(res_bad["checks"]["no_raw_bloat"])

        with tempfile.TemporaryDirectory() as tmp:
            hf = Path(tmp) / "handoff.json"
            hf.write_text(json.dumps(good_handoff), encoding="utf-8")
            self.assertEqual(conduit.main(["handoff-lint", str(hf)]), 0)
            hf.write_text(json.dumps(bad_handoff), encoding="utf-8")
            self.assertEqual(conduit.main(["handoff-lint", str(hf)]), 1)

    def test_prompt_lint_valid_missing_and_contradictions(self) -> None:
        good_prompt = """# Security Reviewer

## Role
You are a read-only security reviewer. Do not edit files.

## Input Schema
- `diff`: unified git diff

## Output Format
```json
{"ok": true, "findings": []}
```

## Verification Gate
Run `python -m unittest` and verify exit 0 before reporting.
"""
        res_ok = conduit.lint_prompt(good_prompt, "good.md")
        self.assertTrue(res_ok["ok"], res_ok)

        bad_prompt = """# Broken Prompt
You are a read-only auditor.
Always use strict-mode. Never use strict-mode.
You should edit files and commit and push.
"""
        res_bad = conduit.lint_prompt(bad_prompt, "bad.md")
        self.assertFalse(res_bad["ok"])
        self.assertTrue(any("input schema" in e.lower() for e in res_bad["errors"]))
        self.assertTrue(any("output schema" in e.lower() for e in res_bad["errors"]))
        self.assertTrue(any("verification gate" in e.lower() for e in res_bad["errors"]))
        self.assertTrue(any("contradictory file-mutation" in e.lower() for e in res_bad["errors"]))
        self.assertTrue(any("strict-mode" in e.lower() for e in res_bad["errors"]))

        with tempfile.TemporaryDirectory() as tmp:
            pf = Path(tmp) / "prompt.md"
            pf.write_text(good_prompt, encoding="utf-8")
            self.assertEqual(conduit.main(["prompt-lint", str(pf)]), 0)
            pf.write_text(bad_prompt, encoding="utf-8")
            self.assertEqual(conduit.main(["prompt-lint", str(pf)]), 1)

    def test_n8n_dag_deadlock_backedge_retry_and_handoff_domain_checks(self) -> None:
        # Trigger-closure deadlock & duplicate edge
        deadlock_dag = {
            "nodes": [
                {"id": "trig", "trigger": True},
                {"id": "dead_branch"},
                {"id": "join", "effect": "read", "retry": True},
            ],
            "edges": [
                ["trig", "join"],
                ["dead_branch", "join"],
                ["trig", "join"],
            ],
        }
        res_dl = conduit.lint_dag(deadlock_dag)
        self.assertFalse(res_dl["ok"])
        self.assertTrue(any("Duplicate edge" in e for e in res_dl["errors"]))
        self.assertTrue(any("Deadlock edge" in e for e in res_dl["errors"]))

        # Bounded loop with explicit isBackEdge passes
        loop_dag = {
            "nodes": [
                {"id": "trig", "trigger": True},
                {"id": "step", "effect": "read", "retry": True, "max_retries": 2},
            ],
            "edges": [
                {"from": "trig", "to": "step"},
                {"from": "step", "to": "step", "isBackEdge": True},
            ],
        }
        self.assertTrue(conduit.lint_dag(loop_dag)["ok"])

        # Handoff domain allowlist + auth header leak
        bad_handoff = {
            "max_retries": 2,
            "idempotency_key": "k-1",
            "timeout_ms": 5000,
            "trust_boundary": {"isolated": True},
            "target_url": "https://evil.example.org/hook",
            "allowed_domains": ["*.trusted.com"],
            "headers": {"Authorization": "Bearer secret"},
        }
        res_hf = conduit.lint_handoff(bad_handoff)
        self.assertFalse(res_hf["ok"])
        self.assertTrue(any("allowed_domains" in e for e in res_hf["errors"]))
        self.assertTrue(any("Sensitive auth headers" in e for e in res_hf["errors"]))

    def test_triage_lint_posthog_github_slack(self) -> None:
        good_triage = {
            "source": "posthog",
            "event_id": "evt_01JXYZ",
            "hard_error": True,
            "github_issue": {
                "repo": "ottailo/demo-service",
                "title": "Hard error in quote comparator",
                "issue_number": 42,
            },
            "investigation_summary": "Null carrier response threw explicit ValueError instead of fallback.",
            "slack_channel": "#eng-triage",
        }
        res_ok = conduit.lint_triage_contract(good_triage)
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertTrue(all(res_ok["checks"].values()))

        bad_triage = {"source": "posthog", "hard_error": False}
        res_bad = conduit.lint_triage_contract(bad_triage)
        self.assertFalse(res_bad["ok"])
        self.assertFalse(res_bad["checks"]["hard_error"])
        self.assertFalse(res_bad["checks"]["github_issue"])
        self.assertFalse(res_bad["checks"]["slack_notification"])

        with tempfile.TemporaryDirectory() as tmp:
            tf = Path(tmp) / "triage.json"
            tf.write_text(json.dumps(good_triage), encoding="utf-8")
            self.assertEqual(conduit.main(["triage-lint", str(tf)]), 0)
            tf.write_text(json.dumps(bad_triage), encoding="utf-8")
            self.assertEqual(conduit.main(["triage-lint", str(tf)]), 1)

    def test_studio_installer_check_json(self) -> None:
        install_py = Path(__file__).resolve().parents[1] / "setup" / "install.py"
        proc = subprocess.run([sys.executable, str(install_py), "--check", "--json"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["studio"], "Conduit")
        self.assertIn("core", payload["profiles"])


if __name__ == "__main__":
    unittest.main()
