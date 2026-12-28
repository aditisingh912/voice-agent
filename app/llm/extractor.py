"""Multilingual (Hindi / Hinglish / English) structured extractor via LangChain + deterministic fallback."""

from __future__ import annotations

import re
from typing import Any

from app.config import Settings
from app.models.schemas import ExtractedVisitDetails

try:
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_google_genai import ChatGoogleGenerativeAI

    LANGCHAIN_LLM_AVAILABLE = True
except ImportError:
    LANGCHAIN_LLM_AVAILABLE = False


EXTRACTION_SYSTEM_PROMPT = """You are a multilingual (Hindi, Hinglish, English) intake assistant for a home appliance repair service.
Convert the customer's reply into the exact `ExtractedVisitDetails` JSON schema.

Rules:
1. Valid 2-hour slots are ONLY: "09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00".
2. If the customer gives an ambiguous or vague time (e.g., "after lunch maybe", "dopahar ke baad", "anytime"), set `preferred_time_slot = null`, `needs_clarification = true`, and explain why in `clarification_reason`.
3. If the customer reports a burning smell, smoke, sparks, melted plug, or electric shock (in English, Hindi, or Hinglish), set `urgency = "emergency"` and `intent = "emergency"`.
4. If the customer says they will NOT be home / available (even if they earlier pressed 1), set `customer_available = false` and `intent = "cancel"`.
5. If the customer says "Do not call me again" / "mujhe dobara call mat karna" / opts out, set `dnd_requested = true` and `intent = "dnd_opt_out"`.
6. If the customer asks a price/FAQ question, set `has_faq_question = true` and capture `faq_question`.
7. Detect language as "hi" (Devanagari Hindi), "hinglish" (Hindi words in Latin script), or "en" (English).
8. Summarize `appliance_problem` concisely in English even when input is in Hindi.
"""


def build_langchain_extraction_chain(settings: Settings) -> Any:
    """Create a real LangChain prompt | structured-output LLM chain."""
    if not LANGCHAIN_LLM_AVAILABLE:
        raise RuntimeError("langchain-core / langchain-google-genai not installed.")
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", EXTRACTION_SYSTEM_PROMPT),
            (
                "human",
                "Booked appliance: {appliance_type}\n"
                "Booked slot: {current_slot}\n"
                "Customer DTMF choice: {call_status}\n"
                "Existing landmark: {existing_landmark}\n"
                "Customer message: {utterance}",
            ),
        ]
    )
    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key,
        temperature=0.0,
    ).with_structured_output(ExtractedVisitDetails)
    return prompt | llm


_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

_HINGLISH_MARKERS = (
    "nahi",
    "nhi",
    "hai",
    "mera",
    "meri",
    "paas",
    "samne",
    "peeche",
    "subah",
    "sham",
    "dopahar",
    "baje",
    "aa rahi",
    "aa raha",
    "kar",
    "mat",
    "dobara",
    "kitna",
    "kharcha",
    "ghar",
    "thanda",
    "jalne",
    "badboo",
)

_DND_PATTERNS = (
    "do not call",
    "don't call",
    "stop calling",
    "never call",
    "remove my number",
    "dobara call mat",
    "dobara phone mat",
    "call mat karna",
    "phone mat karna",
    "दोबारा फोन मत",
    "कॉल मत करना",
    "फ़ोन मत करना",
)

_EMERGENCY_PATTERNS = (
    "burning smell",
    "burnt smell",
    "smoke",
    "spark",
    "sparks",
    "short circuit",
    "fire",
    "electric shock",
    "current lag",
    "melted",
    "jalne ki badboo",
    "jalne ki smell",
    "burning",
    "जलने की बदबू",
    "धुआं",
    "चिंगारी",
    "करंट",
)

_UNAVAILABLE_PATTERNS = (
    "will not be home",
    "won't be home",
    "not be at home",
    "not at home",
    "not home",
    "won't be available",
    "not available",
    "out of town",
    "ghar par nahi",
    "ghar pe nahi",
    "nahi rahunga",
    "nahi rahungi",
    "घर पर नहीं",
    "नहीं रहूँगा",
    "नहीं रहूँगी",
)

_VAGUE_TIME_PATTERNS = (
    "after lunch",
    "maybe",
    "sometime",
    "around ",
    "anytime",
    "any time",
    "afternoonish",
    "eveningish",
    "dopahar ke baad",
    "shayad",
    "kabhi bhi",
    "दोपहर के बाद",
    "शायद",
    "कभी भी",
)

_FAQ_PATTERNS = (
    "how much",
    "cost",
    "price",
    "charge",
    "fee",
    "warranty",
    "kitna",
    "kharcha",
    "paisa",
    "कितना",
    "खर्च",
    "फीस",
    "चार्ज",
    "वारंटी",
)


def _detect_language(text: str) -> str:
    if _DEVANAGARI_RE.search(text):
        return "hi"
    lower = text.lower()
    if any(marker in lower for marker in _HINGLISH_MARKERS):
        return "hinglish"
    if text.strip():
        return "en"
    return "unknown"


def _extract_slot(text: str) -> tuple[str | None, str | None, bool, str | None]:
    """Return (normalized_slot, raw_time_expr, is_vague, clarification_reason)."""
    lower = text.lower()

    # Check explicit slots first
    slot_patterns: list[tuple[str, tuple[str, ...]]] = [
        (
            "09:00-11:00",
            (
                "09:00-11:00",
                "9:00-11:00",
                "9-11",
                "9 to 11",
                "9 se 11",
                "9 से 11",
                "morning 9",
                "subah 9",
                "सुबह 9",
            ),
        ),
        (
            "11:00-13:00",
            (
                "11:00-13:00",
                "11:00-1:00",
                "11-1",
                "11-13",
                "11 to 1",
                "11 se 1",
                "11 से 1",
            ),
        ),
        (
            "14:00-16:00",
            (
                "14:00-16:00",
                "2:00-4:00",
                "2-4",
                "14-16",
                "2 to 4",
                "2 se 4",
                "2 से 4",
                "14:00",
            ),
        ),
        (
            "16:00-18:00",
            (
                "16:00-18:00",
                "4:00-6:00",
                "4-6",
                "16-18",
                "4 to 6",
                "4 se 6",
                "4 से 6",
                "sham 4",
                "शाम 4",
            ),
        ),
    ]
    for slot_code, patterns in slot_patterns:
        for pat in patterns:
            if pat in lower:
                return slot_code, pat, False, None

    # Check vague time phrases
    for vague in _VAGUE_TIME_PATTERNS:
        if vague in lower:
            return (
                None,
                text.strip(),
                True,
                f"Ambiguous time expression ('{vague.strip()}') does not specify a 2-hour slot (14:00-16:00 vs 16:00-18:00).",
            )

    return None, None, False, None


def _extract_landmark(text: str, existing_landmark: str | None) -> str | None:
    patterns = [
        r"(?:near|opposite|opp\.?|behind|next to|beside)\s+([A-Za-z0-9\s\-\.\']{3,45}?)(?:,|\.|\band\b|\bmorning\b|\bevening\b|\b9\b|\b11\b|\b2\b|\b4\b|$)",
        r"([A-Za-z0-9\s\-\.\']{3,35}?)\s+(?:ke paas|ke samne|ke peeche)",
        r"([\u0900-\u097FA-Za-z0-9\s\-\.]{3,40}?)\s+(?:के पास|के सामने|के पीछे)",
    ]
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            raw_match = m.group(0).strip(" ,.")
            # Clean trailing slot text if attached
            raw_match = re.split(r"\b(?:morning|evening|subah|sham|\d{1,2}\s*(?:to|se|-)\s*\d{1,2})\b", raw_match, maxsplit=1, flags=re.IGNORECASE)[0].strip(" ,.")
            if len(raw_match) >= 3:
                return raw_match
    return existing_landmark


def _extract_appliance(text: str, default_appliance: str | None) -> str | None:
    lower = text.lower()
    mapping = [
        ("AC", (r"\bac\b", r"\bair\s*conditioner\b", "एसी")),
        ("Washing Machine", (r"\bwashing\s*machine\b", r"\bwasher\b", "वाशिंग मशीन", "वॉशिंग मशीन")),
        ("Refrigerator", (r"\bfridge\b", r"\brefrigerator\b", r"\bfreezer\b", "फ्रिज")),
        ("Microwave", (r"\bmicrowave\b", "ओवन", "माइक्रोवेव")),
        ("RO Purifier", (r"\bro\b", r"\bro\s*purifier\b", r"\bwater\s*purifier\b", "आरओ")),
    ]
    for label, kws in mapping:
        for kw in kws:
            if kw.startswith(r"\b"):
                if re.search(kw, lower):
                    return label
            elif kw in lower:
                return label
    return default_appliance


def _summarize_problem(text: str, default_issue: str | None) -> str | None:
    lower = text.lower()
    if any(p in lower for p in _EMERGENCY_PATTERNS):
        return "URGENT: Burning smell / possible electrical short-circuit hazard"
    if "स्पिन नहीं" in text or "spin" in lower:
        return "Washing machine spin cycle not working"
    if "dripping water" in lower or "leaking water" in lower or "पानी टपक" in text:
        return "Water leakage from indoor unit / pipe"
    if "cooling" in lower or "thanda nahi" in lower or "ठंडा नहीं" in text:
        return "Insufficient or no cooling"
    if "frost" in lower or "ice" in lower:
        return "Heavy freezer frost/ice buildup"
    if "drain" in lower:
        return "Drain blockage / water drainage problem"
    if any(p in lower for p in _UNAVAILABLE_PATTERNS) or any(p in lower for p in _DND_PATTERNS):
        return default_issue
    if "?" in text and len(text.split()) < 10:
        return default_issue
    return text.strip() or default_issue


def extract_details_deterministic(
    utterance: str,
    appliance_type: str | None = None,
    current_slot: str | None = None,
    call_status: str = "confirmed",
    existing_issue: str | None = None,
    existing_landmark: str | None = None,
) -> ExtractedVisitDetails:
    """Deterministic multilingual parser for offline tests & local simulation mode."""
    text = (utterance or "").strip()
    lower = text.lower()
    lang = _detect_language(text)
    detected_appliance = _extract_appliance(text, appliance_type)
    landmark = _extract_landmark(text, existing_landmark)
    slot, raw_time, is_vague, clar_reason = _extract_slot(text)

    # 1. DND takes highest compliance priority
    if any(pat in lower or pat in text for pat in _DND_PATTERNS):
        return ExtractedVisitDetails(
            language_detected=lang,  # type: ignore[arg-type]
            intent="dnd_opt_out",
            customer_available=False,
            appliance_type=detected_appliance,
            appliance_problem=existing_issue,
            address_landmark=landmark,
            preferred_time_slot=None,
            raw_time_expression=None,
            urgency="normal",
            needs_clarification=False,
            dnd_requested=True,
            confidence=0.99,
        )

    # 2. Emergency safety hazard check
    if any(pat in lower or pat in text for pat in _EMERGENCY_PATTERNS):
        return ExtractedVisitDetails(
            language_detected=lang,  # type: ignore[arg-type]
            intent="emergency",
            customer_available=True,
            appliance_type=detected_appliance,
            appliance_problem=_summarize_problem(text, existing_issue),
            address_landmark=landmark,
            preferred_time_slot=slot or (current_slot if call_status == "confirmed" else None),  # type: ignore[arg-type]
            raw_time_expression=raw_time,
            urgency="emergency",
            needs_clarification=False,
            dnd_requested=False,
            confidence=0.98,
        )

    # 3. Intent reversal / unavailability check (Case 3)
    if any(pat in lower or pat in text for pat in _UNAVAILABLE_PATTERNS):
        return ExtractedVisitDetails(
            language_detected=lang,  # type: ignore[arg-type]
            intent="cancel",
            customer_available=False,
            appliance_type=detected_appliance,
            appliance_problem=existing_issue,
            address_landmark=landmark,
            preferred_time_slot=None,
            raw_time_expression=None,
            urgency="normal",
            needs_clarification=False,
            dnd_requested=False,
            confidence=0.96,
        )

    # 4. FAQ / pricing question check (Case 7 & V03)
    has_faq = any(pat in lower or pat in text for pat in _FAQ_PATTERNS) or "?" in text
    faq_q = text if has_faq else None

    # 5. Vague time check (Case 4)
    if is_vague:
        return ExtractedVisitDetails(
            language_detected=lang,  # type: ignore[arg-type]
            intent="reschedule" if call_status == "reschedule_requested" else "unclear",
            customer_available=True,
            appliance_type=detected_appliance,
            appliance_problem=_summarize_problem(text, existing_issue),
            address_landmark=landmark,
            preferred_time_slot=None,
            raw_time_expression=raw_time,
            urgency="normal",
            needs_clarification=True,
            clarification_reason=clar_reason,
            has_faq_question=has_faq,
            faq_question=faq_q,
            dnd_requested=False,
            confidence=0.88,
        )

    # 6. Normal confirmation / reschedule
    if call_status == "reschedule_requested":
        intent = "reschedule"
        final_slot = slot
        needs_clar = slot is None
        clar_msg = "Reschedule requested without specifying one of the 4 valid time slots." if needs_clar else None
    else:
        intent = "question" if (has_faq and not slot and not landmark) else "confirm"
        final_slot = slot or current_slot
        needs_clar = False
        clar_msg = None

    return ExtractedVisitDetails(
        language_detected=lang,  # type: ignore[arg-type]
        intent=intent,  # type: ignore[arg-type]
        customer_available=True,
        appliance_type=detected_appliance,
        appliance_problem=_summarize_problem(text, existing_issue),
        address_landmark=landmark,
        preferred_time_slot=final_slot,  # type: ignore[arg-type]
        raw_time_expression=raw_time,
        urgency="normal",
        needs_clarification=needs_clar,
        clarification_reason=clar_msg,
        has_faq_question=has_faq,
        faq_question=faq_q,
        dnd_requested=False,
        confidence=0.93,
    )


def extract_visit_details(
    utterance: str,
    appliance_type: str | None = None,
    current_slot: str | None = None,
    call_status: str = "confirmed",
    existing_issue: str | None = None,
    existing_landmark: str | None = None,
    settings: Settings | None = None,
) -> ExtractedVisitDetails:
    """Extract structured JSON from customer text/speech using LangChain (live) or local parser."""
    settings = settings or Settings.from_env()
    if settings.agent_mode == "live" and LANGCHAIN_LLM_AVAILABLE and settings.google_api_key:
        try:
            chain = build_langchain_extraction_chain(settings)
            result = chain.invoke(
                {
                    "appliance_type": appliance_type or "Unknown",
                    "current_slot": current_slot or "Unknown",
                    "call_status": call_status,
                    "existing_landmark": existing_landmark or "None",
                    "utterance": utterance,
                }
            )
            if isinstance(result, ExtractedVisitDetails):
                return result
        except Exception:
            # Safe fallback keeps deterministic edge-case safety rules intact
            pass

    return extract_details_deterministic(
        utterance=utterance,
        appliance_type=appliance_type,
        current_slot=current_slot,
        call_status=call_status,
        existing_issue=existing_issue,
        existing_landmark=existing_landmark,
    )
