"""CLI runner for batch campaign, 8 test cases, and interactive voice/text call simulation."""

from __future__ import annotations

import argparse
import json

from app.config import Settings
from app.graph import execute_visit_workflow
from app.runtime import create_repositories, run_10_customer_campaign, run_all_8_test_cases
from app.telephony.twilio_client import place_outbound_twilio_call


def _print_banner(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def main() -> None:
    parser = argparse.ArgumentParser(description="SevaFix Voice AI Repair Agent CLI")
    parser.add_argument(
        "command",
        choices=["batch", "test-cases", "interactive", "twilio-call"],
        help="Run 10-customer campaign, all 8 test cases, interactive text call, or real Twilio outbound call.",
    )
    parser.add_argument(
        "--mode",
        choices=["local", "live"],
        default=None,
        help="Override AGENT_MODE (local uses SQLite+JSON; live uses Postgres+Mongo+LangGraph+Gemini).",
    )
    parser.add_argument("--visit-id", default="V01", help="Visit ID for interactive / twilio-call mode (V01..V10).")
    parser.add_argument(
        "--to-phone",
        default=None,
        help="Consented E.164 phone number to dial via Twilio (must be listed in TWILIO_ALLOWED_NUMBERS).",
    )
    args = parser.parse_args()

    settings = Settings.from_env()
    force_local = (args.mode == "local") or (args.mode is None and settings.agent_mode != "live")

    if args.command == "batch":
        _print_banner("RUNNING 10-CUSTOMER CAMPAIGN + 4 WAITLIST BACKFILL")
        res = run_10_customer_campaign(settings, force_local=force_local)
        for run in res["visit_runs"]:
            dec = run["decision"]
            print(
                f"[{run['visit_id']}] {run['customer_name']:16s} | status={run['call_status']:20s} "
                f"| action={dec['decision_action']:20s} | human={str(run['escalate_to_human']):5s} "
                f"| {dec['one_line_reason']}"
            )
        _print_banner("TOMORROW'S FINAL SCHEDULE BY TECHNICIAN")
        for row in res["final_schedule"]:
            print(
                f"{row['technician_id']} ({row['technician_name']:13s}) | {row['slot_code']} | "
                f"{row['visit_id']} | {row['customer_name']:16s} | {row['appliance_type']:15s} | {row['status']}"
            )
        _print_banner("HUMAN HANDOFF QUEUE (MONGODB QUERY)")
        for doc in res["human_handoff_cases"]:
            print(f"{doc['visit_id']} | priority={doc['human_priority']} | {doc['human_handoff_reason']}")
        print(f"\nDouble-booking prevention verified: {res['double_booking_blocked']}")

    elif args.command == "test-cases":
        _print_banner("RUNNING ALL 8 REQUIRED TEST CASES")
        cases = run_all_8_test_cases(settings, force_local=force_local)
        for c in cases:
            print(f"\nCase {c['case_number']}: {c['title']}")
            print(f"  Path     : {' -> '.join(c['agent_sequence'])}")
            print(f"  Status   : {c['call_status']}")
            print(f"  Escalate : {c['escalate_to_human']} ({c['human_handoff_reason']})")
            print(f"  Reason   : {c['decision']['one_line_reason']}")
            if c["waitlist_backfill"]:
                for wb in c["waitlist_backfill"]:
                    print(f"  Waitlist : {wb['one_line_reason']}")

    elif args.command == "interactive":
        rel_repo, doc_repo = create_repositories(settings, force_local=force_local)
        rel_repo.init_and_seed(settings.default_visit_date)
        doc_repo.reset_collections()
        ctx = rel_repo.get_visit_context(args.visit_id)

        _print_banner(f"INTERACTIVE CALL SIMULATION — {ctx['visit_id']} ({ctx['customer_name']})")
        print(
            f"Agent: Namaste {ctx['customer_name']}! Calling regarding tomorrow's {ctx['appliance_type']} "
            f"visit ({ctx['slot_code']}).\n"
            "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule (or 'na' for no answer)."
        )
        dtmf = input("Customer DTMF (1/2/3/7/na): ").strip()
        no_ans = dtmf.lower() == "na"
        utterance = ""
        if dtmf in ("1", "3"):
            utterance = input("Customer follow-up reply (Hindi / Hinglish / English): ").strip()

        final_state, _ = execute_visit_workflow(
            visit_id=args.visit_id,
            rel_repo=rel_repo,
            doc_repo=doc_repo,
            settings=settings,
            dtmf_input=None if no_ans else dtmf,
            customer_utterance=utterance,
            simulated_no_answer=no_ans,
        )
        print("\n--- RESULT ---")
        print(json.dumps(final_state.get("decision"), indent=2, ensure_ascii=False))
        print("Agent Message:", final_state.get("final_customer_message"))

    elif args.command == "twilio-call":
        rel_repo, doc_repo = create_repositories(settings, force_local=force_local)
        if force_local and not settings.sqlite_path.exists():
            rel_repo.init_and_seed(settings.default_visit_date)
            doc_repo.reset_collections()
        ctx = rel_repo.get_visit_context(args.visit_id)
        target_phone = args.to_phone or ctx["customer_phone"]
        _print_banner(f"PLACING REAL TWILIO CALL — {ctx['visit_id']} ({ctx['customer_name']}) -> {target_phone}")
        call_meta = place_outbound_twilio_call(to_number=target_phone, visit_id=args.visit_id)
        print(json.dumps(call_meta, indent=2))


if __name__ == "__main__":
    main()
