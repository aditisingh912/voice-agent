"""FastAPI web server and interactive Voice AI Agent simulator API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import PROJECT_ROOT, Settings
from app.graph import execute_visit_workflow
from app.runtime import create_repositories, run_10_customer_campaign, run_all_8_test_cases
from data.mock_seed import BOOKED_CUSTOMERS_AND_VISITS, REQUIRED_TEST_CASES

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="SevaFix Voice AI Repair Agent", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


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
