"""Runtime orchestrator: repository factory, 10-customer campaign runner, and 8-test-case runner."""

from __future__ import annotations

from typing import Any

from app.config import Settings
from app.db.base import DocumentRepository, RelationalRepository
from app.db.local_doc_repo import LocalDocRepo
from app.db.mongo_repo import MongoRepo
from app.db.postgres_repo import PostgresRepo
from app.db.sqlite_repo import SqliteRepo
from app.graph import execute_visit_workflow
from data.mock_seed import BOOKED_CUSTOMERS_AND_VISITS, REQUIRED_TEST_CASES


def create_repositories(
    settings: Settings,
    force_local: bool = False,
) -> tuple[RelationalRepository, DocumentRepository]:
    """Instantiate PostgreSQL+MongoDB in live mode, or SQLite+LocalDocRepo in local mode."""
    if not force_local and settings.agent_mode == "live":
        return PostgresRepo(settings.postgres_dsn), MongoRepo(settings.mongo_uri, settings.mongo_db)
    return SqliteRepo(settings.sqlite_path), LocalDocRepo(settings.local_doc_dir)


def run_10_customer_campaign(
    settings: Settings,
    force_local: bool = False,
) -> dict[str, Any]:
    """Seed 10 booked visits + 3 technicians + 4 waitlist customers, run all 10 calls, and fill freed slots."""
    rel_repo, doc_repo = create_repositories(settings, force_local=force_local)
    visit_date = settings.default_visit_date
    rel_repo.init_and_seed(visit_date)
    doc_repo.reset_collections()

    visit_runs: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []

    for item in BOOKED_CUSTOMERS_AND_VISITS:
        final_state, trace = execute_visit_workflow(
            visit_id=item["visit_id"],
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=item.get("sim_dtmf"),
            customer_utterance=item.get("sim_utterance", ""),
            simulated_no_answer=bool(item.get("sim_no_answer", False)),
        )
        traces.append(trace)
        visit_runs.append(
            {
                "visit_id": item["visit_id"],
                "customer_name": item["customer_name"],
                "initial_slot": item["slot_code"],
                "initial_technician": item["technician_id"],
                "call_status": final_state.get("call_status"),
                "agent_sequence": final_state.get("agent_sequence"),
                "extracted_details": final_state.get("extracted_details"),
                "rag_result": final_state.get("rag_result"),
                "decision": final_state.get("decision"),
                "escalate_to_human": final_state.get("escalate_to_human"),
                "final_message": final_state.get("final_customer_message"),
            }
        )

    # Fill freed and open capacity from the 4 waiting list customers
    waitlist_assignments = rel_repo.assign_waitlist_to_freed_slots(visit_date)
    for wl in waitlist_assignments:
        doc_repo.save_decision_log(
            {
                "visit_id": wl["new_visit_id"],
                "customer_id": wl["customer_id"],
                "customer_name": wl["customer_name"],
                "trace_id": None,
                "agent_sequence": ["decision_agent"],
                "call_status": "waitlist_backfill",
                "rag_used": False,
                "rag_hit": None,
                "escalate_to_human": False,
                "human_priority": "normal",
                "human_handoff_reason": None,
                "decision_action": "waitlist_assigned",
                "one_line_reason": wl["one_line_reason"],
                "slot_assigned": wl["slot_code"],
                "technician_id": wl["technician_id"],
                "slot_freed": False,
                "freed_slot": None,
                "error": None,
            }
        )

    # Verify double-booking constraint at DB level
    double_book_allowed = rel_repo.attempt_raw_schedule_insert(
        visit_id="V_CONFLICT_TEST",
        technician_id="T1",
        customer_id="C01",
        visit_date=visit_date,
        slot_code="09:00-11:00",
    )

    return {
        "visit_date": visit_date,
        "visit_runs": visit_runs,
        "waitlist_assignments": waitlist_assignments,
        "final_schedule": rel_repo.get_tomorrow_schedule_by_technician(visit_date),
        "call_responses": rel_repo.get_call_responses(),
        "waiting_list": rel_repo.get_waiting_list(),
        "human_handoff_cases": doc_repo.find_human_handoff_cases(),
        "double_booking_blocked": not double_book_allowed,
        "traces": traces,
    }


def run_all_8_test_cases(
    settings: Settings,
    force_local: bool = False,
) -> list[dict[str, Any]]:
    """Run each of the 8 required test cases independently against a fresh initial 10-visit DB snapshot."""
    rel_repo, doc_repo = create_repositories(settings, force_local=force_local)
    visit_date = settings.default_visit_date
    results: list[dict[str, Any]] = []

    for case in REQUIRED_TEST_CASES:
        rel_repo.init_and_seed(visit_date)
        doc_repo.reset_collections()

        final_state, trace = execute_visit_workflow(
            visit_id=case["visit_id"],
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=case.get("dtmf_input"),
            customer_utterance=case.get("customer_utterance", ""),
            simulated_no_answer=bool(case.get("simulated_no_answer", False)),
        )

        # If a slot was freed (Cases 3 or 8), run waiting-list assignment to show backfill
        waitlist_fills = []
        decision = final_state.get("decision") or {}
        if decision.get("slot_freed"):
            waitlist_fills = rel_repo.assign_waitlist_to_freed_slots(visit_date)

        # Fetch recorded call_response and mongo document
        responses = [r for r in rel_repo.get_call_responses() if r["visit_id"] == case["visit_id"]]
        mongo_doc = doc_repo.get_sample_document(case["visit_id"])

        results.append(
            {
                "case_number": case["case_number"],
                "title": case["title"],
                "visit_id": case["visit_id"],
                "input": {
                    "dtmf_input": case.get("dtmf_input"),
                    "simulated_no_answer": case.get("simulated_no_answer", False),
                    "customer_utterance": case.get("customer_utterance", ""),
                },
                "call_status": final_state.get("call_status"),
                "agent_sequence": final_state.get("agent_sequence"),
                "calling_reply": final_state.get("calling_reply"),
                "extracted_details": final_state.get("extracted_details"),
                "rag_result": final_state.get("rag_result"),
                "decision": decision,
                "escalate_to_human": final_state.get("escalate_to_human"),
                "human_handoff_reason": final_state.get("human_handoff_reason"),
                "final_customer_message": final_state.get("final_customer_message"),
                "waitlist_backfill": waitlist_fills,
                "db_call_responses": responses,
                "mongo_decision_doc": mongo_doc,
                "trace_id": trace["trace_id"],
            }
        )

    return results
