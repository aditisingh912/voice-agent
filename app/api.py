"""FastAPI web server and interactive Voice AI Agent simulator API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import PROJECT_ROOT, Settings
from app.graph import execute_visit_workflow
from app.llm.extractor import extract_details_deterministic
from app.runtime import create_repositories, run_10_customer_campaign, run_all_8_test_cases
from app.telephony.twilio_client import (
    TwilioConfig,
    build_detail_gather_twiml,
    build_final_say_twiml,
    build_ivr_twiml,
    place_outbound_twilio_call,
    verify_twilio_signature,
)
from data.mock_seed import BOOKED_CUSTOMERS_AND_VISITS, REQUIRED_TEST_CASES

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="SevaFix Voice AI Repair Agent", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# In-memory call session tracker (CallSid -> active visit state / idempotency cache)
_TWILIO_CALL_SESSIONS: dict[str, dict[str, Any]] = {}


def _get_repos(force_local: bool = True) -> tuple[Settings, Any, Any]:
    settings = Settings.from_env()
    use_local = force_local or (settings.agent_mode != "live")
    rel_repo, doc_repo = create_repositories(settings, force_local=use_local)
    return settings, rel_repo, doc_repo


class SimulateCallRequest(BaseModel):
    visit_id: str
    dtmf_input: str | None = None
    customer_utterance: str = ""
    simulated_no_answer: bool = False
    reset_before_call: bool = False
    assign_waitlist_if_freed: bool = True


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/bootstrap")
def bootstrap() -> dict[str, Any]:
    settings, rel_repo, doc_repo = _get_repos(force_local=True)
    if not settings.sqlite_path.exists():
        rel_repo.init_and_seed(settings.default_visit_date)
        doc_repo.reset_collections()
    return {
        "visit_date": settings.default_visit_date,
        "mode": settings.agent_mode,
        "technicians": rel_repo.list_technicians(),
        "initial_visits": BOOKED_CUSTOMERS_AND_VISITS,
        "test_cases": REQUIRED_TEST_CASES,
        "schedule": rel_repo.get_tomorrow_schedule_by_technician(settings.default_visit_date),
        "call_responses": rel_repo.get_call_responses(),
        "waiting_list": rel_repo.get_waiting_list(),
        "human_handoff_cases": doc_repo.find_human_handoff_cases(),
        "decision_logs": doc_repo.list_all_decision_logs(),
    }


@app.post("/api/reset")
def reset_state() -> dict[str, Any]:
    settings, rel_repo, doc_repo = _get_repos(force_local=True)
    rel_repo.init_and_seed(settings.default_visit_date)
    doc_repo.reset_collections()
    return bootstrap()


@app.post("/api/run-campaign")
def api_run_campaign() -> dict[str, Any]:
    settings = Settings.from_env()
    return run_10_customer_campaign(settings, force_local=(settings.agent_mode != "live"))


@app.post("/api/run-test-cases")
def api_run_test_cases() -> dict[str, Any]:
    settings = Settings.from_env()
    cases = run_all_8_test_cases(settings, force_local=(settings.agent_mode != "live"))
    return {"cases": cases}


@app.post("/api/simulate-call")
def api_simulate_call(req: SimulateCallRequest) -> dict[str, Any]:
    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    if req.reset_before_call or not settings.sqlite_path.exists():
        rel_repo.init_and_seed(settings.default_visit_date)
        doc_repo.reset_collections()

    try:
        final_state, trace = execute_visit_workflow(
            visit_id=req.visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=req.dtmf_input,
            customer_utterance=req.customer_utterance,
            simulated_no_answer=req.simulated_no_answer,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    waitlist_fills = []
    if req.assign_waitlist_if_freed and (final_state.get("decision") or {}).get("slot_freed"):
        waitlist_fills = rel_repo.assign_waitlist_to_freed_slots(settings.default_visit_date)

    return {
        "final_state": final_state,
        "trace": trace,
        "waitlist_fills": waitlist_fills,
        "schedule": rel_repo.get_tomorrow_schedule_by_technician(settings.default_visit_date),
        "call_responses": rel_repo.get_call_responses(),
        "waiting_list": rel_repo.get_waiting_list(),
        "human_handoff_cases": doc_repo.find_human_handoff_cases(),
    }


@app.post("/api/test-double-booking")
def api_test_double_booking() -> dict[str, Any]:
    settings, rel_repo, _ = _get_repos(force_local=True)
    if not settings.sqlite_path.exists():
        rel_repo.init_and_seed(settings.default_visit_date)
    schedule = rel_repo.get_tomorrow_schedule_by_technician(settings.default_visit_date)
    if not schedule:
        rel_repo.init_and_seed(settings.default_visit_date)
        schedule = rel_repo.get_tomorrow_schedule_by_technician(settings.default_visit_date)
    target = schedule[0]
    allowed = rel_repo.attempt_raw_schedule_insert(
        visit_id="V_CONFLICT_DEMO",
        technician_id=target["technician_id"],
        customer_id="C11",
        visit_date=settings.default_visit_date,
        slot_code=target["slot_code"],
    )
    return {
        "attempted_technician_id": target["technician_id"],
        "attempted_slot": target["slot_code"],
        "double_booking_allowed": allowed,
        "constraint": "UNIQUE (technician_id, visit_date, slot_code)",
        "message": (
            f"BLOCKED by DB UNIQUE constraint! Technician {target['technician_id']} is already booked at {target['slot_code']}."
            if not allowed
            else "ERROR: Duplicate booking was allowed."
        ),
    }


@app.get("/api/integration-page")
def integration_page() -> FileResponse:
    path = PROJECT_ROOT / "docs" / "integration_design.html"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Integration design page not generated yet.")
    return FileResponse(str(path))


@app.get("/api/download-zip")
def download_zip() -> FileResponse:
    zip_path = PROJECT_ROOT.parent / "voice-repair-agent.zip"
    if not zip_path.exists():
        raise HTTPException(status_code=404, detail="Project zip archive not found.")
    return FileResponse(str(zip_path), filename="voice-repair-agent.zip", media_type="application/zip")


# ---------------------------------------------------------------------------
# Twilio Real Voice Telephony Endpoints & TwiML Webhooks
# ---------------------------------------------------------------------------


class TwilioCallRequest(BaseModel):
    visit_id: str
    to_phone: str | None = None


def _ensure_seeded(settings: Settings, rel_repo: Any, doc_repo: Any) -> None:
    if settings.agent_mode != "live" and not settings.sqlite_path.exists():
        rel_repo.init_and_seed(settings.default_visit_date)
        doc_repo.reset_collections()


async def _parse_twilio_form(request: Request) -> dict[str, str]:
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    cfg = TwilioConfig.from_env()
    if cfg.validate_signature:
        sig = request.headers.get("X-Twilio-Signature")
        query_part = f"?{request.url.query}" if request.url.query else ""
        full_url = f"{cfg.public_base_url}{request.url.path}{query_part}"
        if not verify_twilio_signature(full_url, params, sig, cfg.auth_token):
            raise HTTPException(status_code=403, detail="Invalid X-Twilio-Signature header.")
    return params


@app.get("/api/twilio/config")
def api_twilio_config() -> dict[str, Any]:
    cfg = TwilioConfig.from_env()
    return {
        "configured": cfg.is_configured(),
        "from_number_set": bool(cfg.from_number),
        "public_base_url": cfg.public_base_url,
        "allowed_numbers_count": len(cfg.allowed_numbers),
        "validate_signature": cfg.validate_signature,
    }


@app.post("/api/twilio/call-visit")
def api_twilio_call_visit(req: TwilioCallRequest) -> dict[str, Any]:
    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    _ensure_seeded(settings, rel_repo, doc_repo)
    try:
        ctx = rel_repo.get_visit_context(req.visit_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if ctx.get("do_not_call"):
        raise HTTPException(status_code=400, detail=f"Customer {ctx['customer_id']} is on the Do-Not-Call list.")

    target_phone = req.to_phone or ctx["customer_phone"]
    try:
        call_meta = place_outbound_twilio_call(to_number=target_phone, visit_id=req.visit_id)
        return {"ok": True, "call": call_meta}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/webhooks/twilio/voice")
async def twilio_voice_webhook(request: Request, visit_id: str) -> Response:
    await _parse_twilio_form(request)
    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    _ensure_seeded(settings, rel_repo, doc_repo)
    try:
        ctx = rel_repo.get_visit_context(visit_id)
    except KeyError:
        return Response(content=build_final_say_twiml("Sorry, booking not found. Goodbye."), media_type="application/xml")

    if ctx.get("do_not_call"):
        return Response(
            content=build_final_say_twiml("This number is on our Do-Not-Call list. Goodbye."),
            media_type="application/xml",
        )

    twiml = build_ivr_twiml(
        visit_id=ctx["visit_id"],
        customer_name=ctx["customer_name"],
        appliance_type=ctx["appliance_type"],
        slot_code=ctx["slot_code"],
    )
    return Response(content=twiml, media_type="application/xml")


@app.post("/webhooks/twilio/dtmf")
async def twilio_dtmf_webhook(request: Request, visit_id: str) -> Response:
    params = await _parse_twilio_form(request)
    call_sid = params.get("CallSid", f"sim-{visit_id}")
    digits = params.get("Digits", "").strip()
    speech = params.get("SpeechResult", "").strip()

    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    _ensure_seeded(settings, rel_repo, doc_repo)
    session = _TWILIO_CALL_SESSIONS.setdefault(call_sid, {"visit_id": visit_id, "wrong_retries": 0, "completed": False})

    # Early spoken DND check (Case 8 before DTMF)
    if speech and extract_details_deterministic(utterance=speech).dnd_requested:
        final_state, _ = execute_visit_workflow(
            visit_id=visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=digits or None,
            customer_utterance=speech,
        )
        if (final_state.get("decision") or {}).get("slot_freed"):
            rel_repo.assign_waitlist_to_freed_slots(settings.default_visit_date)
        session["completed"] = True
        return Response(content=build_final_say_twiml(final_state["final_customer_message"]), media_type="application/xml")

    if digits in ("1", "3"):
        session["dtmf"] = digits
        prompt = (
            "Thank you for pressing 1 to confirm tomorrow's visit. "
            "Please tell us the appliance problem, a nearby landmark, and confirm your time slot, in Hindi or English."
            if digits == "1"
            else "You pressed 3 to reschedule. Please tell us your preferred slot tomorrow, "
            "appliance problem, and address landmark, in Hindi or English."
        )
        return Response(content=build_detail_gather_twiml(visit_id=visit_id, prompt_text=prompt), media_type="application/xml")

    if digits == "2":
        if not session.get("completed"):
            final_state, _ = execute_visit_workflow(
                visit_id=visit_id,
                rel_repo=rel_repo,
                doc_repo=doc_repo,
                settings=settings,
                dtmf_input="2",
            )
            if (final_state.get("decision") or {}).get("slot_freed"):
                rel_repo.assign_waitlist_to_freed_slots(settings.default_visit_date)
            session["completed"] = True
            msg = final_state["final_customer_message"]
        else:
            msg = "Your cancellation has already been recorded. Goodbye."
        return Response(content=build_final_say_twiml(msg), media_type="application/xml")

    # Wrong key (Case 1): record wrong_key, allow one reprompt, then escalate to human
    session["wrong_retries"] = int(session.get("wrong_retries", 0)) + 1
    ctx = rel_repo.get_visit_context(visit_id)
    if session["wrong_retries"] == 1:
        rel_repo.record_call_response(
            visit_id=visit_id,
            customer_id=ctx["customer_id"],
            call_status="wrong_key",
            dtmf_key=digits or None,
            summary=f"Twilio attempt 1 invalid key '{digits}'; reprompting customer.",
        )
        retry_twiml = build_ivr_twiml(
            visit_id=ctx["visit_id"],
            customer_name=ctx["customer_name"],
            appliance_type=ctx["appliance_type"],
            slot_code=ctx["slot_code"],
            retry_prompt=(
                f"Sorry, {digits or 'that'} is not a valid option. "
                "Please press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule."
            ),
        )
        return Response(content=retry_twiml, media_type="application/xml")

    if not session.get("completed"):
        final_state, _ = execute_visit_workflow(
            visit_id=visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=digits or "invalid",
        )
        session["completed"] = True
        msg = "We could not capture a valid option. A human coordinator will call you shortly. Goodbye."
    else:
        msg = "A human coordinator will follow up with you shortly. Goodbye."
    return Response(content=build_final_say_twiml(msg), media_type="application/xml")


@app.post("/webhooks/twilio/details")
async def twilio_details_webhook(request: Request, visit_id: str) -> Response:
    params = await _parse_twilio_form(request)
    call_sid = params.get("CallSid", f"sim-{visit_id}")
    speech = params.get("SpeechResult") or params.get("TranscriptionText") or ""

    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    _ensure_seeded(settings, rel_repo, doc_repo)
    session = _TWILIO_CALL_SESSIONS.setdefault(call_sid, {"visit_id": visit_id, "dtmf": "1", "completed": False})

    if not session.get("completed"):
        final_state, _ = execute_visit_workflow(
            visit_id=visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=session.get("dtmf", "1"),
            customer_utterance=speech,
        )
        if (final_state.get("decision") or {}).get("slot_freed"):
            rel_repo.assign_waitlist_to_freed_slots(settings.default_visit_date)
        session["completed"] = True
        reply = final_state["final_customer_message"]
    else:
        reply = "Your details have already been recorded. Thank you!"

    return Response(content=build_final_say_twiml(reply), media_type="application/xml")


@app.post("/webhooks/twilio/no-answer")
async def twilio_no_answer_webhook(request: Request, visit_id: str, stage: str = "ivr") -> Response:
    params = await _parse_twilio_form(request)
    call_sid = params.get("CallSid", f"sim-{visit_id}")
    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    _ensure_seeded(settings, rel_repo, doc_repo)
    session = _TWILIO_CALL_SESSIONS.setdefault(call_sid, {"visit_id": visit_id, "completed": False})

    if not session.get("completed"):
        execute_visit_workflow(
            visit_id=visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=session.get("dtmf") if stage == "details" else None,
            simulated_no_answer=(stage != "details"),
        )
        session["completed"] = True

    return Response(
        content=build_final_say_twiml("We did not receive a response. Our coordinator will follow up with you. Goodbye."),
        media_type="application/xml",
    )


@app.post("/webhooks/twilio/status")
async def twilio_status_webhook(request: Request, visit_id: str) -> dict[str, Any]:
    params = await _parse_twilio_form(request)
    call_sid = params.get("CallSid", f"sim-{visit_id}")
    call_status = params.get("CallStatus", "").lower()
    settings, rel_repo, doc_repo = _get_repos(force_local=(Settings.from_env().agent_mode != "live"))
    _ensure_seeded(settings, rel_repo, doc_repo)
    session = _TWILIO_CALL_SESSIONS.setdefault(call_sid, {"visit_id": visit_id, "completed": False})

    if call_status in ("no-answer", "busy", "failed", "canceled") and not session.get("completed"):
        execute_visit_workflow(
            visit_id=visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            simulated_no_answer=True,
        )
        session["completed"] = True

    return {"ok": True, "visit_id": visit_id, "twilio_status": call_status}
