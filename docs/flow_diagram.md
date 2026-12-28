# LangGraph Agent Flow Diagram

```mermaid
flowchart TD
    START(["START (Booked Visit V01-V10)"]) --> CALL["calling_agent<br/>IVR: Press 1 confirm, 2 cancel, 3 reschedule<br/>Saves EVERY outcome to PostgreSQL call_responses"]

    CALL -->|"no_answer OR wrong_key (e.g. 7)"| DEC
    CALL -->|"Press 2 (cancel) OR early DND"| DEC
    CALL -->|"Press 1 (confirm) or 3 (reschedule)"| DET["detail_agent<br/>LangChain Structured Output (HI / Hinglish / EN)<br/>Extracts problem, landmark, slot, urgency, DND"]

    DET -->|"DND requested ('Do not call me again')"| DEC
    DET -->|"Urgency = emergency ('burning smell')"| DEC
    DET -->|"Intent reversal ('not home') OR vague time"| DEC
    DET -->|"FAQ or price question detected"| RAG["rag_faq_agent<br/>Hybrid BM25 Retriever over faq_and_pricing.md<br/>Strictly grounded: never guesses prices"]

    RAG -->|"Answered OR Unknown -> escalate_to_human=true"| DEC["decision_agent<br/>Checks PostgreSQL slot availability (3 techs x 4 slots)<br/>Frees cancelled/DND slots for 4 waitlist customers<br/>Logs transcript + decision JSON to MongoDB"]

    DEC -->|"escalate_to_human = false"| END_OK(["END (Confirmed / Rescheduled / Freed & Waitlisted)"])
    DEC -->|"escalate_to_human = true"| HANDOFF["human_handoff<br/>Queues priority ticket (Urgent Safety / Quote /<br/>Slot Full / Clarification / Callback)"]
    HANDOFF --> END_HUM(["END (Human Queue)"])
```

## Key State Transitions
1. **DND Guardrail**: Triggered at either `calling_agent` or `detail_agent`; immediately sets `customers.do_not_call = TRUE`, cancels the unconfirmed visit, frees the slot for the waiting list, and terminates without scheduling a human callback.
2. **Urgent Safety Hazard**: Any mention of burning smell, smoke, sparks, or electric shock sets `urgency = "emergency"`, injects immediate shutoff instructions, and escalates to `human_handoff` with `human_priority = "urgent_safety"`.
3. **Grounded RAG Refusal**: Questions like *"How much will the repair cost?"* hit `rag_faq_agent`, retrieve only the ₹299 inspection fee rule, explicitly state exact repair cost is unknown without inspection, and route to `human_handoff`.
4. **Conflict-Free Scheduling**: `decision_agent` verifies slot capacity before assigning reschedules or waitlist entries, backed by `UNIQUE (technician_id, visit_date, slot_code)` in PostgreSQL `final_schedule`.
