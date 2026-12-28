# 3-Minute Demo Video Script & 20-Minute Review Guide

## 3-Minute Video Plan

### 0:00 – 0:30 | Problem, Architecture & LangGraph Flow
- Explain the scenario: **10 booked appliance repair visits for tomorrow, 3 technicians, 4 waiting-list customers** across 4 two-hour slots (`09:00-11:00`, `11:00-13:00`, `14:00-16:00`, `16:00-18:00`).
- Show `docs/flow_diagram.md`: explain the LangGraph `StateGraph` (`calling_agent -> detail_agent -> rag_faq_agent -> decision_agent -> human_handoff`) with conditional routing and LangSmith tracing.

### 0:30 – 1:30 | Live Workbench Demo (10-Customer Batch + Hindi/English)
- Open the SevaFix Operations Workbench (`uvicorn app.api:app --reload` -> `http://localhost:8000`).
- Run a single Hindi call interactively (`V02`: *"मेरी वाशिंग मशीन स्पिन नहीं कर रही है, शिव मंदिर के पास घर है, सुबह 9 से 11 बजे आ जाइए"*), showing the extracted JSON (`language_detected: "hi"`, `preferred_time_slot: "09:00-11:00"`).
- Click **Run 10-Customer Campaign**: show freed slots (`V04`, `V07`, `V10`) automatically backfilled by the 4 waiting-list customers (`W01..W04`) in the 3x4 Technician Schedule Grid.

### 1:30 – 2:20 | All 8 Test Cases, PostgreSQL Constraint & MongoDB Human Queue
- Click **Run All 8 Test Cases** and highlight:
  - Case 1 (`7` wrong key) & Case 2 (`no_answer`) saved in `call_responses`.
  - Case 3 (`Press 1 -> Actually, I will not be home`) freeing a slot for waitlist backfill.
  - Case 5 (`09:00-11:00` full -> refuses double-booking) + click **Verify No Double-Booking** (`UNIQUE (technician_id, visit_date, slot_code)`).
  - Case 6 (`burning smell` -> emergency safety warning + `urgent_safety` handoff).
  - Case 7 (`How much will the repair cost?` -> RAG cites ₹299 inspection fee only, admits gap, routes to human).
  - Case 8 (`Do not call me again` -> DND flag + immediate termination).
- Open **Human Queue (MongoDB)** tab showing `db.agent_decision_logs.find({"escalate_to_human": true})`.

### 2:20 – 3:00 | LangSmith Traces & 1-Page Integration Design
- Show one successful LangSmith trace (`V02`) and one failed trace (`V99` error handling) from `scripts/capture_langsmith_traces.py`.
- Open `docs/integration_design.html` and summarize APIs, signed idempotent webhooks, DB split, and DLQ/circuit-breaker failure handling.

---

## 20-Minute Review Q&A Prep
1. **Why split PostgreSQL and MongoDB?**
   PostgreSQL enforces relational integrity (`FOREIGN KEY`, `do_not_call` consistency) and prevents double-booking via `UNIQUE (technician_id, visit_date, slot_code)` + row-level locks. MongoDB stores variable-length multi-turn Hindi/English transcripts and evolving JSON agent logs/RAG metadata without schema migrations.
2. **How do you guarantee no technician is double-booked under concurrency?**
   Two layers: (a) transactional row locking (`SELECT ... FOR UPDATE`) when selecting open slots in `assign_waitlist_to_freed_slots`, and (b) database-level `CONSTRAINT uq_final_schedule_tech_slot UNIQUE (technician_id, visit_date, slot_code)` on `final_schedule`.
3. **Why deterministic fallback alongside LangChain `with_structured_output`?**
   Safety-critical rules (DND opt-out, burning smell emergency, strict slot enum) must never fail silently if an LLM API experiences rate limits or timeouts; having a circuit breaker + deterministic multilingual parser ensures graceful degradation and deterministic offline testing.
4. **How does RAG avoid hallucinating repair prices?**
   The retriever fetches top-k chunks from `data/faq_and_pricing.md`. Both the prompt and grounded post-check enforce that unless a flat fee is explicitly listed (e.g., ₹299 inspection, ₹599 AC cleaning), broad repair cost queries return `answered=False` and route to a human coordinator.
