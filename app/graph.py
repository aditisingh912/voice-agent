"""LangGraph StateGraph wiring Calling, Detail, RAG, Decision, and Human Handoff nodes."""

from __future__ import annotations

from typing import Any

from app.agents.calling_agent import calling_agent_node
from app.agents.decision_agent import decision_agent_node
from app.agents.detail_agent import detail_agent_node
from app.agents.human_handoff_agent import human_handoff_node
from app.agents.rag_agent import rag_agent_node
from app.config import Settings
from app.db.base import DocumentRepository, RelationalRepository
from app.models.schemas import AgentState
from app.tracing.langsmith_tracer import LocalTraceRecorder, configure_langsmith_env

try:
    from langgraph.graph import END, START, StateGraph

    LANGGRAPH_AVAILABLE = True
except ImportError:
    LANGGRAPH_AVAILABLE = False
    START = "__start__"
    END = "__end__"


def route_after_calling(state: AgentState) -> str:
    return "detail_agent" if state.get("next_route") == "detail" else "decision_agent"


def route_after_detail(state: AgentState) -> str:
    return "rag_faq_agent" if state.get("next_route") == "rag" else "decision_agent"


def route_after_decision(state: AgentState) -> str:
    return "human_handoff" if state.get("escalate_to_human") else END


def build_langgraph_app(
    rel_repo: RelationalRepository,
    doc_repo: DocumentRepository,
    settings: Settings,
) -> Any:
    """Compile the real LangGraph StateGraph with conditional edges and human handoff."""
    if not LANGGRAPH_AVAILABLE:
        raise RuntimeError("langgraph is not installed. Run `pip install langgraph`.")

    graph = StateGraph(AgentState)
    graph.add_node("calling_agent", lambda s: calling_agent_node(s, rel_repo))
    graph.add_node("detail_agent", lambda s: detail_agent_node(s, doc_repo, settings))
    graph.add_node("rag_faq_agent", lambda s: rag_agent_node(s, settings))
    graph.add_node("decision_agent", lambda s: decision_agent_node(s, rel_repo, doc_repo))
    graph.add_node("human_handoff", human_handoff_node)

    graph.add_edge(START, "calling_agent")
    graph.add_conditional_edges(
        "calling_agent",
        route_after_calling,
        {"detail_agent": "detail_agent", "decision_agent": "decision_agent"},
    )
    graph.add_conditional_edges(
        "detail_agent",
        route_after_detail,
        {"rag_faq_agent": "rag_faq_agent", "decision_agent": "decision_agent"},
    )
    graph.add_edge("rag_faq_agent", "decision_agent")
    graph.add_conditional_edges(
        "decision_agent",
        route_after_decision,
        {"human_handoff": "human_handoff", END: END},
    )
    graph.add_edge("human_handoff", END)

    return graph.compile()


class LocalStateGraphRunner:
    """Exact mirror runner of the compiled StateGraph topology for zero-dependency test environments."""

    def __init__(
        self,
        rel_repo: RelationalRepository,
        doc_repo: DocumentRepository,
        settings: Settings,
    ) -> None:
        self.rel_repo = rel_repo
        self.doc_repo = doc_repo
        self.settings = settings
        self.recorder = LocalTraceRecorder(project_name=settings.langchain_project)

    def invoke(self, initial_state: AgentState) -> tuple[AgentState, dict[str, Any]]:
        run = self.recorder.start_run(
            name=f"visit_confirmation_{initial_state['visit_id']}",
            inputs={
                "visit_id": initial_state["visit_id"],
                "dtmf_input": initial_state.get("dtmf_input"),
                "simulated_no_answer": initial_state.get("simulated_no_answer", False),
                "customer_utterance": initial_state.get("customer_utterance", ""),
            },
        )
        state: dict[str, Any] = dict(initial_state)
        state["trace_id"] = run["trace_id"]

        try:
            with self.recorder.span(run, "calling_agent", {"dtmf": state.get("dtmf_input")}) as sp:
                upd = calling_agent_node(state, self.rel_repo)  # type: ignore[arg-type]
                state.update(upd)
                sp["outputs"] = {"call_status": state.get("call_status"), "next_route": state.get("next_route")}

            nxt = route_after_calling(state)  # type: ignore[arg-type]
            if nxt == "detail_agent":
                with self.recorder.span(run, "detail_agent", {"utterance": state.get("customer_utterance")}) as sp:
                    upd = detail_agent_node(state, self.doc_repo, self.settings)  # type: ignore[arg-type]
                    state.update(upd)
                    sp["outputs"] = {"extracted_details": state.get("extracted_details"), "next_route": state.get("next_route")}

                if route_after_detail(state) == "rag_faq_agent":  # type: ignore[arg-type]
                    with self.recorder.span(run, "rag_faq_agent", {"faq_query": state.get("extracted_details", {}).get("faq_question")}) as sp:
                        upd = rag_agent_node(state, self.settings)  # type: ignore[arg-type]
                        state.update(upd)
                        sp["outputs"] = {"rag_result": state.get("rag_result")}

            with self.recorder.span(run, "decision_agent", {"call_status": state.get("call_status")}) as sp:
                upd = decision_agent_node(state, self.rel_repo, self.doc_repo)  # type: ignore[arg-type]
                state.update(upd)
                sp["outputs"] = {"decision": state.get("decision"), "escalate_to_human": state.get("escalate_to_human")}

            if route_after_decision(state) == "human_handoff":  # type: ignore[arg-type]
                with self.recorder.span(run, "human_handoff", {"reason": state.get("human_handoff_reason")}) as sp:
                    upd = human_handoff_node(state)  # type: ignore[arg-type]
                    state.update(upd)
                    sp["outputs"] = {"final_customer_message": state.get("final_customer_message")}

            self.recorder.finish_run(
                run,
                outputs={
                    "decision": state.get("decision"),
                    "escalate_to_human": state.get("escalate_to_human"),
                    "agent_sequence": state.get("agent_sequence"),
                },
            )
        except Exception as exc:
            self.recorder.finish_run(run, error=f"{type(exc).__name__}: {exc}")
            raise

        return state, run  # type: ignore[return-value]


def execute_visit_workflow(
    visit_id: str,
    rel_repo: RelationalRepository,
    doc_repo: DocumentRepository,
    settings: Settings,
    dtmf_input: str | None = None,
    customer_utterance: str = "",
    simulated_no_answer: bool = False,
) -> tuple[AgentState, dict[str, Any]]:
    """Run the workflow using real LangGraph when installed/live, or LocalStateGraphRunner."""
    ctx = rel_repo.get_visit_context(visit_id)
    recorder = LocalTraceRecorder(project_name=settings.langchain_project)
    configure_langsmith_env(settings)

    initial_state: AgentState = {
        "visit_id": ctx["visit_id"],
        "customer_id": ctx["customer_id"],
        "customer_name": ctx["customer_name"],
        "customer_phone": ctx["customer_phone"],
        "preferred_language": ctx["preferred_language"],
        "visit_date": ctx["visit_date"],
        "current_slot": ctx["slot_code"],
        "current_technician_id": ctx["technician_id"],
        "appliance_type": ctx["appliance_type"],
        "existing_issue": ctx["reported_issue"],
        "existing_landmark": ctx["landmark"],
        "do_not_call": ctx["do_not_call"],
        "dtmf_input": dtmf_input,
        "dtmf_retries": 0,
        "customer_utterance": customer_utterance,
        "simulated_no_answer": simulated_no_answer,
        "transcript_turns": [],
        "agent_sequence": [],
        "error": None,
    }

    if LANGGRAPH_AVAILABLE and settings.agent_mode == "live":
        run = recorder.start_run(
            name=f"langgraph_visit_{visit_id}",
            inputs={"visit_id": visit_id, "dtmf_input": dtmf_input, "customer_utterance": customer_utterance},
        )
        initial_state["trace_id"] = run["trace_id"]
        compiled = build_langgraph_app(rel_repo, doc_repo, settings)
        final_state = compiled.invoke(
            initial_state,
            config={"run_id": run["trace_id"], "tags": ["voice-repair-agent", visit_id]},
        )
        recorder.finish_run(run, outputs={"decision": final_state.get("decision")})
        return final_state, run

    runner = LocalStateGraphRunner(rel_repo, doc_repo, settings)
    return runner.invoke(initial_state)
