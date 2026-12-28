# One-Page Integration Design: Plugging Voice AI into an Existing Booking Platform

```mermaid
flowchart LR
    BP["Existing Booking Platform<br/>(CRM / Dispatch / Orders)"]
    TELE["Telephony Gateway<br/>(Twilio / Exotel PSTN + ASR/TTS)"]
    GW["Integration API & Webhook Layer<br/>(FastAPI · HMAC Auth · Idempotency)"]
    ORCH["LangGraph Voice AI Engine<br/>(Calling -> Detail -> RAG -> Decision)"]
    PG[("PostgreSQL<br/>customers, visits, technicians,<br/>waiting_list, call_responses,<br/>final_schedule [UNIQUE slot]")]
    MG[("MongoDB<br/>call_transcripts,<br/>extracted_details,<br/>agent_decision_logs")]
    HUMAN["Human Dispatcher /<br/>Escalation Desk"]
    LS["LangSmith Observability<br/>(Traces, Latency, Errors)"]

    BP -->|"1. Daily 6 PM Batch / Event<br/>POST /v1/campaigns/confirmations"| GW
    GW -->|"2. Trigger Outbound Call"| TELE
    TELE -->|"3. Webhooks: call.status, dtmf,<br/>asr.transcript (signed + idempotent)"| GW
    GW --> ORCH
    ORCH -->|"4. ACID Slot Lock &<br/>Waitlist Backfill"| PG
    ORCH -->|"5. Transcripts, JSON,<br/>Decision Logs"| MG
    ORCH -->|"6. Traces"| LS
    GW -->|"7. Webhook: schedule.updated /<br/>handoff.created"| BP
    ORCH -->|"8. Escalation Queue"| HUMAN
```

## 1. APIs (REST / OpenAPI Contract)
| Direction | Endpoint | Purpose |
|---|---|---|
| Platform -> Voice AI | `POST /v1/campaigns/confirmations` | Submits tomorrow's 10 booked visits, 3 active technicians, and 4 waiting-list entries for confirmation calls. |
| Platform -> Voice AI | `POST /v1/customers/{id}/dnd` | Syncs global Do-Not-Call opt-outs before outbound dialing starts. |
| Voice AI -> Platform | `GET /v1/schedule/{visit_date}` | Returns finalized conflict-free schedule grouped by technician plus one-line reasons. |
| Human Desk <-> Voice AI | `GET /v1/handoffs` & `POST /v1/handoffs/{visit_id}/resolve` | Lists escalated cases (`urgent_safety`, `quote_needed`, `slot_full`, `no_answer`) and records human resolution. |

## 2. Webhooks (Event-Driven, Signed, Idempotent)
- **Inbound Telephony Webhooks** (from Twilio / Exotel):
  - `POST /webhooks/telephony/voice-answer` -> returns TwiML/ExoML playing `"Press 1 to confirm, 2 to cancel, 3 to reschedule"`.
  - `POST /webhooks/telephony/dtmf` -> delivers `CallSid`, `Digits` (`1/2/3/7`), or `no-answer`/`busy` status; triggers Calling Agent.
  - `POST /webhooks/telephony/asr-turn` -> delivers Hindi/English speech transcript; triggers Detail + RAG + Decision Agents.
- **Outbound Platform Webhooks** (to Existing Booking Platform):
  - `schedule.confirmed`, `schedule.cancelled_and_backfilled`, `handoff.urgent_safety`, `customer.dnd_opted_out`.
- **Security & Idempotency**: Every webhook validates `X-Signature` (HMAC-SHA256) and deduplicates via `Idempotency-Key` (`CallSid + TurnIndex`) stored in Redis/PostgreSQL so retried webhooks never create duplicate call responses or double-booked slots.

## 3. Database Tables & Data Ownership
- **PostgreSQL (Transactional State & Slot Integrity)**: `customers` (incl. `do_not_call`), `technicians`, `visits`, `waiting_list`, `call_responses`, `final_schedule` with `UNIQUE (technician_id, visit_date, slot_code)`.
- **MongoDB (Conversational & AI Telemetry)**: `call_transcripts` (multi-turn Hindi/English logs), `extracted_details` (raw + Pydantic JSON), `agent_decision_logs` (RAG hits, trace ID, escalation flags, one-line reasons).

## 4. Failure Handling & Resilience
| Failure Mode | Mitigation Strategy |
|---|---|
| **No Answer / Busy / Carrier Drop** | Save `no_answer` in `call_responses`; schedule up to 2 spaced retries (e.g., +45 min); if still unanswered, hold slot & route to `human_handoff`. |
| **LLM / Gemini API Timeout or Rate Limit** | Exponential backoff (2 retries, 1s/3s) -> circuit breaker trips -> deterministic safety/DND fallback parser or immediate `human_handoff` (never leave customer hanging). |
| **Double-Booking Race Condition** | Waitlist/reschedule writes wrap `SELECT ... FOR UPDATE` + `INSERT INTO final_schedule` guarded by `UNIQUE (technician_id, visit_date, slot_code)`; conflict triggers automatic retry on next open technician. |
| **Webhook Delivery Failure (Platform Down)** | Outbound webhooks write to a PostgreSQL transactional outbox -> background worker retries with exponential backoff -> Dead-Letter Queue (DLQ) alerts ops after 5 failures. |
| **RAG Knowledge Gap / Low Confidence** | Strictly refuses to invent repair prices; sets `escalate_to_human=true` and attaches partial context for human coordinator. |
