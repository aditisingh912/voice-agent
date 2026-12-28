"""RAG Agent: Grounded FAQ & Price List lookup with strict 'I don't know -> human handoff' policy."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.config import Settings
from app.models.schemas import AgentState
from app.rag.knowledge_base import answer_faq_question
from app.tracing.langsmith_tracer import traceable


@traceable(name="rag_faq_agent", run_type="retriever")
def rag_agent_node(state: AgentState, settings: Settings) -> dict[str, Any]:
    """Answer customer FAQ/price questions from faq_and_pricing.md, or escalate cleanly if unknown."""
    details = state.get("extracted_details") or {}
    question = details.get("faq_question") or state.get("customer_utterance") or ""
    turns = list(state.get("transcript_turns", []))
    seq = list(state.get("agent_sequence", []))
    seq.append("rag_faq_agent")
    now_iso = datetime.now(timezone.utc).isoformat()

    rag_result = answer_faq_question(question=question, settings=settings)
    rag_dict = rag_result.model_dump()

    turns.append({"speaker": "agent", "node": "rag_faq_agent", "text": rag_result.answer_text, "timestamp": now_iso})

    return {
        "rag_result": rag_dict,
        "next_route": "decision",
        "transcript_turns": turns,
        "agent_sequence": seq,
    }
