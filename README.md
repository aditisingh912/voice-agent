# SevaFix Voice AI Repair Confirmation Agent

An end-to-end **LangGraph + LangChain + RAG + LangSmith + PostgreSQL + MongoDB** multi-agent system that calls home appliance repair customers for tomorrow's visits, confirms or reschedules bookings in **Hindi, Hinglish, or English**, answers grounded FAQ questions, prevents technician double-booking, backfills freed slots from a waiting list, and routes urgent or ambiguous cases to a human coordinator.

---

## Architecture & Agent Flow

See [docs/flow_diagram.md](docs/flow_diagram.md) for the complete LangGraph `StateGraph` diagram and [docs/integration_design.md](docs/integration_design.md) (or printable 1-page [docs/integration_design.html](docs/integration_design.html)) for the booking platform integration architecture.

1. **Calling Agent** (`app/agents/calling_agent.py`)
   - Greets customer and asks: *"Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."*
   - Records **every** call outcome (`confirmed`, `cancelled`, `reschedule_requested`, `wrong_key`, `no_answer`, `dnd_opt_out`) into PostgreSQL `call_responses`.
   - Enforces immediate Do-Not-Call opt-out if requested before or after DTMF.
2. **Detail Agent** (`app/agents/detail_agent.py` + `app/llm/extractor.py`)
   - Follows up with customers who press `1` or `3`.
   - Uses LangChain (`ChatPromptTemplate | ChatGoogleGenerativeAI.with_structured_output(ExtractedVisitDetails)`) — plus a deterministic multilingual fallback parser for offline/CI runs — to convert **Hindi (Devanagari), Hinglish, or English** replies into structured JSON (`appliance_problem`, `address_landmark`, `preferred_time_slot`, `urgency`, `needs_clarification`, `dnd_requested`).
3. **RAG FAQ Agent** (`app/agents/rag_agent.py` + `app/rag/knowledge_base.py`)
   - Retrieves grounded answers from `data/faq_and_pricing.md` using a hybrid BM25 retriever wrapped in LangChain `BaseRetriever`.
   - Answers known flat charges (e.g., ₹299 inspection fee, ₹599 AC foam-jet cleaning, 90-day warranty) and **strictly refuses to guess** unknown repair costs (e.g., *"How much will the repair cost?"*), routing those cases to a human.
4. **Decision Agent & Human Handoff** (`app/agents/decision_agent.py`, `app/agents/human_handoff_agent.py`)
   - Validates slot availability across **3 technicians × 4 slots** (`09:00-11:00`, `11:00-13:00`, `14:00-16:00`, `16:00-18:00`).
   - Frees cancelled/DND slots and assigns them to the **4 waiting-list customers** by priority, preferred slot, and technician specialty.
   - Emits a concise **one-line reason** for every decision and routes unclear, full-slot, unknown-price, or burning-smell emergency cases to `human_handoff`.

---

## Why PostgreSQL vs MongoDB?

| Database | Stored Entities | Engineering Rationale |
|---|---|---|
| **PostgreSQL** (`db/postgres_schema.sql`) | `customers`, `technicians`, `visits`, `waiting_list`, `call_responses`, `final_schedule` | Scheduling requires **ACID transactions, strict foreign keys, row-level locking (`FOR UPDATE`), and uniqueness guarantees**. `CONSTRAINT uq_final_schedule_tech_slot UNIQUE (technician_id, visit_date, slot_code)` makes double-booking a technician mathematically impossible even under concurrent waitlist fills or webhook retries. Global `do_not_call` state also belongs in transactional storage so all dialers check it atomically. |
| **MongoDB** (`app/db/mongo_repo.py`) | `call_transcripts`, `extracted_details`, `agent_decision_logs` | Multi-turn voice transcripts (mixed Hindi/English/DTMF turns), variable nested Pydantic extractions, RAG citation scores, and LangSmith trace metadata evolve rapidly as prompts change. Storing them as **schema-flexible JSON documents** avoids brittle migrations and keeps high-volume conversational logs decoupled from hot relational scheduling tables. |

### PostgreSQL Schema & Demo Query (`db/queries.sql`)
Tomorrow's schedule ordered by technician:
```sql
SELECT
    t.technician_id,
    t.name AS technician_name,
    fs.slot_code,
    fs.visit_id,
    c.name AS customer_name,
    c.phone,
    v.appliance_type,
    v.reported_issue,
    COALESCE(v.landmark, c.landmark) AS landmark,
    fs.source_type,
    fs.status,
    fs.decision_reason
FROM final_schedule fs
JOIN technicians t ON t.technician_id = fs.technician_id
JOIN customers c ON c.customer_id = fs.customer_id
JOIN visits v ON v.visit_id = fs.visit_id
WHERE fs.visit_date = CURRENT_DATE + INTERVAL '1 day'
ORDER BY t.technician_id ASC, fs.slot_code ASC;
```

### MongoDB Sample Document & Human-Escalation Query
Find all cases routed to a human coordinator:
```javascript
db.agent_decision_logs.find({ "escalate_to_human": true }).sort({ "created_at": -1 })
```
A full saved sample document is exported at `results/sample_mongo_document.json`.

---

## Setup & Execution

### Option A: Full Live Stack (PostgreSQL + MongoDB + LangGraph + Gemini + LangSmith)
```bash
# 1. Start PostgreSQL 16 and MongoDB 7
docker compose up -d

# 2. Create virtual environment and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure environment variables
cp .env.example .env
# Edit .env with your GOOGLE_API_KEY and LANGSMITH_API_KEY, and set AGENT_MODE=live

# 4. Run 10-customer campaign + 4 waitlist backfill
python -m app.cli batch --mode live

# 5. Run all 8 required test cases
python -m app.cli test-cases --mode live

# 6. Capture one successful and one failed LangSmith trace
python scripts/capture_langsmith_traces.py

# 7. Launch interactive Web Workbench (with Hindi/English mic & TTS)
uvicorn app.api:app --reload --port 8000
```

### Option B: Zero-Dependency Local Mode (SQLite Mirror + Local JSON Doc Store)
Useful for instant offline verification without Docker or external API keys:
```bash
python3 -m app.cli batch --mode local
python3 -m app.cli test-cases --mode local
python3 -m scripts.run_test_cases
python3 -m scripts.capture_langsmith_traces
uvicorn app.api:app --port 8000
```

### Option C: Real Phone Calls via Twilio (Own / Consented Numbers Only)
The system includes full Twilio TwiML webhooks (`/webhooks/twilio/voice`, `/webhooks/twilio/dtmf`, `/webhooks/twilio/details`, `/webhooks/twilio/no-answer`, `/webhooks/twilio/status`) and outbound dialing (`POST /api/twilio/call-visit` or CLI `twilio-call`):
1. Start the FastAPI server and expose port `8000` with HTTPS (`ngrok http 8000`).
2. Add your Twilio credentials and safety allowlist to `.env`:
   ```env
   TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxx
   TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxxxxxxx
   TWILIO_FROM_NUMBER=+1XXXXXXXXXX
   TWILIO_ALLOWED_NUMBERS=+91YOUR_VERIFIED_NUMBER
   TWILIO_VALIDATE_SIGNATURE=true
   PUBLIC_WEBHOOK_BASE_URL=https://your-ngrok-url.ngrok-free.app
   ```
   *(Only numbers explicitly listed in `TWILIO_ALLOWED_NUMBERS` can be dialed—preventing calls to unconsented mock numbers.)*
3. Trigger a live confirmation call via CLI or the Web Workbench **Call via Twilio** button:
   ```bash
   python -m app.cli twilio-call --visit-id V02 --to-phone +91YOUR_VERIFIED_NUMBER
   ```

---

## Repository Deliverables Checklist
- **LangGraph + LangChain + RAG + LangSmith code**: `app/graph.py`, `app/agents/*.py`, `app/llm/extractor.py`, `app/rag/knowledge_base.py`, `app/tracing/langsmith_tracer.py`
- **Real Twilio Voice Calling & TwiML Webhooks**: `app/telephony/twilio_client.py`, `app/api.py`, `tests/test_twilio.py`
- **Database schemas & queries**: `db/postgres_schema.sql`, `db/queries.sql`, `app/db/postgres_repo.py`, `app/db/mongo_repo.py`
- **8 Test Case Results**: `scripts/run_test_cases.py`, `results/test_case_results.md`, `results/test_case_results.json`
- **10 Fine-Tuning JSONL Samples (Hindi / Hinglish / English)**: `training_data/hindi_english_extraction.jsonl`
- **Flow Diagram & 1-Page Integration Design**: `docs/flow_diagram.md`, `docs/integration_design.md`, `docs/integration_design.html`
- **3-Min Demo Script & 20-Min Review Q&A**: `docs/demo_script.md`
- **LangSmith Trace Snapshots**: `results/traces/successful_trace.json`, `results/traces/failed_trace.json`
