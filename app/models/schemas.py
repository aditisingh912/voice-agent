"""Pydantic models and LangGraph state definition for the Voice AI Agent."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


class SlotCode(str, Enum):
    SLOT_1 = "09:00-11:00"
    SLOT_2 = "11:00-13:00"
    SLOT_3 = "14:00-16:00"
    SLOT_4 = "16:00-18:00"


VALID_SLOTS: tuple[str, ...] = tuple(s.value for s in SlotCode)


class CallStatus(str, Enum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    RESCHEDULE_REQUESTED = "reschedule_requested"
    WRONG_KEY = "wrong_key"
    NO_ANSWER = "no_answer"
    DND_OPT_OUT = "dnd_opt_out"


class ExtractedVisitDetails(BaseModel):
    """Structured JSON extracted from Hindi, Hinglish, or English customer responses."""

    language_detected: Literal["en", "hi", "hinglish", "unknown"] = Field(
        default="en",
        description="Detected language of the customer utterance.",
    )
    intent: Literal[
        "confirm",
        "cancel",
        "reschedule",
        "question",
        "dnd_opt_out",
        "emergency",
        "unclear",
    ] = Field(
        default="confirm",
        description="True operational intent inferred from the customer's words.",
    )
    customer_available: bool = Field(
        default=True,
        description="False if customer indicates they will not be at home or cannot host visit.",
    )
    appliance_type: str | None = Field(
        default=None,
        description="Appliance category e.g. AC, Refrigerator, Washing Machine, Microwave, RO Purifier.",
    )
    appliance_problem: str | None = Field(
        default=None,
        description="Concise normalized summary of the reported fault in English.",
    )
    address_landmark: str | None = Field(
        default=None,
        description="Extracted nearby landmark or address note.",
    )
    preferred_time_slot: Literal["09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"] | None = Field(
        default=None,
        description="Exact 2-hour slot window ONLY if unambiguously specified; otherwise null.",
    )
    raw_time_expression: str | None = Field(
        default=None,
        description="Raw time phrase spoken/typed by customer (e.g., 'after lunch maybe').",
    )
    urgency: Literal["normal", "urgent", "emergency"] = Field(
        default="normal",
        description="'emergency' for fire/smoke/burning smell/spark/electric shock hazards.",
    )
    needs_clarification: bool = Field(
        default=False,
        description="True when time slot or problem is vague/ambiguous and needs follow-up or human review.",
    )
    clarification_reason: str | None = Field(
        default=None,
        description="Short explanation of why input is ambiguous.",
    )
    has_faq_question: bool = Field(
        default=False,
        description="True if customer asks a pricing, warranty, or policy question.",
    )
    faq_question: str | None = Field(
        default=None,
        description="The specific question asked by the customer.",
    )
    dnd_requested: bool = Field(
        default=False,
        description="True if customer asks not to be called again / opts out.",
    )
    confidence: float = Field(
        default=0.9,
        ge=0.0,
        le=1.0,
        description="Extraction confidence between 0 and 1.",
    )


class RAGResult(BaseModel):
    """Grounded FAQ / pricing lookup result."""

    answered: bool = Field(
        description="True ONLY if the FAQ/price list directly and unambiguously answers the question."
    )
    answer_text: str = Field(
        description="Grounded reply to the customer or explicit admission that the price/info is unknown."
    )
    matched_sections: list[str] = Field(default_factory=list)
    top_score: float = 0.0
    requires_human_handoff: bool = False
    handoff_reason: str | None = None


class ScheduleDecision(BaseModel):
    """Final scheduling / routing output from the Decision Agent."""

    visit_id: str
    customer_id: str
    decision_action: Literal[
        "confirmed_slot",
        "rescheduled_slot",
        "freed_slot_cancelled",
        "freed_slot_dnd",
        "human_handoff",
        "waitlist_assigned",
    ]
    assigned_technician_id: str | None = None
    assigned_technician_name: str | None = None
    assigned_slot: str | None = None
    slot_freed: bool = False
    freed_technician_id: str | None = None
    freed_slot: str | None = None
    escalate_to_human: bool = False
    human_priority: Literal["normal", "high", "urgent_safety"] = "normal"
    one_line_reason: str
    waitlist_fill: dict[str, Any] | None = None


class AgentState(TypedDict, total=False):
    """LangGraph shared state passed between Calling, Detail, RAG, Decision, and Handoff nodes."""

    # Input identifiers & context
    trace_id: str
    visit_id: str
    customer_id: str
    customer_name: str
    customer_phone: str
    preferred_language: str
    visit_date: str
    current_slot: str
    current_technician_id: str
    appliance_type: str
    existing_issue: str
    existing_landmark: str
    do_not_call: bool

    # Simulated customer inputs for the run
    dtmf_input: str | None
    dtmf_retries: int
    customer_utterance: str | None
    simulated_no_answer: bool

    # Calling agent outputs
    call_status: str
    calling_prompt: str
    calling_reply: str
    next_route: str

    # Detail + RAG outputs
    extracted_details: dict[str, Any]
    detail_prompt: str
    detail_reply: str
    rag_result: dict[str, Any]

    # Decision + Handoff outputs
    decision: dict[str, Any]
    escalate_to_human: bool
    human_handoff_reason: str | None
    final_customer_message: str
    transcript_turns: list[dict[str, Any]]
    agent_sequence: list[str]
    error: str | None
