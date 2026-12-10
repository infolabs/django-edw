"""Self-computing 'Graft for EDW' efficiency telemetry (§6)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

# Conservative empirically measured defaults on EDW REST endpoints
DEFAULT_AVG_ENTITY_JSON_BYTES = 3100
DEFAULT_SLICE_POLL_JSON_BYTES = 2400
DEFAULT_TERM_DISCOVERY_BYTES = 41000


def estimate_tokens(byte_count: int) -> int:
    if byte_count <= 0:
        return 0
    return int(math.ceil(byte_count / 4.0))


@dataclass
class SessionTelemetry:
    """Cumulative efficiency counters for the current MCP server process."""

    calls_count: int = 0
    total_output_tokens: int = 0
    total_baseline_tokens: int = 0
    total_tokens_saved: int = 0
    total_ui_offload_tokens: int = 0
    total_equivalent_rest_calls: int = 0
    total_expanded_nodes: int = 0
    total_entities_aggregated: int = 0

    def record(self, metrics: dict[str, Any]) -> None:
        self.calls_count += 1
        self.total_output_tokens += int(metrics.get("output_tokens", 0))
        self.total_baseline_tokens += int(metrics.get("baseline_tokens", 0))
        self.total_tokens_saved += int(metrics.get("tokens_saved", 0))
        self.total_ui_offload_tokens += int(metrics.get("ui_offload_tokens", 0))
        self.total_equivalent_rest_calls += int(metrics.get("equivalent_rest_calls", 1))
        self.total_expanded_nodes += int(metrics.get("expanded_terms_count", 0))
        self.total_entities_aggregated += int(metrics.get("entities_aggregated", 0))


SESSION_TELEMETRY = SessionTelemetry()


def compute_graft_telemetry(
    *,
    output_text: str,
    structured_bytes: int = 0,
    entities_aggregated: int = 0,
    equivalent_rest_calls: int = 1,
    input_concepts_count: int = 0,
    expanded_terms_count: int = 0,
    term_discovery_bytes: int = DEFAULT_TERM_DISCOVERY_BYTES,
    avg_entity_json_bytes: int = DEFAULT_AVG_ENTITY_JSON_BYTES,
    raw_records_exposed: int = 0,
    explicit_baseline_bytes: int | None = None,
) -> dict[str, Any]:
    """Compute conservative Graft-style token & step savings for one tool call."""
    output_bytes = len(output_text.encode("utf-8"))
    output_tokens = estimate_tokens(output_bytes)
    ui_offload_tokens = estimate_tokens(max(0, structured_bytes))

    if explicit_baseline_bytes is not None:
        baseline_bytes = max(output_bytes, int(explicit_baseline_bytes))
    else:
        raw_dump_bytes = max(0, int(entities_aggregated)) * int(avg_entity_json_bytes)
        slice_poll_bytes = max(1, int(equivalent_rest_calls)) * DEFAULT_SLICE_POLL_JSON_BYTES
        candidates = [b for b in (raw_dump_bytes, slice_poll_bytes) if b > 0]
        core_bytes = min(candidates) if candidates else slice_poll_bytes
        baseline_bytes = max(output_bytes, core_bytes + max(0, int(term_discovery_bytes)))

    baseline_tokens = estimate_tokens(baseline_bytes)
    tokens_saved = max(0, baseline_tokens - output_tokens)
    savings_pct = round((tokens_saved / baseline_tokens) * 100.0, 1) if baseline_tokens > 0 else 0.0

    metrics = {
        "output_bytes": output_bytes,
        "output_tokens": output_tokens,
        "baseline_bytes": baseline_bytes,
        "baseline_tokens": baseline_tokens,
        "tokens_saved": tokens_saved,
        "savings_pct": savings_pct,
        "ui_offload_bytes": max(0, int(structured_bytes)),
        "ui_offload_tokens": ui_offload_tokens,
        "equivalent_rest_calls": max(1, int(equivalent_rest_calls)),
        "input_concepts_count": max(0, int(input_concepts_count)),
        "expanded_terms_count": max(0, int(expanded_terms_count)),
        "entities_aggregated": max(0, int(entities_aggregated)),
        "raw_records_exposed": max(0, int(raw_records_exposed)),
    }
    SESSION_TELEMETRY.record(metrics)
    return metrics


def format_telemetry_footer(metrics: dict[str, Any]) -> str:
    """Format one-line machine-readable footer modeled after Trail/Graft."""
    saved = f"{metrics['tokens_saved']:,}"
    pct = metrics["savings_pct"]
    out_tok = f"{metrics['output_tokens']:,}"
    base_tok = f"{metrics['baseline_tokens']:,}"
    k_calls = metrics["equivalent_rest_calls"]
    m_in = metrics["input_concepts_count"]
    m_exp = metrics["expanded_terms_count"]
    agg = f"{metrics['entities_aggregated']:,}"
    raw_exp = metrics["raw_records_exposed"]
    parts = [
        f"[edw-graft] tokens saved ≈ {saved} ({pct}%) — output ≈ {out_tok} tok vs REST baseline ≈ {base_tok} tok",
        f"REST calls: {k_calls} → 1",
    ]
    if m_exp > 0:
        parts.append(f"ontology: {m_in} → {m_exp} nodes")
    if metrics["entities_aggregated"] > 0:
        parts.append(f"aggregated: {agg} entities ({raw_exp} raw records exposed)")
    return " | ".join(parts)
