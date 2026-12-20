"""Classify a message before the main loop runs. See SPEC-10."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from support_agent.llm.base import LLMClient
from support_agent.prompts import Prompt

Route = Literal["academic", "admin", "escalate", "clarify"]
ROUTES: tuple[str, ...] = ("academic", "admin", "escalate", "clarify")
MIN_CONFIDENCE = 0.6

# The tools the main agent may use for each route.
ROUTE_TOOLS: dict[str, tuple[str, ...]] = {
    "academic": (
        "search_policy", "get_student_profile", "check_timetable", "check_lab_records",
        "check_exam_eligibility", "create_ticket",
    ),
    "admin": (
        "search_policy", "get_student_profile", "check_fee_status", "list_my_tickets",
        "create_ticket", "request_leave", "request_bonafide_certificate",
    ),
}

CLARIFY_REPLY = (
    "I can help with exams, attendance, lab records, fees, certificates, leave and "
    "support tickets. Could you tell me a little more about what you need?"
)
ESCALATION_REPLY = (
    "This needs a member of staff, so I've passed your request to a human advisor "
    "(reference {escalation_id}). They will contact you within one working day."
)


@dataclass
class RouteDecision:
    route: Route
    confidence: float
    reason: str
    attempts: int = 1


class Router:
    def __init__(self, llm: LLMClient, prompt: Prompt) -> None:
        self.llm = llm
        self.prompt = prompt

    def route(self, user_text: str) -> RouteDecision:
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_text}]
        response = self.llm.complete(self.prompt.template, messages, [])
        raw = response.text or ""
        decision, error = _parse_and_validate(raw, attempts=1)
        if decision is not None:
            return decision

        repair_messages: list[dict[str, Any]] = [
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": (
                    f"Your reply was invalid: {error}. "
                    'Reply with one JSON object: {"route": "<academic|admin|escalate|clarify>", '
                    '"confidence": <number from 0 to 1>, "reason": "<one short sentence>"}.'
                ),
            },
        ]
        repair_response = self.llm.complete(self.prompt.template, repair_messages, [])
        decision, _ = _parse_and_validate(repair_response.text or "", attempts=2)
        if decision is not None:
            return decision
        return RouteDecision(
            route="clarify",
            confidence=0.0,
            reason="Could not classify message.",
            attempts=2,
        )


def _extract_json(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _parse_and_validate(text: str, *, attempts: int) -> tuple[RouteDecision | None, str | None]:
    data = _extract_json(text)
    if data is None:
        return None, "expected a JSON object"

    route = data.get("route")
    if not isinstance(route, str) or route not in ROUTES:
        return None, f"route must be one of {', '.join(ROUTES)}"

    confidence = data.get("confidence")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not (0.0 <= float(confidence) <= 1.0)
    ):
        return None, "confidence must be a number between 0 and 1"

    reason = data.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        return None, "reason must be a non-empty string"

    final_route: Route = "clarify" if float(confidence) < MIN_CONFIDENCE else route  # type: ignore[assignment]
    return (
        RouteDecision(
            route=final_route,
            confidence=float(confidence),
            reason=reason.strip(),
            attempts=attempts,
        ),
        None,
    )
