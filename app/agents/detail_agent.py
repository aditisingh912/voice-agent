"""Detail Agent: Multilingual (Hindi/English/Hinglish) detail extraction & edge-case routing."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.config import Settings
from app.db.base import DocumentRepository
from app.llm.extractor import extract_visit_details
from app.models.schemas import AgentState
from app.tracing.langsmith_tracer import traceable


@traceable(name="detail_agent", run_type="chain")
def detail_agent_node(
    state: AgentState,
    doc_repo: DocumentRepository,
    settings: Settings,
) -> dict[str, Any]:
    """Extract appliance problem, landmark, and time slot in Hindi or English into structured JSON."""
    utterance = (state.get("customer_utterance") or "").strip()
    turns = list(state.get("transcript_turns", []))
    seq = list(state.get("agent_sequence", []))
    seq.append("detail_agent")
    now_iso = datetime.now(timezone.utc).isoformat()

    if utterance:
        turns.append({"speaker": "customer", "node": "detail_agent", "text": utterance, "timestamp": now_iso})

    details = extract_visit_details(
        utterance=utterance,
        appliance_type=state.get("appliance_type"),
        current_slot=state.get("current_slot"),
        call_status=state.get("call_status", "confirmed"),
        existing_issue=state.get("existing_issue"),
        existing_landmark=state.get("existing_landmark"),
        settings=settings,
    )
    details_dict = details.model_dump()

    doc_repo.save_extracted_details(
        {
            "visit_id": state["visit_id"],
            "customer_id": state["customer_id"],
            "raw_input": utterance,
            "language_detected": details.language_detected,
            "structured_json": details_dict,
            "confidence": details.confidence,
            "model_used": settings.gemini_model if settings.agent_mode == "live" else "deterministic-multilingual-v1",
        }
    )

    # Route 1: DND opt-out (Case 8)
    if details.dnd_requested or details.intent == "dnd_opt_out":
        reply = "Understood. We have opted your number out on our Do-Not-Call list and will not contact you again. Goodbye."
        turns.append({"speaker": "agent", "node": "detail_agent", "text": reply, "timestamp": now_iso})
        return {
            "extracted_details": details_dict,
            "detail_reply": reply,
            "call_status": "dnd_opt_out",
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Route 2: Emergency burning smell / electrical hazard (Case 6)
    if details.urgency == "emergency":
        reply = (
            "URGENT SAFETY WARNING: Please switch off the appliance and turn off the main MCB immediately. "
            "Do not unplug or touch damaged wires while wet, and do not switch it back on. "
            "I am escalating your case immediately to our senior human safety dispatcher."
        )
        turns.append({"speaker": "agent", "node": "detail_agent", "text": reply, "timestamp": now_iso})
        return {
            "extracted_details": details_dict,
            "detail_reply": reply,
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Route 3: FAQ / price question detected (Case 7 or known FAQ like V03)
    if details.has_faq_question and details.faq_question:
        reply = "Let me check our official FAQ and price list for your question right away."
        turns.append({"speaker": "agent", "node": "detail_agent", "text": reply, "timestamp": now_iso})
        return {
            "extracted_details": details_dict,
            "detail_reply": reply,
            "next_route": "rag",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Route 4: Intent reversal / unavailable (Case 3)
    if not details.customer_available or details.intent == "cancel":
        reply = (
            "Thank you for letting us know you will not be home. "
            "We have cancelled tomorrow's visit so our technician does not arrive at a locked home."
        )
        turns.append({"speaker": "agent", "node": "detail_agent", "text": reply, "timestamp": now_iso})
        return {
            "extracted_details": details_dict,
            "detail_reply": reply,
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Route 5: Ambiguous time / needs clarification (Case 4)
    if details.needs_clarification:
        reply = (
            "Your preferred timing is a bit unclear. Please confirm an exact 2-hour slot "
            "(14:00-16:00 or 16:00-18:00), or our coordinator will call to lock your slot."
        )
        turns.append({"speaker": "agent", "node": "detail_agent", "text": reply, "timestamp": now_iso})
        return {
            "extracted_details": details_dict,
            "detail_reply": reply,
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Route 6: Complete details gathered -> Decision Agent
    reply = (
        f"Captured details ({details.language_detected}): problem='{details.appliance_problem}', "
        f"landmark='{details.address_landmark}', slot='{details.preferred_time_slot}'."
    )
    turns.append({"speaker": "agent", "node": "detail_agent", "text": reply, "timestamp": now_iso})
    return {
        "extracted_details": details_dict,
        "detail_reply": reply,
        "next_route": "decision",
        "transcript_turns": turns,
        "agent_sequence": seq,
    }
