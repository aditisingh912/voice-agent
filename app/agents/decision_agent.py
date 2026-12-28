"""Decision Agent: Builds conflict-free technician schedule, handles escalations, and logs one-line reasons."""

from __future__ import annotations

from typing import Any

from app.db.base import DocumentRepository, RelationalRepository
from app.models.schemas import AgentState, ScheduleDecision
from app.tracing.langsmith_tracer import traceable


@traceable(name="decision_agent", run_type="chain")
def decision_agent_node(
    state: AgentState,
    rel_repo: RelationalRepository,
    doc_repo: DocumentRepository,
) -> dict[str, Any]:
    """Decide slot assignment, release freed slots, flag human handoffs, and log MongoDB decision audit."""
    visit_id = state["visit_id"]
    customer_id = state["customer_id"]
    visit_date = state["visit_date"]
    current_slot = state["current_slot"]
    current_tech_id = state["current_technician_id"]
    appliance_type = state.get("appliance_type", "")
    call_status = state.get("call_status", "")
    details = state.get("extracted_details") or {}
    rag_result = state.get("rag_result") or {}
    seq = list(state.get("agent_sequence", []))
    seq.append("decision_agent")

    tech_map = {t["technician_id"]: t["name"] for t in rel_repo.list_technicians()}
    current_tech_name = tech_map.get(current_tech_id, current_tech_id)

    decision: ScheduleDecision
    escalate = False
    handoff_reason: str | None = None

    # 1. DND Opt-Out (Case 8)
    if call_status == "dnd_opt_out" or details.get("dnd_requested"):
        rel_repo.mark_customer_dnd(customer_id)
        rel_repo.record_call_response(
            visit_id=visit_id,
            customer_id=customer_id,
            call_status="dnd_opt_out",
            dtmf_key=state.get("dtmf_input"),
            summary="DND opt-out honored; customer marked do_not_call=true and visit cancelled.",
        )
        freed_tech, freed_slot = rel_repo.release_schedule_slot(visit_id)
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="cancelled_dnd",
            notes="Cancelled immediately on Do-Not-Call request.",
        )
        reason = (
            f"Customer opted out (Do Not Call); flagged do_not_call=TRUE, ended contact immediately, "
            f"and freed slot {freed_slot or current_slot} ({freed_tech or current_tech_id}) for waitlist."
        )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="freed_slot_dnd",
            slot_freed=True,
            freed_technician_id=freed_tech or current_tech_id,
            freed_slot=freed_slot or current_slot,
            escalate_to_human=False,
            one_line_reason=reason,
        )

    # 2. Direct cancellation (Press 2) or Intent reversal (Case 3: "Actually, I will not be home")
    elif call_status == "cancelled" or details.get("intent") == "cancel" or details.get("customer_available") is False:
        freed_tech, freed_slot = rel_repo.release_schedule_slot(visit_id)
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="cancelled",
            notes="Cancelled during confirmation workflow; slot released to waiting list.",
        )
        if call_status == "confirmed":
            reason = (
                f"Customer pressed 1 but stated they will not be home; cancelled visit and freed "
                f"{freed_slot or current_slot} ({freed_tech or current_tech_id}) for waiting list."
            )
        else:
            reason = (
                f"Customer pressed 2 to cancel; freed {freed_slot or current_slot} "
                f"({freed_tech or current_tech_id}) for waiting list."
            )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="freed_slot_cancelled",
            slot_freed=True,
            freed_technician_id=freed_tech or current_tech_id,
            freed_slot=freed_slot or current_slot,
            escalate_to_human=False,
            one_line_reason=reason,
        )

    # 3. Emergency burning smell / electrical hazard (Case 6)
    elif details.get("urgency") == "emergency" or details.get("intent") == "emergency":
        escalate = True
        handoff_reason = "URGENT SAFETY HAZARD: Customer reported burning smell / possible electrical fault."
        reason = (
            f"Customer reported burning smell from {appliance_type}; gave shutoff safety warning "
            f"and escalated to human/senior dispatch (holding {current_slot} with {current_tech_name})."
        )
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="urgent_safety",
            reported_issue=details.get("appliance_problem"),
            landmark=details.get("address_landmark"),
            is_urgent=True,
            notes=reason,
        )
        rel_repo.confirm_or_hold_schedule(
            visit_id=visit_id,
            technician_id=current_tech_id,
            customer_id=customer_id,
            visit_date=visit_date,
            slot_code=current_slot,
            source_type="confirmed",
            status="urgent_safety_dispatch",
            decision_reason=reason,
        )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="human_handoff",
            assigned_technician_id=current_tech_id,
            assigned_technician_name=current_tech_name,
            assigned_slot=current_slot,
            escalate_to_human=True,
            human_priority="urgent_safety",
            one_line_reason=reason,
        )

    # 4. RAG could not answer (Case 7: "How much will the repair cost?")
    elif rag_result and rag_result.get("requires_human_handoff"):
        escalate = True
        handoff_reason = rag_result.get("handoff_reason") or "Question not covered in FAQ/price list."
        reason = (
            f"Agent does not know exact repair cost from FAQ/price list; holding {current_slot} "
            f"({current_tech_name}) and routing to human specialist."
        )
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="pending_human_quote",
            landmark=details.get("address_landmark"),
            notes=reason,
        )
        rel_repo.confirm_or_hold_schedule(
            visit_id=visit_id,
            technician_id=current_tech_id,
            customer_id=customer_id,
            visit_date=visit_date,
            slot_code=current_slot,
            source_type="confirmed",
            status="held_pending_human",
            decision_reason=reason,
        )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="human_handoff",
            assigned_technician_id=current_tech_id,
            assigned_technician_name=current_tech_name,
            assigned_slot=current_slot,
            escalate_to_human=True,
            human_priority="high",
            one_line_reason=reason,
        )

    # 5. Wrong DTMF key (Case 1) or No Answer (Case 2)
    elif call_status in ("wrong_key", "no_answer"):
        escalate = True
        if call_status == "wrong_key":
            handoff_reason = f"Invalid DTMF key '{state.get('dtmf_input')}' pressed during confirmation prompt."
            reason = (
                f"Customer pressed invalid key '{state.get('dtmf_input')}'; holding {current_slot} "
                f"({current_tech_name}) pending human confirmation call."
            )
        else:
            handoff_reason = "Customer did not answer confirmation call (no_answer)."
            reason = (
                f"Customer did not answer confirmation call; holding {current_slot} "
                f"({current_tech_name}) for human callback to avoid wasted technician visit."
            )
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="pending_human_callback",
            notes=reason,
        )
        rel_repo.confirm_or_hold_schedule(
            visit_id=visit_id,
            technician_id=current_tech_id,
            customer_id=customer_id,
            visit_date=visit_date,
            slot_code=current_slot,
            source_type="tentative_booked",
            status="held_pending_human",
            decision_reason=reason,
        )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="human_handoff",
            assigned_technician_id=current_tech_id,
            assigned_technician_name=current_tech_name,
            assigned_slot=current_slot,
            escalate_to_human=True,
            human_priority="normal",
            one_line_reason=reason,
        )

    # 6. Ambiguous / unclear timing (Case 4: "Come sometime after lunch, maybe")
    elif details.get("needs_clarification"):
        escalate = True
        handoff_reason = details.get("clarification_reason") or "Ambiguous customer response requires human confirmation."
        open_slots = rel_repo.list_open_slots(visit_date, appliance_type)
        open_summary = ", ".join(sorted({s["slot_code"] for s in open_slots})) or "none"
        reason = (
            f"Vague timing ('{details.get('raw_time_expression') or 'unclear'}'); routed to human "
            f"to confirm an exact slot (open windows: {open_summary})."
        )
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="pending_human_clarification",
            reported_issue=details.get("appliance_problem"),
            landmark=details.get("address_landmark"),
            notes=reason,
        )
        rel_repo.confirm_or_hold_schedule(
            visit_id=visit_id,
            technician_id=current_tech_id,
            customer_id=customer_id,
            visit_date=visit_date,
            slot_code=current_slot,
            source_type="tentative_booked",
            status="held_pending_human",
            decision_reason=reason,
        )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="human_handoff",
            assigned_technician_id=current_tech_id,
            assigned_technician_name=current_tech_name,
            assigned_slot=current_slot,
            escalate_to_human=True,
            human_priority="normal",
            one_line_reason=reason,
        )

    # 7. Reschedule to a specific slot (includes Case 5: requested slot already full)
    elif call_status == "reschedule_requested" or (
        details.get("preferred_time_slot") and details.get("preferred_time_slot") != current_slot
    ):
        requested_slot = details.get("preferred_time_slot") or current_slot
        if requested_slot == current_slot:
            reason = (
                f"Customer rescheduled within existing slot {current_slot} with {current_tech_name}; "
                "details updated and confirmed."
            )
            rel_repo.update_visit_details(
                visit_id=visit_id,
                status="confirmed",
                reported_issue=details.get("appliance_problem"),
                landmark=details.get("address_landmark"),
                notes=reason,
            )
            rel_repo.confirm_or_hold_schedule(
                visit_id=visit_id,
                technician_id=current_tech_id,
                customer_id=customer_id,
                visit_date=visit_date,
                slot_code=current_slot,
                source_type="rescheduled",
                status="rescheduled",
                decision_reason=reason,
            )
            decision = ScheduleDecision(
                visit_id=visit_id,
                customer_id=customer_id,
                decision_action="rescheduled_slot",
                assigned_technician_id=current_tech_id,
                assigned_technician_name=current_tech_name,
                assigned_slot=current_slot,
                escalate_to_human=False,
                one_line_reason=reason,
            )
        else:
            candidates = rel_repo.get_available_technicians_for_slot(visit_date, requested_slot, appliance_type)
            if not candidates:
                # Case 5: Requested slot is already 3/3 FULL -> forbid double-booking, propose alternatives, escalate
                escalate = True
                open_slots = rel_repo.list_open_slots(visit_date, appliance_type)
                alt_windows = ", ".join(sorted({s["slot_code"] for s in open_slots if s["slot_code"] != requested_slot})) or "none"
                handoff_reason = (
                    f"Requested slot {requested_slot} is already full (all 3 technicians booked); "
                    f"open alternatives: {alt_windows}."
                )
                reason = (
                    f"Requested slot {requested_slot} is full (3/3 booked); blocked double-booking, "
                    f"offered open alternatives ({alt_windows}), and sent to human."
                )
                rel_repo.update_visit_details(
                    visit_id=visit_id,
                    status="pending_reschedule_slot_full",
                    reported_issue=details.get("appliance_problem"),
                    landmark=details.get("address_landmark"),
                    notes=reason,
                )
                rel_repo.confirm_or_hold_schedule(
                    visit_id=visit_id,
                    technician_id=current_tech_id,
                    customer_id=customer_id,
                    visit_date=visit_date,
                    slot_code=current_slot,
                    source_type="tentative_booked",
                    status="held_pending_human",
                    decision_reason=reason,
                )
                decision = ScheduleDecision(
                    visit_id=visit_id,
                    customer_id=customer_id,
                    decision_action="human_handoff",
                    assigned_technician_id=current_tech_id,
                    assigned_technician_name=current_tech_name,
                    assigned_slot=current_slot,
                    escalate_to_human=True,
                    human_priority="normal",
                    one_line_reason=reason,
                )
            else:
                chosen = candidates[0]
                reason = (
                    f"Rescheduled from {current_slot} ({current_tech_name}) to {requested_slot} "
                    f"with {chosen['name']}; old slot freed for waiting list."
                )
                rel_repo.release_schedule_slot(visit_id)
                rel_repo.update_visit_details(
                    visit_id=visit_id,
                    status="rescheduled",
                    reported_issue=details.get("appliance_problem"),
                    landmark=details.get("address_landmark"),
                    notes=reason,
                )
                rel_repo.confirm_or_hold_schedule(
                    visit_id=visit_id,
                    technician_id=chosen["technician_id"],
                    customer_id=customer_id,
                    visit_date=visit_date,
                    slot_code=requested_slot,
                    source_type="rescheduled",
                    status="rescheduled",
                    decision_reason=reason,
                )
                decision = ScheduleDecision(
                    visit_id=visit_id,
                    customer_id=customer_id,
                    decision_action="rescheduled_slot",
                    assigned_technician_id=chosen["technician_id"],
                    assigned_technician_name=chosen["name"],
                    assigned_slot=requested_slot,
                    slot_freed=True,
                    freed_technician_id=current_tech_id,
                    freed_slot=current_slot,
                    escalate_to_human=False,
                    one_line_reason=reason,
                )

    # 8. Standard Confirmed Visit (English / Hindi / Hinglish, incl. answered FAQ like V03)
    else:
        confirmed_slot = details.get("preferred_time_slot") or current_slot
        reason = (
            f"Customer confirmed {confirmed_slot} with {current_tech_name} "
            f"(landmark: {details.get('address_landmark') or state.get('existing_landmark')})."
        )
        rel_repo.update_visit_details(
            visit_id=visit_id,
            status="confirmed",
            reported_issue=details.get("appliance_problem"),
            landmark=details.get("address_landmark"),
            notes=reason,
        )
        rel_repo.confirm_or_hold_schedule(
            visit_id=visit_id,
            technician_id=current_tech_id,
            customer_id=customer_id,
            visit_date=visit_date,
            slot_code=confirmed_slot,
            source_type="confirmed",
            status="confirmed",
            decision_reason=reason,
        )
        decision = ScheduleDecision(
            visit_id=visit_id,
            customer_id=customer_id,
            decision_action="confirmed_slot",
            assigned_technician_id=current_tech_id,
            assigned_technician_name=current_tech_name,
            assigned_slot=confirmed_slot,
            escalate_to_human=False,
            one_line_reason=reason,
        )

    # Persist transcript and agent decision log into MongoDB / LocalDocRepo
    doc_repo.save_call_transcript(
        {
            "visit_id": visit_id,
            "customer_id": customer_id,
            "customer_name": state.get("customer_name"),
            "language": details.get("language_detected", state.get("preferred_language", "en")),
            "turns": state.get("transcript_turns", []),
            "outcome": decision.decision_action,
        }
    )
    doc_repo.save_decision_log(
        {
            "visit_id": visit_id,
            "customer_id": customer_id,
            "customer_name": state.get("customer_name"),
            "trace_id": state.get("trace_id"),
            "agent_sequence": seq,
            "call_status": call_status,
            "rag_used": bool(rag_result),
            "rag_hit": bool(rag_result.get("answered")) if rag_result else None,
            "escalate_to_human": escalate,
            "human_priority": decision.human_priority,
            "human_handoff_reason": handoff_reason,
            "decision_action": decision.decision_action,
            "one_line_reason": decision.one_line_reason,
            "slot_assigned": decision.assigned_slot,
            "technician_id": decision.assigned_technician_id,
            "slot_freed": decision.slot_freed,
            "freed_slot": decision.freed_slot,
            "error": state.get("error"),
        }
    )

    final_msg = state.get("detail_reply") or state.get("calling_reply") or decision.one_line_reason
    if rag_result and rag_result.get("answer_text"):
        final_msg = f"{rag_result['answer_text']} | {decision.one_line_reason}"

    return {
        "decision": decision.model_dump(),
        "escalate_to_human": escalate,
        "human_handoff_reason": handoff_reason,
        "final_customer_message": final_msg,
        "next_route": "human_handoff" if escalate else "end",
        "agent_sequence": seq,
    }
