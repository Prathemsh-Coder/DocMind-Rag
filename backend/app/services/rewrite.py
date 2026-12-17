"""Resolve a follow-up for search without changing the user's generation prompt."""
import re

from app.schemas import ChatMessage
from app.services.llm import retrieval_plan

_REFERENCE = re.compile(
    r"\b(?:it|its|they|them|their|he|she|his|her|those|these|former|latter|"
    r"(?:this|that|the same|the) (?:project|company|person|document|policy|one))\b"
    r"|^(?:and\b|what about\b|how about\b|how much more\b)", re.I,
)
_INSTRUCTION = """Resolve the ambiguous reference in the current question from recent conversation.
Return {"subject":"exact name or topic copied verbatim from the history"}.
Choose only the referent, not an answer, citation or full sentence. If ambiguous or self-contained,
return {"subject":null}. Do not assume entities not mentioned in the history."""


async def retrieval_question(question: str, history: list[ChatMessage]) -> str:
    if not history:
        return question
    match = _REFERENCE.search(question)
    if not match or match.group() == "IT":
        return question

    recent = [{"role": msg.role, "text": msg.content[:500]} for msg in history[-6:]]
    plan = await retrieval_plan(_INSTRUCTION, {"history": recent, "question": question})
    subject = plan.get("subject") if plan else None
    if not isinstance(subject, str) or not 1 <= len(subject.strip()) <= 120:
        return question
    subject = subject.strip()
    if not any(subject.casefold() in msg["text"].casefold() for msg in recent):
        return question
    if subject.casefold() in question.casefold():
        return question
    ref = match.group().lower()
    if ref in {"and", "what about", "how about", "how much more"}:
        return f"{question} (about {subject})"
    if ref in {"its", "their", "his", "her"}:
        subject += "'s"
    return question[:match.start()] + subject + question[match.end():]
