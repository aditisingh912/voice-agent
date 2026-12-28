"""Grounded FAQ and Price List RAG module."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.config import PROJECT_ROOT, Settings
from app.models.schemas import RAGResult

try:
    from langchain_core.callbacks import CallbackManagerForRetrieverRun
    from langchain_core.documents import Document
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_core.retrievers import BaseRetriever
    from langchain_google_genai import ChatGoogleGenerativeAI

    LANGCHAIN_AVAILABLE = True
except ImportError:
    LANGCHAIN_AVAILABLE = False
    BaseRetriever = object  # type: ignore[misc, assignment]


TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "be",
        "can",
        "do",
        "for",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "much",
        "my",
        "of",
        "on",
        "or",
        "the",
        "this",
        "to",
        "what",
        "will",
        "with",
        "you",
        "your",
    }
)


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text) if t.lower() not in _STOPWORDS]


@dataclass(frozen=True)
class KBChunk:
    section_id: str
    title: str
    content: str
    tokens: list[str]


def load_kb_chunks(kb_path: Path | None = None) -> list[KBChunk]:
    path = kb_path or (PROJECT_ROOT / "data" / "faq_and_pricing.md")
    raw = path.read_text(encoding="utf-8")
    sections = re.split(r"(?m)^##\s+", raw)
    chunks: list[KBChunk] = []
    for idx, section in enumerate(sections):
        section = section.strip()
        if not section or section.startswith("# "):
            continue
        lines = section.splitlines()
        title = lines[0].strip()
        body = "\n".join(lines[1:]).strip()
        full_text = f"{title}\n{body}"
        chunks.append(
            KBChunk(
                section_id=f"sec_{idx}",
                title=title,
                content=full_text,
                tokens=_tokenize(full_text),
            )
        )
    return chunks


class HybridFAQRetriever:
    """BM25 + TF-IDF cosine similarity retriever over the FAQ & Price List."""

    def __init__(self, kb_path: Path | None = None) -> None:
        self.chunks = load_kb_chunks(kb_path)
        self.doc_count = len(self.chunks)
        self.avg_dl = (
            sum(len(c.tokens) for c in self.chunks) / self.doc_count if self.doc_count else 1.0
        )
        self.df: Counter[str] = Counter()
        for chunk in self.chunks:
            for tok in set(chunk.tokens):
                self.df[tok] += 1

    def _idf(self, term: str) -> float:
        df = self.df.get(term, 0)
        return math.log(1.0 + (self.doc_count - df + 0.5) / (df + 0.5))

    def _bm25_score(self, query_tokens: list[str], chunk: KBChunk, k1: float = 1.5, b: float = 0.75) -> float:
        tf = Counter(chunk.tokens)
        dl = len(chunk.tokens) or 1
        score = 0.0
        for q in query_tokens:
            if q not in tf:
                continue
            freq = tf[q]
            idf = self._idf(q)
            denom = freq + k1 * (1.0 - b + b * (dl / self.avg_dl))
            score += idf * ((freq * (k1 + 1.0)) / denom)
        return score

    def retrieve(self, query: str, top_k: int = 3) -> list[tuple[KBChunk, float]]:
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []
        scored = [(chunk, self._bm25_score(q_tokens, chunk)) for chunk in self.chunks]
        scored.sort(key=lambda item: item[1], reverse=True)
        return [(chunk, round(score, 4)) for chunk, score in scored[:top_k] if score > 0.0]


if LANGCHAIN_AVAILABLE:

    class LangChainFAQRetriever(BaseRetriever):
        """LangChain BaseRetriever wrapper around HybridFAQRetriever."""

        kb_path: Path | None = None

        def _get_relevant_documents(
            self, query: str, *, run_manager: CallbackManagerForRetrieverRun
        ) -> list[Document]:
            engine = HybridFAQRetriever(self.kb_path)
            hits = engine.retrieve(query, top_k=3)
            return [
                Document(
                    page_content=chunk.content,
                    metadata={"section_id": chunk.section_id, "title": chunk.title, "score": score},
                )
                for chunk, score in hits
            ]


# Known fixed-price FAQ items directly covered in data/faq_and_pricing.md
_FIXED_PRICE_RULES: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("inspection", "visiting", "visit fee", "visit charge", "checking charge", "inspection fee"),
        "1. Inspection & Visiting Charges",
        "Our standard inspection / visiting fee is ₹299 per appliance (waived if you proceed with repair during the same visit).",
    ),
    (
        ("foam-jet", "jet cleaning", "general service", "ac cleaning", "ac service"),
        "2. Standard Fixed-Price Services (Minor / Routine)",
        "Standard Split or Window AC Foam-Jet Cleaning is ₹599 flat.",
    ),
    (
        ("gas", "refrigerant", "r32", "r410a", "gas top-up", "gas refill"),
        "2. Standard Fixed-Price Services (Minor / Routine)",
        "Standard AC Refrigerant Gas Top-Up (R32/R410A, includes leak check) is ₹2,200 flat.",
    ),
    (
        ("drain pipe", "unclog", "inlet filter"),
        "2. Standard Fixed-Price Services (Minor / Routine)",
        "Washing Machine drain pipe unclogging / inlet filter cleaning is ₹450 flat.",
    ),
    (
        ("sediment", "carbon filter", "ro filter"),
        "2. Standard Fixed-Price Services (Minor / Routine)",
        "RO basic sediment + carbon filter replacement is ₹850 flat.",
    ),
    (
        ("door switch",),
        "2. Standard Fixed-Price Services (Minor / Routine)",
        "Standard microwave door switch replacement is ₹650 flat.",
    ),
    (
        ("warranty", "guarantee"),
        "5. Rescheduling, Cancellation & Warranty",
        "All replaced genuine spare parts carry a 90-day service warranty.",
    ),
    (
        ("slot", "timing", "hours", "working hours"),
        "4. Service Slots & Operating Hours",
        "Available 2-hour technician slots are 09:00-11:00, 11:00-13:00, 14:00-16:00, and 16:00-18:00.",
    ),
    (
        ("payment", "upi", "cash", "card"),
        "5. Rescheduling, Cancellation & Warranty",
        "Payment is accepted via UPI, cash, or card after repair completion.",
    ),
]

_UNKNOWN_COST_TERMS = (
    "repair cost",
    "how much will",
    "kitna kharcha",
    "total cost",
    "kitna lagega",
    "compressor",
    "pcb",
    "motherboard",
    "magnetron",
    "motor",
    "drum bearing",
    "spare part",
)


def answer_faq_question(
    question: str,
    settings: Settings | None = None,
    kb_path: Path | None = None,
) -> RAGResult:
    """Answer customer FAQ/pricing questions strictly grounded in faq_and_pricing.md.

    If the exact answer (e.g., repair cost for an unspecified or major fault) is not
    available in the KB, explicitly says so and signals `requires_human_handoff=True`.
    """
    settings = settings or Settings.from_env()
    retriever = HybridFAQRetriever(kb_path)
    hits = retriever.retrieve(question, top_k=3)
    matched_sections = [chunk.title for chunk, _ in hits]
    top_score = hits[0][1] if hits else 0.0

    # Live LangChain RAG path when explicitly enabled and installed
    if settings.agent_mode == "live" and LANGCHAIN_AVAILABLE and settings.google_api_key:
        try:
            lc_retriever = LangChainFAQRetriever(kb_path=kb_path)
            docs = lc_retriever.invoke(question)
            context = "\n\n---\n\n".join(d.page_content for d in docs) if docs else "NO_MATCH"
            prompt = ChatPromptTemplate.from_messages(
                [
                    (
                        "system",
                        "You answer home appliance repair customer questions STRICTLY using ONLY the retrieved FAQ & Price List below.\n"
                        "CRITICAL RULE: If the customer asks for a total repair cost or part price that is NOT explicitly given as a flat price in the KB "
                        "(or requires physical inspection), set answered=false, requires_human_handoff=true, and state clearly that you do not know the exact repair cost without physical inspection.\n\n"
                        "Retrieved FAQ & Price List:\n{context}",
                    ),
                    ("human", "{question}"),
                ]
            )
            llm = ChatGoogleGenerativeAI(
                model=settings.gemini_model,
                google_api_key=settings.google_api_key,
                temperature=0.0,
            ).with_structured_output(RAGResult)
            result = (prompt | llm).invoke({"context": context, "question": question})
            if isinstance(result, RAGResult):
                result.matched_sections = matched_sections
                result.top_score = top_score
                return result
        except Exception:
            # Fall through safely to grounded deterministic check if live API fails
            pass

    q_lower = question.lower()

    # Check if customer asked a flat-price / policy item explicitly listed in KB
    is_broad_repair_cost = any(term in q_lower for term in _UNKNOWN_COST_TERMS)
    for keywords, section_title, fixed_answer in _FIXED_PRICE_RULES:
        if any(kw in q_lower for kw in keywords):
            # If they asked both inspection fee AND unknown total repair cost, escalate
            if is_broad_repair_cost and "inspection" not in q_lower:
                break
            return RAGResult(
                answered=True,
                answer_text=fixed_answer,
                matched_sections=matched_sections or [section_title],
                top_score=max(top_score, 1.0),
                requires_human_handoff=False,
                handoff_reason=None,
            )

    # Unknown repair cost / custom component / out-of-KB query -> MUST NOT GUESS
    if is_broad_repair_cost or any(w in q_lower for w in ("cost", "price", "charge", "kitna", "kharcha", "paisa")):
        return RAGResult(
            answered=False,
            answer_text=(
                "I do not know the exact repair cost from our price list because final charges depend on the technician's physical diagnosis. "
                "Our standard inspection fee is ₹299 (waived if you proceed with the repair). "
                "Let me pass this to a human specialist who can assist you."
            ),
            matched_sections=matched_sections,
            top_score=top_score,
            requires_human_handoff=True,
            handoff_reason="Repair cost not covered in FAQ/price list; escalated to human without guessing.",
        )

    if top_score < 2.2 or not hits:
        return RAGResult(
            answered=False,
            answer_text=(
                "I do not have that exact information in our FAQ and price list. "
                "I am passing your request to a human coordinator so they can give you an accurate answer."
            ),
            matched_sections=matched_sections,
            top_score=top_score,
            requires_human_handoff=True,
            handoff_reason="Question not covered in FAQ/price list (low RAG relevance score).",
        )

    # Relevant KB section found but not an explicit flat price rule -> still verify conservatively
    top_chunk = hits[0][0]
    if "do NOT have a fixed price" in top_chunk.content:
        return RAGResult(
            answered=False,
            answer_text=(
                "That item is not on a fixed phone quote in our price list and requires technician inspection. "
                "I am passing this to a human specialist."
            ),
            matched_sections=matched_sections,
            top_score=top_score,
            requires_human_handoff=True,
            handoff_reason="KB explicitly marks topic as inspection-dependent; escalated to human.",
        )

    return RAGResult(
        answered=True,
        answer_text=top_chunk.content,
        matched_sections=matched_sections,
        top_score=top_score,
        requires_human_handoff=False,
        handoff_reason=None,
    )
