"""Run all 8 test cases, 10-customer campaign, and export markdown/JSON evidence into results/."""

from __future__ import annotations

import json

from app.config import PROJECT_ROOT, Settings
from app.runtime import run_10_customer_campaign, run_all_8_test_cases


def main() -> None:
    settings = Settings.from_env()
    results_dir = PROJECT_ROOT / "results"
    traces_dir = results_dir / "traces"
    results_dir.mkdir(parents=True, exist_ok=True)
    traces_dir.mkdir(parents=True, exist_ok=True)

    # 1. Run 10-customer campaign
    campaign = run_10_customer_campaign(settings, force_local=True)
    (results_dir / "campaign_summary.json").write_text(
        json.dumps(
            {
                "visit_date": campaign["visit_date"],
                "double_booking_blocked": campaign["double_booking_blocked"],
                "final_schedule": campaign["final_schedule"],
                "call_responses": campaign["call_responses"],
                "waiting_list": campaign["waiting_list"],
                "human_handoff_cases": campaign["human_handoff_cases"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Save sample MongoDB document (V09 emergency burning smell)
    sample_doc = next(
        (d for d in campaign["human_handoff_cases"] if d.get("visit_id") == "V09"),
        campaign["human_handoff_cases"][0] if campaign["human_handoff_cases"] else {},
    )
    (results_dir / "sample_mongo_document.json").write_text(
        json.dumps(sample_doc, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # 2. Run all 8 isolated test cases
    test_cases = run_all_8_test_cases(settings, force_local=True)
    (results_dir / "test_case_results.json").write_text(
        json.dumps(test_cases, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Render crisp markdown report
    md_lines = [
        "# Test Case Execution Results (8 Required Cases)",
        "",
        f"Run against initial 10-visit / 3-technician / 4-waitlist snapshot (`visit_date={campaign['visit_date']}`).",
        "",
        "| Case | Scenario | Call Status | Path | Escalate | One-Line Decision Reason |",
        "|---|---|---|---|---|---|",
    ]
    for c in test_cases:
        path_str = " -> ".join(c["agent_sequence"])
        esc = "YES" if c["escalate_to_human"] else "NO"
        reason = c["decision"]["one_line_reason"].replace("|", "/")
        md_lines.append(
            f"| {c['case_number']} | {c['title']} | `{c['call_status']}` | `{path_str}` | {esc} | {reason} |"
        )

    md_lines.append("")
    for c in test_cases:
        md_lines.extend(
            [
                f"## Case {c['case_number']}: {c['title']}",
                f"- **Visit ID**: `{c['visit_id']}`",
                f"- **Inputs**: `dtmf={c['input']['dtmf_input']}`, `no_answer={c['input']['simulated_no_answer']}`, `utterance={c['input']['customer_utterance']!r}`",
                f"- **Graph Route**: `{' -> '.join(c['agent_sequence'])}`",
                f"- **Calling Reply**: {c['calling_reply']}",
            ]
        )
        if c["extracted_details"]:
            md_lines.append(
                f"- **Extracted JSON**: `{json.dumps(c['extracted_details'], ensure_ascii=False)}`"
            )
        if c["rag_result"]:
            md_lines.append(
                f"- **RAG Result**: `answered={c['rag_result']['answered']}` — {c['rag_result']['answer_text']}"
            )
        md_lines.append(f"- **Final Message**: {c['final_customer_message']}")
        md_lines.append(f"- **One-Line Reason**: {c['decision']['one_line_reason']}")
        if c["waitlist_backfill"]:
            for wb in c["waitlist_backfill"]:
                md_lines.append(f"- **Waitlist Backfill**: {wb['one_line_reason']}")
        md_lines.append("")

    (results_dir / "test_case_results.md").write_text("\n".join(md_lines), encoding="utf-8")

    # 3. Export one successful trace (V02 Hindi confirmation) & one failed/error trace
    success_trace = campaign["traces"][1]  # V02 Hindi confirmation
    (traces_dir / "successful_trace.json").write_text(
        json.dumps(success_trace, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print("Saved results/campaign_summary.json, results/test_case_results.md, results/sample_mongo_document.json")


if __name__ == "__main__":
    main()
