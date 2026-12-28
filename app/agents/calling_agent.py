"""Calling Agent: IVR prompt, DTMF capture (1/2/3/wrong key/no answer), and DND check."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.db.base import RelationalRepository
from app.llm.extractor import extract_details_deterministic
from app.models.schemas import AgentState, CallStatus
from app.tracing.langsmith_tracer import traceable


@traceable(name="calling_agent", run_type="chain")
def calling_agent_node(state: AgentState, repo: RelationalRepository) -> dict[str, Any]:
    """Place confirmation call, play DTMF menu, capture every outcome (incl. no_answer and wrong_key)."""
    customer_name = state.get("customer_name", "Customer")
    appliance = state.get("appliance_type", "home appliance")
    slot = state.get("current_slot", "")
    visit_id = state["visit_id"]
    customer_id = state["customer_id"]
    turns = list(state.get("transcript_turns", []))
    seq = list(state.get("agent_sequence", []))
    seq.append("calling_agent")

    calling_prompt = (
        f"Namaste {customer_name}! Calling from SevaFix Home Appliance Care regarding tomorrow's "
        f"{appliance} visit ({slot}). Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    turns.append({"speaker": "agent", "node": "calling_agent", "text": calling_prompt, "timestamp": now_iso})

    # Respect prior DND flag immediately
    if state.get("do_not_call"):
        reply = "Customer is marked Do-Not-Call; skipping outbound call."
        return {
            "calling_prompt": calling_prompt,
            "calling_reply": reply,
            "call_status": CallStatus.DND_OPT_OUT.value,
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Check if customer spoke DND immediately before DTMF
    utterance = (state.get("customer_utterance") or "").strip()
    if utterance:
        quick_check = extract_details_deterministic(utterance=utterance)
        if quick_check.dnd_requested:
            turns.append({"speaker": "customer", "node": "calling_agent", "text": utterance, "timestamp": now_iso})
            reply = "Understood. We have added your number to our Do-Not-Call list and will not call again. Goodbye."
            turns.append({"speaker": "agent", "node": "calling_agent", "text": reply, "timestamp": now_iso})
            repo.record_call_response(
                visit_id=visit_id,
                customer_id=customer_id,
                call_status=CallStatus.DND_OPT_OUT.value,
                dtmf_key=state.get("dtmf_input"),
                summary=f"Customer requested Do-Not-Call: '{utterance}'",
            )
            return {
                "calling_prompt": calling_prompt,
                "calling_reply": reply,
                "call_status": CallStatus.DND_OPT_OUT.value,
                "extracted_details": quick_check.model_dump(),
                "next_route": "decision",
                "transcript_turns": turns,
                "agent_sequence": seq,
            }

    # Case 2: No answer / timeout
    if state.get("simulated_no_answer"):
        turns.append({"speaker": "system", "node": "calling_agent", "text": "[No answer / ring timeout]", "timestamp": now_iso})
        reply = "No answer from customer. Saved response as no_answer and queued retry / human callback."
        turns.append({"speaker": "agent", "node": "calling_agent", "text": reply, "timestamp": now_iso})
        repo.record_call_response(
            visit_id=visit_id,
            customer_id=customer_id,
            call_status=CallStatus.NO_ANSWER.value,
            dtmf_key=None,
            summary="No answer on outbound confirmation call.",
        )
        return {
            "calling_prompt": calling_prompt,
            "calling_reply": reply,
            "call_status": CallStatus.NO_ANSWER.value,
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    dtmf = (state.get("dtmf_input") or "").strip()
    turns.append({"speaker": "customer", "node": "calling_agent", "dtmf": dtmf, "text": f"[Pressed {dtmf}]", "timestamp": now_iso})

    if dtmf == "1":
        reply = (
            "Thank you for pressing 1 to confirm tomorrow's visit! "
            "Please share your appliance problem, a nearby address landmark, and confirm your preferred time slot (in Hindi or English)."
        )
        turns.append({"speaker": "agent", "node": "calling_agent", "text": reply, "timestamp": now_iso})
        repo.record_call_response(
            visit_id=visit_id,
            customer_id=customer_id,
            call_status=CallStatus.CONFIRMED.value,
            dtmf_key="1",
            summary="Pressed 1 to confirm visit; proceeding to Detail Agent.",
        )
        return {
            "calling_prompt": calling_prompt,
            "calling_reply": reply,
            "call_status": CallStatus.CONFIRMED.value,
            "next_route": "detail",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    if dtmf == "2":
        reply = (
            "Thank you for pressing 2. We have cancelled tomorrow's technician visit "
            "so no one visits unnecessarily. Feel free to rebook anytime!"
        )
        turns.append({"speaker": "agent", "node": "calling_agent", "text": reply, "timestamp": now_iso})
        repo.record_call_response(
            visit_id=visit_id,
            customer_id=customer_id,
            call_status=CallStatus.CANCELLED.value,
            dtmf_key="2",
            summary="Pressed 2 to cancel tomorrow's visit.",
        )
        return {
            "calling_prompt": calling_prompt,
            "calling_reply": reply,
            "call_status": CallStatus.CANCELLED.value,
            "next_route": "decision",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    if dtmf == "3":
        reply = (
            "You pressed 3 to reschedule. Please tell us your appliance problem, address landmark, "
            "and preferred slot tomorrow (09:00-11:00, 11:00-13:00, 14:00-16:00, or 16:00-18:00) in Hindi or English."
        )
        turns.append({"speaker": "agent", "node": "calling_agent", "text": reply, "timestamp": now_iso})
        repo.record_call_response(
            visit_id=visit_id,
            customer_id=customer_id,
            call_status=CallStatus.RESCHEDULE_REQUESTED.value,
            dtmf_key="3",
            summary="Pressed 3 to reschedule; proceeding to Detail Agent.",
        )
        return {
            "calling_prompt": calling_prompt,
            "calling_reply": reply,
            "call_status": CallStatus.RESCHEDULE_REQUESTED.value,
            "next_route": "detail",
            "transcript_turns": turns,
            "agent_sequence": seq,
        }

    # Case 1: Invalid / wrong DTMF key (e.g., 7)
    reply = (
        f"Invalid key '{dtmf or 'empty'}'. Please press 1 to confirm tomorrow's visit, "
        "2 to cancel, or 3 to reschedule. Routing to a human agent to assist you."
    )
    turns.append({"speaker": "agent", "node": "calling_agent", "text": reply, "timestamp": now_iso})
    repo.record_call_response(
        visit_id=visit_id,
        customer_id=customer_id,
        call_status=CallStatus.WRONG_KEY.value,
        dtmf_key=dtmf or None,
        summary=f"Customer pressed invalid key '{dtmf}'. Saved wrong_key and escalated.",
    )
    return {
        "calling_prompt": calling_prompt,
        "calling_reply": reply,
        "call_status": CallStatus.WRONG_KEY.value,
        "next_route": "decision",
        "transcript_turns": turns,
        "agent_sequence": seq,
    }
