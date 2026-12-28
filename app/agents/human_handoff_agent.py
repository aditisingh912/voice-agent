"""Human Handoff Agent: Packages escalation context for human coordinators."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models.schemas import AgentState
from app.tracing.langsmith_tracer import traceable


@traceable(name="human_handoff", run_type="chain")
def human_handoff_node(state: AgentState) -> dict[str, Any]:
    """Assemble final human-handoff summary and customer transfer message."""
    seq = list(state.get("agent_sequence", []))
    seq.append("human_handoff")
    turns = list(state.get("transcript_turns", []))
    now_iso = datetime.now(timezone.utc).isoformat()

    decision = state.get("decision") or {}
    priority = decision.get("human_priority", "normal").upper()
    reason = state.get("human_handoff_reason") or decision.get("one_line_reason") or "Human review required."

    handoff_msg = (
        f"[HUMAN HANDOFF | PRIORITY={priority}] Visit {state['visit_id']} ({state.get('customer_name')}): "
        f"{reason}"
    )
    turns.append({"speaker": "system", "node": "human_handoff", "text": handoff_msg, "timestamp": now_iso})

    return {
        "final_customer_message": handoff_msg,
        "transcript_turns": turns,
        "agent_sequence": seq,
    }
