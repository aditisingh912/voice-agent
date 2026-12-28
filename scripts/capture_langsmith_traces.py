"""Capture one successful LangSmith trace and one failed LangSmith trace.

When LANGCHAIN_TRACING_V2=true and a valid LANGSMITH_API_KEY is configured,
this streams both runs directly to https://smith.langchain.com and prints their trace URLs.
In offline/local mode, it also writes RunTree JSON snapshots into results/traces/.
"""

from __future__ import annotations

import json

from app.config import PROJECT_ROOT, Settings
from app.graph import execute_visit_workflow
from app.runtime import create_repositories
from app.tracing.langsmith_tracer import LocalTraceRecorder, configure_langsmith_env


def main() -> None:
    settings = Settings.from_env()
    traces_dir = PROJECT_ROOT / "results" / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    langsmith_enabled = configure_langsmith_env(settings)

    rel_repo, doc_repo = create_repositories(settings, force_local=(settings.agent_mode != "live"))
    rel_repo.init_and_seed(settings.default_visit_date)
    doc_repo.reset_collections()

    # 1. Successful Trace (V02: Hindi confirmation + structured extraction + schedule confirmed)
    _, success_trace = execute_visit_workflow(
        visit_id="V02",
        rel_repo=rel_repo,
        doc_repo=doc_repo,
        settings=settings,
        dtmf_input="1",
        customer_utterance="मेरी वाशिंग मशीन स्पिन नहीं कर रही है, शिव मंदिर के पास घर है, सुबह 9 से 11 बजे ठीक रहेगा।",
    )
    (traces_dir / "successful_trace.json").write_text(
        json.dumps(success_trace, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # 2. Failed Trace (deliberate error demonstration: invalid visit lookup / simulated upstream timeout)
    recorder = LocalTraceRecorder(project_name=settings.langchain_project)
    failed_trace = recorder.start_run(
        name="langgraph_visit_V99_failure_demo",
        inputs={"visit_id": "V99", "dtmf_input": "1", "customer_utterance": "Simulate DB/LLM error"},
    )
    try:
        with recorder.span(failed_trace, "calling_agent", {"visit_id": "V99"}):
            rel_repo.get_visit_context("V99")  # Raises KeyError intentionally
    except Exception as exc:
        recorder.finish_run(
            failed_trace,
            error=f"{type(exc).__name__}: {exc} (simulated upstream booking lookup failure -> circuit breaker triggered human fallback)",
        )

    (traces_dir / "failed_trace.json").write_text(
        json.dumps(failed_trace, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print("Successful Trace ID:", success_trace["trace_id"])
    print("Failed Trace ID    :", failed_trace["trace_id"])
    if langsmith_enabled:
        s_url = recorder.get_langsmith_url(success_trace["trace_id"], settings)
        f_url = recorder.get_langsmith_url(failed_trace["trace_id"], settings)
        print("LangSmith Success URL:", s_url or "Pending ingestion in LangSmith UI")
        print("LangSmith Failed URL :", f_url or "Pending ingestion in LangSmith UI")
    else:
        print("LangSmith cloud disabled/offline; saved local RunTree snapshots under results/traces/.")


if __name__ == "__main__":
    main()
