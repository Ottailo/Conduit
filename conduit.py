#!/usr/bin/env python3
"""Conduit CLI: schema/contract validation, DAG linting, and OSS license checks."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# --- JSON Schema Validator ---

_TYPE_MAP: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
    "null": (type(None),),
}


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    types = _TYPE_MAP.get(expected)
    return isinstance(value, types) if types else True


def _resolve_ref(ref: str, root_schema: dict[str, Any]) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    node: Any = root_schema
    for part in ref[2:].split("/"):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node if isinstance(node, dict) else None


def validate_instance(
    data: Any,
    schema: dict[str, Any],
    path: str = "$",
    root_schema: dict[str, Any] | None = None,
) -> list[str]:
    """Validate a JSON value against a JSON Schema subset; return error strings."""
    root = root_schema or schema
    errors: list[str] = []

    if "$ref" in schema:
        resolved = _resolve_ref(schema["$ref"], root)
        if resolved is None:
            return [f"{path}: unresolved $ref '{schema['$ref']}'"]
        return validate_instance(data, resolved, path, root)

    if "allOf" in schema:
        for sub in schema["allOf"]:
            errors.extend(validate_instance(data, sub, path, root))

    if "anyOf" in schema:
        if not any(not validate_instance(data, sub, path, root) for sub in schema["anyOf"]):
            errors.append(f"{path}: does not match anyOf schemas")

    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if not validate_instance(data, sub, path, root))
        if matches != 1:
            errors.append(f"{path}: expected exactly 1 match for oneOf, got {matches}")

    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: value {data!r} not in enum {schema['enum']!r}")

    expected_type = schema.get("type")
    if expected_type is not None:
        allowed = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_matches_type(data, t) for t in allowed):
            errors.append(f"{path}: expected type {expected_type!r}, got {type(data).__name__}")
            return errors

    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            errors.append(f"{path}: length {len(data)} < minLength {schema['minLength']}")
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            errors.append(f"{path}: length {len(data)} > maxLength {schema['maxLength']}")
        if "pattern" in schema and re.search(schema["pattern"], data) is None:
            errors.append(f"{path}: string does not match pattern {schema['pattern']!r}")

    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: {data} < minimum {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: {data} > maximum {schema['maximum']}")

    if isinstance(data, dict):
        for req in schema.get("required", []):
            if req not in data:
                errors.append(f"{path}: missing required property '{req}'")
        props = schema.get("properties", {})
        add_props = schema.get("additionalProperties", True)
        for key, val in data.items():
            if key in props:
                errors.extend(validate_instance(val, props[key], f"{path}.{key}", root))
            elif add_props is False:
                errors.append(f"{path}: additional property '{key}' is not allowed")
            elif isinstance(add_props, dict):
                errors.extend(validate_instance(val, add_props, f"{path}.{key}", root))

    if isinstance(data, list):
        if "minItems" in schema and len(data) < schema["minItems"]:
            errors.append(f"{path}: array length {len(data)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(data) > schema["maxItems"]:
            errors.append(f"{path}: array length {len(data)} > maxItems {schema['maxItems']}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(data):
                errors.extend(validate_instance(item, item_schema, f"{path}[{idx}]", root))

    return errors


def validate_contract(contract: dict[str, Any]) -> list[str]:
    """Validate an MCP/agent tool contract has name, schema, and bounded/idempotent metadata."""
    contract_schema: dict[str, Any] = {
        "type": "object",
        "required": ["name", "inputSchema"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "pattern": r"^[a-zA-Z0-9_.-]+$"},
            "description": {"type": "string", "minLength": 1},
            "inputSchema": {
                "type": "object",
                "required": ["type"],
                "properties": {
                    "type": {"type": "string", "enum": ["object"]},
                    "properties": {"type": "object"},
                    "required": {"type": "array", "items": {"type": "string"}},
                },
            },
            "idempotent": {"type": "boolean"},
            "effect": {"type": "string", "enum": ["read", "write"]},
            "destructive": {"type": "boolean"},
            "maxRetries": {"type": "integer", "minimum": 0, "maximum": 10},
        },
    }
    errs = validate_instance(contract, contract_schema)
    if (contract.get("maxRetries") or 0) > 0 and contract.get("effect") != "read" and contract.get("idempotent") is not True:
        errs.append("$.maxRetries: non-read tool with maxRetries > 0 must declare idempotent: true")
    return errs


# --- DAG Linter ---

def _parse_dag(raw: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str, bool]], list[str]]:
    """Normalize {nodes, edges} or adjacency-list DAG into (nodes_by_id, (src, dst, is_back_edge), parse_errors)."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[tuple[str, str, bool]] = []
    errors: list[str] = []

    if "nodes" in raw:
        for item in raw.get("nodes", []):
            if isinstance(item, str):
                nodes[item] = {"id": item}
            elif isinstance(item, dict) and "id" in item:
                nid = str(item["id"])
                nodes[nid] = item
            else:
                errors.append(f"Invalid node entry: {item!r}")
        for edge in raw.get("edges", []):
            if isinstance(edge, (list, tuple)) and len(edge) == 2:
                edges.append((str(edge[0]), str(edge[1]), False))
            elif isinstance(edge, dict) and "from" in edge and "to" in edge:
                edges.append((str(edge["from"]), str(edge["to"]), bool(edge.get("isBackEdge"))))
            elif isinstance(edge, dict) and "source" in edge and "target" in edge:
                edges.append((str(edge["source"]), str(edge["target"]), bool(edge.get("isBackEdge"))))
            else:
                errors.append(f"Invalid edge entry: {edge!r}")
    else:
        for src, targets in raw.items():
            nodes[str(src)] = {"id": str(src)}
            if isinstance(targets, list):
                for dst in targets:
                    edges.append((str(src), str(dst), False))
                    nodes.setdefault(str(dst), {"id": str(dst)})
    return nodes, edges, errors


def lint_dag(raw: dict[str, Any], require_idempotency: bool = True) -> dict[str, Any]:
    """Check DAG for cycles, unreachable-predecessor deadlocks, duplicate edges, and idempotency/retry bounds."""
    nodes, edges, errors = _parse_dag(raw)
    warnings: list[str] = []

    adj: dict[str, list[str]] = defaultdict(list)
    in_deg: dict[str, int] = {nid: 0 for nid in nodes}
    orig_in: dict[str, int] = {nid: 0 for nid in nodes}
    out_deg: dict[str, int] = {nid: 0 for nid in nodes}
    seen_edges: set[tuple[str, str, bool]] = set()

    for src, dst, is_back_edge in edges:
        if src not in nodes:
            errors.append(f"Dangling edge source '{src}' not declared in nodes")
        if dst not in nodes:
            errors.append(f"Dangling edge target '{dst}' not declared in nodes")
        if (src, dst, is_back_edge) in seen_edges:
            errors.append(f"Duplicate edge '{src}' -> '{dst}'")
            continue
        seen_edges.add((src, dst, is_back_edge))
        if src in nodes and dst in nodes:
            out_deg[src] += 1
            orig_in[dst] += 1
            if not is_back_edge:
                adj[src].append(dst)
                in_deg[dst] += 1

    # Kahn's topological sort on forward edges to detect cycles
    queue = deque([nid for nid, deg in in_deg.items() if deg == 0])
    visited_count = 0
    while queue:
        cur = queue.popleft()
        visited_count += 1
        for nxt in adj[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                queue.append(nxt)

    if visited_count < len(nodes):
        cyclic = sorted(nid for nid, deg in in_deg.items() if deg > 0)
        errors.append(f"Cycle detected involving nodes: {', '.join(cyclic)}")

    # Orphan check (isolated nodes in a multi-node graph)
    if len(nodes) > 1:
        for nid in sorted(nodes):
            if orig_in[nid] == 0 and out_deg[nid] == 0:
                errors.append(f"Orphan node '{nid}' has no incoming or outgoing edges")

    # Trigger reachability & unreachable-predecessor deadlock check (n8n pattern)
    explicit_triggers = [nid for nid, meta in nodes.items() if meta.get("trigger") or str(meta.get("type", "")).lower() == "trigger"]
    if explicit_triggers and len(nodes) > 1:
        reachable: set[str] = set(explicit_triggers)
        bfs = deque(explicit_triggers)
        while bfs:
            cur = bfs.popleft()
            for nxt in adj[cur]:
                if nxt not in reachable:
                    reachable.add(nxt)
                    bfs.append(nxt)
        for src, dst, _ in edges:
            if dst in reachable and src not in reachable:
                errors.append(f"Deadlock edge '{src}' -> '{dst}': reachable node depends on unreachable predecessor")
        for nid in sorted(set(nodes) - reachable):
            if orig_in[nid] > 0 or out_deg[nid] > 0:
                errors.append(f"Unreachable node '{nid}' is disconnected from trigger entrypoints")

    # Restrictive-wins idempotency & bounded retry checks
    side_effect_types = {"webhook", "queue", "http", "db", "tool", "mutation", "email", "payment"}
    for nid, meta in sorted(nodes.items()):
        ntype = str(meta.get("type", "")).lower()
        effect = str(meta.get("effect", "")).lower()
        is_mutating = bool(meta.get("mutating")) or ntype in side_effect_types or effect == "write"
        has_idem = bool(meta.get("idempotent")) or bool(meta.get("idempotency_key"))
        if require_idempotency and is_mutating and not has_idem:
            errors.append(f"Node '{nid}' (type={ntype or 'mutating'}) lacks idempotent=true or idempotency_key")
        if "max_retries" in meta and (not isinstance(meta["max_retries"], int) or meta["max_retries"] < 0):
            errors.append(f"Node '{nid}' has invalid max_retries={meta['max_retries']!r}")
        if meta.get("retry"):
            if "max_retries" not in meta:
                warnings.append(f"Node '{nid}' enables retry without bounded max_retries")
            if effect != "read" and not has_idem:
                errors.append(f"Node '{nid}' enables retry without effect='read' or idempotent/idempotency_key")

    return {
        "ok": len(errors) == 0,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "errors": errors,
        "warnings": warnings,
    }


# --- Multi-Agent Handoff / Checkpoint Contract Linter ---

_RAW_BLOAT_KEYS = {
    "raw_output",
    "raw_stdout",
    "raw_stderr",
    "raw_html",
    "raw_response",
    "full_transcript",
    "raw_dump",
    "unbounded_log",
}


def _scan_raw_bloat(obj: Any, path: str, max_field_chars: int, max_raw_chars: int, errors: list[str]) -> None:
    """Recursively detect raw-output bloat or oversized string payloads."""
    if isinstance(obj, dict):
        for key, val in obj.items():
            key_low = str(key).lower()
            child_path = f"{path}.{key}"
            if key_low in _RAW_BLOAT_KEYS and isinstance(val, str) and len(val) > max_raw_chars:
                errors.append(
                    f"{child_path}: raw-output bloat ({len(val)} chars > {max_raw_chars}); pass a digest or artifact path"
                )
            elif isinstance(val, str) and len(val) > max_field_chars:
                errors.append(
                    f"{child_path}: oversized string field ({len(val)} chars > {max_field_chars})"
                )
            else:
                _scan_raw_bloat(val, child_path, max_field_chars, max_raw_chars, errors)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_raw_bloat(item, f"{path}[{idx}]", max_field_chars, max_raw_chars, errors)


def lint_handoff(
    contract: dict[str, Any],
    max_payload_bytes: int = 32768,
    max_field_chars: int = 8192,
    max_raw_chars: int = 512,
) -> dict[str, Any]:
    """Validate multi-agent handoff/checkpoint contract for bounded retries, idempotency, timeout, isolation, and bloat."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(contract, dict):
        return {
            "ok": False,
            "errors": ["Handoff contract must be a JSON object"],
            "warnings": [],
            "checks": {},
        }

    # 1. Bounded retries (LangGraph RetryPolicy / CrewAI max_retry_limit)
    retry_policy = contract.get("retry_policy") if isinstance(contract.get("retry_policy"), dict) else {}
    max_retries = contract.get(
        "max_retries",
        contract.get("maxRetries", retry_policy.get("max_attempts", retry_policy.get("maxRetries"))),
    )
    if max_retries is None:
        errors.append("Missing bounded retry limit: provide 'max_retries', 'maxRetries', or 'retry_policy.max_attempts'")
    elif not isinstance(max_retries, int) or isinstance(max_retries, bool) or max_retries < 0 or max_retries > 10:
        errors.append(f"Unbounded or invalid retry limit {max_retries!r}; must be integer in [0, 10]")

    backoff = retry_policy.get("backoff_factor", contract.get("backoff_factor"))
    if backoff is not None and (not isinstance(backoff, (int, float)) or isinstance(backoff, bool) or backoff < 0):
        errors.append(f"Invalid backoff_factor {backoff!r}; must be non-negative number")

    # 2. Idempotency key & checkpoint identity
    idem_key = contract.get("idempotency_key", contract.get("idempotencyKey"))
    if not isinstance(idem_key, str) or not idem_key.strip():
        errors.append("Missing or empty 'idempotency_key' (or 'idempotencyKey')")

    checkpoint = contract.get("checkpoint")
    if isinstance(checkpoint, dict):
        if not checkpoint.get("checkpoint_id") and not checkpoint.get("thread_id"):
            errors.append("Checkpoint object must declare 'checkpoint_id' or 'thread_id'")

    # 3. Timeout budget (OmniRoute timeoutMs / LangGraph TimeoutPolicy)
    timeout_ms = contract.get("timeout_ms", contract.get("timeoutMs"))
    timeout_sec = contract.get("timeout_seconds", contract.get("timeoutSeconds"))
    if timeout_ms is None and timeout_sec is None:
        errors.append("Missing timeout budget: provide 'timeout_ms'/'timeoutMs' or 'timeout_seconds'")
    elif timeout_ms is not None:
        if not isinstance(timeout_ms, (int, float)) or isinstance(timeout_ms, bool) or timeout_ms <= 0 or timeout_ms > 3_600_000:
            errors.append(f"Invalid timeout_ms {timeout_ms!r}; must be in (0, 3600000]")
    elif timeout_sec is not None:
        if not isinstance(timeout_sec, (int, float)) or isinstance(timeout_sec, bool) or timeout_sec <= 0 or timeout_sec > 3600:
            errors.append(f"Invalid timeout_seconds {timeout_sec!r}; must be in (0, 3600]")

    # 4. Untrusted-data isolation boundary
    trust_boundary = contract.get("trust_boundary", contract.get("trustBoundary"))
    untrusted_isolated = contract.get("untrusted_isolated", contract.get("untrustedIsolated"))
    untrusted_data = contract.get("untrusted_data", contract.get("untrustedData", contract.get("external_inputs")))

    if trust_boundary is None and untrusted_isolated is None and untrusted_data is None:
        errors.append(
            "Missing untrusted-data isolation declaration ('trust_boundary', 'untrusted_isolated', or 'untrusted_data')"
        )
    else:
        if untrusted_isolated is False:
            errors.append("'untrusted_isolated' must not be false")
        if isinstance(trust_boundary, dict):
            if trust_boundary.get("isolated") is not True and trust_boundary.get("sanitized") is not True:
                errors.append("trust_boundary must set 'isolated: true' or 'sanitized: true'")
        elif isinstance(trust_boundary, str) and trust_boundary.lower() == "untrusted":
            if untrusted_isolated is not True:
                errors.append("trust_boundary='untrusted' requires 'untrusted_isolated: true'")
        if isinstance(untrusted_data, dict):
            if not (untrusted_data.get("isolated") or untrusted_data.get("sanitized") or untrusted_data.get("delimiter")):
                errors.append("untrusted_data block must declare 'isolated: true', 'sanitized: true', or 'delimiter'")

    # 5. Domain allowlist & forwarded credential-header hygiene (n8n boundary pattern)
    target_url = contract.get("target_url", contract.get("url"))
    allowed_domains = contract.get("allowed_domains")
    if isinstance(target_url, str) and target_url.strip():
        if "\\" in target_url or "%" in urlparse(target_url).netloc or "@" in urlparse(target_url).netloc:
            errors.append(f"Unsafe target_url '{target_url}': contains backslash, percent-encoding, or embedded credentials")
        elif isinstance(allowed_domains, list) and allowed_domains:
            host = (urlparse(target_url).hostname or "").lower()
            matched = any(
                host == d.lower() or (d.startswith("*.") and host.endswith("." + d[2:].lower()))
                for d in allowed_domains if isinstance(d, str)
            )
            if not matched:
                errors.append(f"target_url host '{host}' is not in allowed_domains")

    headers = contract.get("headers")
    if isinstance(headers, dict):
        leaked = [k for k in headers if str(k).lower() in {"authorization", "cookie", "set-cookie", "x-api-key"}]
        if leaked:
            errors.append(f"Sensitive auth headers forwarded in handoff contract: {', '.join(sorted(leaked))}")

    # 6. No raw-output bloat
    serialized_bytes = len(json.dumps(contract, ensure_ascii=False).encode("utf-8"))
    if serialized_bytes > max_payload_bytes:
        errors.append(f"Handoff payload size {serialized_bytes} bytes exceeds budget {max_payload_bytes} bytes")
    _scan_raw_bloat(contract, "$", max_field_chars, max_raw_chars, errors)

    if "handoff_to" not in contract and "target_agent" not in contract and "next" not in contract:
        warnings.append("No explicit 'handoff_to', 'target_agent', or 'next' recipient declared")

    return {
        "ok": len(errors) == 0,
        "bytes": serialized_bytes,
        "errors": errors,
        "warnings": warnings,
        "checks": {
            "bounded_retries": max_retries is not None and not any("retry" in e.lower() for e in errors),
            "idempotency_key": isinstance(idem_key, str) and bool(idem_key.strip()),
            "timeout_budget": not any("timeout" in e.lower() for e in errors),
            "untrusted_isolation": not any("isolation" in e.lower() or "untrusted" in e.lower() or "trust_boundary" in e.lower() for e in errors),
            "no_raw_bloat": not any("bloat" in e.lower() or "oversized" in e.lower() or "exceeds budget" in e.lower() for e in errors),
        },
    }


def lint_triage_contract(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a PostHog/telemetry -> GitHub issue -> Slack engineering triage contract."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return {"ok": False, "errors": ["Triage contract must be a JSON object"], "checks": {}}

    source = payload.get("source")
    if not isinstance(source, str) or not source.strip():
        errors.append("Missing non-empty telemetry 'source' (e.g. 'posthog')")

    error_id = payload.get("error_id") or payload.get("event_id")
    if not isinstance(error_id, str) or not error_id.strip():
        errors.append("Missing non-empty 'error_id' or 'event_id'")

    if payload.get("hard_error") is not True:
        errors.append("Triage contract must set 'hard_error: true' (no silent fallbacks)")

    issue = payload.get("github_issue")
    if not isinstance(issue, dict):
        errors.append("Missing 'github_issue' object")
    else:
        if not isinstance(issue.get("repo"), str) or "/" not in issue["repo"]:
            errors.append("github_issue.repo must be 'owner/repo'")
        if not isinstance(issue.get("title"), str) or not issue["title"].strip():
            errors.append("github_issue.title must be non-empty")
        if not issue.get("issue_url") and not isinstance(issue.get("issue_number"), int):
            errors.append("github_issue must include 'issue_url' or integer 'issue_number'")

    summary = payload.get("investigation_summary") or payload.get("root_cause")
    if not isinstance(summary, str) or not summary.strip():
        errors.append("Missing non-empty 'investigation_summary' or 'root_cause'")

    channel = payload.get("slack_channel") or payload.get("notification_channel")
    if not isinstance(channel, str) or not channel.strip():
        errors.append("Missing non-empty 'slack_channel' or 'notification_channel'")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "checks": {
            "telemetry_source": not any("source" in e or "error_id" in e for e in errors),
            "hard_error": not any("hard_error" in e for e in errors),
            "github_issue": not any("github_issue" in e for e in errors),
            "investigation_summary": not any("investigation_summary" in e for e in errors),
            "slack_notification": not any("slack_channel" in e for e in errors),
        },
    }


# --- Prompt Contract Linter ---

_CONTRADICTION_PAIRS: list[tuple[str, str, str]] = [
    (
        r"\b(read[- ]only|do not edit|never edit|must not modify|no file edits?)\b",
        r"(?<!do not )(?<!must not )(?<!never )(?<!no )\b(edit files?|write code|apply changes|modify files?|commit and push)\b",
        "Contradictory file-mutation rules (read-only vs edit/write)",
    ),
    (
        r"\b(never fabricate|only verified facts?|do not guess|zero fabrication)\b",
        r"(?<!do not )(?<!never )(?<!must not )\b(fill in missing|make up|extrapolate missing|guess plausible)\b",
        "Contradictory factuality rules (never fabricate vs guess/fill in)",
    ),
    (
        r"\b(be concise|one[- ]line|keep responses? short)\b",
        r"(?<!do not )(?<!never )(?<!must not )\b(exhaustive essay|include full raw logs?|verbose dump)\b",
        "Contradictory verbosity rules (concise vs exhaustive/raw dump)",
    ),
]


def lint_prompt(text: str, source_name: str = "<prompt>") -> dict[str, Any]:
    """Validate a Markdown prompt contract for role, input/output schema, verification gate, and rule consistency."""
    errors: list[str] = []
    warnings: list[str] = []
    low = text.lower()

    # 1. Explicit role
    has_role = bool(
        re.search(r"(?im)^#{1,4}\s*(role|identity|persona)\b", text)
        or re.search(r"(?im)^role\s*:", text)
        or re.search(r"(?i)\byou are\s+(a|an|the)\b", text)
        or (text.lstrip().startswith("---") and bool(re.search(r"(?im)^(name|role)\s*:", text)))
    )
    if not has_role:
        errors.append("Missing explicit role/persona declaration (e.g. '## Role', 'Role:', or 'You are a ...')")

    # 2. Input / Output schema
    has_input = bool(
        re.search(r"(?im)^#{1,4}\s*inputs?\b", text)
        or re.search(r"(?i)\binput[_\s-]*schema\b", text)
        or re.search(r"(?im)^inputs?\s*:", text)
    )
    has_output = bool(
        re.search(r"(?im)^#{1,4}\s*outputs?\b", text)
        or re.search(r"(?i)\boutput[_\s-]*(schema|format|contract)\b", text)
        or re.search(r"(?im)^outputs?\s*:", text)
        or re.search(r"(?im)^#{1,4}\s*format\b", text)
    )
    if not has_input:
        errors.append("Missing explicit input schema/section (e.g. '## Input', 'Input Schema', or 'Inputs:')")
    if not has_output:
        errors.append("Missing explicit output schema/format (e.g. '## Output', 'Output Schema', or 'Output Format')")

    # 3. Verification gate
    has_verification = bool(
        re.search(r"(?im)^#{1,4}\s*(verification|validation|acceptance criteria|definition of done|checks?)\b", text)
        or re.search(r"(?i)\b(verification gate|exit\s+0|must verify|hard rules?)\b", text)
    )
    if not has_verification:
        errors.append("Missing verification gate (e.g. '## Verification', 'Verification Gate', or 'Acceptance Criteria')")

    # 4. Zero contradictory rules
    for pat_a, pat_b, message in _CONTRADICTION_PAIRS:
        if re.search(pat_a, low) and re.search(pat_b, low):
            errors.append(message)

    # Check direct always/never polarity collisions on the same target phrase
    always_targets = set(re.findall(r"(?i)\b(?:always|must)\s+(?:use|include|run|emit)\s+([a-z0-9_-]{3,30})", text))
    never_targets = set(re.findall(r"(?i)\b(?:never|must not|do not)\s+(?:use|include|run|emit)\s+([a-z0-9_-]{3,30})", text))
    for conflict in sorted({t.lower() for t in always_targets} & {t.lower() for t in never_targets}):
        errors.append(f"Contradictory directive for '{conflict}' (both required and forbidden)")

    if not re.search(r"```", text):
        warnings.append("No fenced example or schema block found in prompt")

    return {
        "ok": len(errors) == 0,
        "file": source_name,
        "errors": errors,
        "warnings": warnings,
        "sections": {
            "role": has_role,
            "input_schema": has_input,
            "output_schema": has_output,
            "verification_gate": has_verification,
        },
    }


# --- OSS License Compatibility Checker ---

LICENSE_CATALOG: dict[str, dict[str, Any]] = {
    "MIT": {"category": "permissive", "commercial": True, "copyleft": False},
    "Apache-2.0": {"category": "permissive", "commercial": True, "copyleft": False},
    "BSD-2-Clause": {"category": "permissive", "commercial": True, "copyleft": False},
    "BSD-3-Clause": {"category": "permissive", "commercial": True, "copyleft": False},
    "ISC": {"category": "permissive", "commercial": True, "copyleft": False},
    "Unlicense": {"category": "public-domain", "commercial": True, "copyleft": False},
    "CC0-1.0": {"category": "public-domain", "commercial": True, "copyleft": False},
    "MPL-2.0": {"category": "weak-copyleft", "commercial": True, "copyleft": True},
    "LGPL-3.0": {"category": "weak-copyleft", "commercial": True, "copyleft": True},
    "GPL-2.0": {"category": "strong-copyleft", "commercial": True, "copyleft": True},
    "GPL-3.0": {"category": "strong-copyleft", "commercial": True, "copyleft": True},
    "AGPL-3.0": {"category": "network-copyleft", "commercial": True, "copyleft": True},
    "PolyForm-Noncommercial-1.0.0": {"category": "noncommercial", "commercial": False, "copyleft": False},
    "BUSL-1.1": {"category": "source-available", "commercial": False, "copyleft": False},
}


def detect_license_text(text: str) -> str:
    """Heuristically identify SPDX license ID from LICENSE file contents."""
    low = text.lower()
    if "polyform noncommercial license" in low:
        return "PolyForm-Noncommercial-1.0.0"
    if "apache license" in low and "version 2.0" in low:
        return "Apache-2.0"
    if "permission is hereby granted, free of charge" in low:
        return "MIT"
    if "gnu affero general public license" in low:
        return "AGPL-3.0"
    if "gnu general public license" in low:
        return "GPL-3.0" if "version 3" in low else "GPL-2.0"
    if "mozilla public license" in low and "2.0" in low:
        return "MPL-2.0"
    if "redistribution and use in source and binary forms" in low:
        return "BSD-3-Clause" if "neither the name" in low else "BSD-2-Clause"
    return "UNKNOWN"


def check_license_compatibility(licenses: list[str], target: str = "personal") -> dict[str, Any]:
    """Evaluate compatibility of detected SPDX licenses against a target distribution mode."""
    target_low = target.lower()
    findings: list[dict[str, str]] = []
    compatible = True

    for lic in licenses:
        info = LICENSE_CATALOG.get(lic)
        if info is None:
            findings.append({"license": lic, "status": "warn", "reason": "Unknown or custom license; manual review needed"})
            if target_low in {"mit", "apache-2.0", "commercial"}:
                compatible = False
            continue

        if target_low == "personal":
            findings.append({"license": lic, "status": "ok", "reason": f"{info['category']} allowed for personal use"})
        elif target_low == "commercial":
            if not info["commercial"]:
                compatible = False
                findings.append({"license": lic, "status": "error", "reason": f"{lic} prohibits commercial use"})
            elif info["category"] in {"strong-copyleft", "network-copyleft"}:
                compatible = False
                findings.append({"license": lic, "status": "error", "reason": f"{lic} requires copyleft source disclosure"})
            else:
                findings.append({"license": lic, "status": "ok", "reason": f"{lic} compatible with commercial use"})
        elif target_low in {"mit", "apache-2.0"}:
            if not info["commercial"] or info["copyleft"]:
                compatible = False
                findings.append({"license": lic, "status": "error", "reason": f"{lic} is incompatible with permissive {target} relicensing"})
            else:
                findings.append({"license": lic, "status": "ok", "reason": f"{lic} compatible with {target}"})
        else:
            findings.append({"license": lic, "status": "warn", "reason": f"Unrecognized target '{target}'"})

    return {"ok": compatible, "target": target, "licenses": licenses, "findings": findings}


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="conduit", description="Ottailo Conduit CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-schema", help="Validate JSON payload against a JSON Schema or tool contract")
    p_val.add_argument("input", type=Path, help="Path to JSON payload or contract file")
    p_val.add_argument("--schema", type=Path, help="Path to JSON Schema file (omit with --contract)")
    p_val.add_argument("--contract", action="store_true", help="Validate input as an MCP/agent tool contract")

    p_dag = sub.add_parser("lint-dag", help="Check DAG JSON for cycles, orphans, and idempotency")
    p_dag.add_argument("dag", type=Path, help="Path to DAG JSON file")
    p_dag.add_argument("--no-idempotency", action="store_true", help="Skip idempotency requirement on mutating nodes")

    p_lic = sub.add_parser("license-check", help="Check OSS license compatibility")
    p_lic.add_argument("--target", default="personal", choices=["personal", "commercial", "mit", "apache-2.0"])
    p_lic.add_argument("--spdx", nargs="*", default=[], help="Explicit SPDX license IDs")
    p_lic.add_argument("--path", type=Path, help="Project directory or LICENSE/engine.manifest.json file")

    p_handoff = sub.add_parser("handoff-lint", help="Validate multi-agent handoff/checkpoint contract JSON")
    p_handoff.add_argument("handoff", type=Path, help="Path to handoff contract JSON file")
    p_handoff.add_argument("--max-bytes", type=int, default=32768, help="Max serialized payload size in bytes")

    p_prompt = sub.add_parser("prompt-lint", help="Validate Markdown prompt contract")
    p_prompt.add_argument("prompt", type=Path, help="Path to Markdown prompt file")

    p_triage = sub.add_parser("triage-lint", help="Validate telemetry-to-GitHub-issue-to-Slack triage contract JSON")
    p_triage.add_argument("triage", type=Path, help="Path to triage contract JSON file")

    args = parser.parse_args(argv)

    if args.command == "validate-schema":
        payload = _load_json(args.input)
        if args.contract:
            errs = validate_contract(payload)
        elif args.schema:
            schema = _load_json(args.schema)
            errs = validate_instance(payload, schema)
        else:
            print(json.dumps({"ok": False, "errors": ["Provide --schema <file> or --contract"]}))
            return 2
        print(json.dumps({"ok": len(errs) == 0, "errors": errs}, indent=2))
        return 0 if not errs else 1

    if args.command == "lint-dag":
        raw = _load_json(args.dag)
        res = lint_dag(raw, require_idempotency=not args.no_idempotency)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.command == "license-check":
        detected = list(args.spdx)
        if args.path:
            p: Path = args.path
            if p.is_file() and p.name == "engine.manifest.json":
                manifest = _load_json(p)
                for src in manifest.get("pinnedSources", []):
                    if "license" in src:
                        detected.append(src["license"])
            elif p.is_file():
                detected.append(detect_license_text(p.read_text(encoding="utf-8", errors="ignore")))
            elif p.is_dir():
                for candidate in sorted(p.glob("LICENSE*")):
                    detected.append(detect_license_text(candidate.read_text(encoding="utf-8", errors="ignore")))
        if not detected:
            print(json.dumps({"ok": False, "errors": ["No licenses provided or detected"]}))
            return 2
        res = check_license_compatibility(detected, target=args.target)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.command == "handoff-lint":
        raw = _load_json(args.handoff)
        res = lint_handoff(raw, max_payload_bytes=args.max_bytes)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.command == "prompt-lint":
        text = args.prompt.read_text(encoding="utf-8")
        res = lint_prompt(text, source_name=str(args.prompt))
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.command == "triage-lint":
        raw = _load_json(args.triage)
        res = lint_triage_contract(raw)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
