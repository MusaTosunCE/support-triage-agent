"""Support ticket classification, SLA calculation, queue routing, and LLM fallback."""

from __future__ import annotations

from typing import Any, Callable

ALLOWED_CATEGORIES = (
    "outage_incident",
    "security_access",
    "billing_dispute",
    "integration_bug",
    "how_to_question",
)
ALLOWED_PRIORITIES = ("P1", "P2", "P3", "P4")

_QUEUE_MAP = {
    "outage_incident": "sre-oncall",
    "security_access": "security-ops",
    "billing_dispute": "finance-billing",
    "integration_bug": "api-support-tier2",
    "how_to_question": "developer-success",
}

_SLA_MINUTES_MAP = {
    "P1": 15,
    "P2": 60,
    "P3": 240,
    "P4": 1440,
}

_FIRST_RESPONSE_MAP = {
    "outage_incident": (
        "We have escalated this production incident to our on-call engineering team (15-min SLA). "
        "Please share any failing request IDs while we investigate."
    ),
    "security_access": (
        "Your security and access request is routed to Security Ops with priority review. "
        "Do not send raw credentials; share only key prefixes or timestamps."
    ),
    "billing_dispute": (
        "Our billing team is auditing the referenced invoice and transaction logs. "
        "We will confirm reconciliation or refund status shortly."
    ),
    "integration_bug": (
        "API Support is reviewing the integration error and rate-limit behavior. "
        "Please attach the endpoint path and sample response headers."
    ),
    "how_to_question": (
        "Developer Success has received your question and will share a verified code snippet shortly."
    ),
}


def _rule_based_classify(ticket: dict[str, Any]) -> dict[str, Any]:
    """Deterministic keyword & plan-tier classifier used natively and as LLM fallback."""
    subject = str(ticket.get("subject") or "")
    body = str(ticket.get("body") or "")
    plan_tier = str(ticket.get("plan_tier") or "starter").strip().lower()
    text = f"{subject} {body}".lower()

    reasons: list[str] = []

    if any(kw in text for kw in ("outage", "down", "500", "production api", "critical")):
        category = "outage_incident"
        priority = "P1"
        reasons.append("matched_outage_keywords")
    elif any(kw in text for kw in ("security", "sso", "saml", "unauthorized", "token rotation", "breach")):
        category = "security_access"
        priority = "P2"
        reasons.append("matched_security_keywords")
    elif any(kw in text for kw in ("duplicate invoice", "billed twice", "refund", "charge", "invoice")) and "api" not in text:
        category = "billing_dispute"
        priority = "P2"
        reasons.append("matched_billing_keywords")
    elif any(kw in text for kw in ("429", "timeout", "bug", "error", "failing", "sync")):
        category = "integration_bug"
        priority = "P2" if plan_tier == "enterprise" else "P3"
        reasons.append("matched_integration_bug_keywords")
    else:
        category = "how_to_question"
        priority = "P3" if plan_tier in {"enterprise", "pro"} else "P4"
        reasons.append("default_how_to_classification")

    if plan_tier == "enterprise" and priority == "P3":
        priority = "P2"
        reasons.append("enterprise_sla_boost")

    return {
        "category": category,
        "priority": priority,
        "sla_minutes": _SLA_MINUTES_MAP[priority],
        "assigned_queue": _QUEUE_MAP[category],
        "escalate_immediately": priority == "P1",
        "confidence": 0.91,
        "triage_reasons": reasons,
        "suggested_first_response": _FIRST_RESPONSE_MAP[category],
        "decision_source": "deterministic_rules",
    }


def classify_ticket(
    ticket: dict[str, Any],
    *,
    llm_classifier: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Classify a ticket using an optional LLM classifier with deterministic fallback."""
    if llm_classifier is not None:
        try:
            candidate = llm_classifier(ticket)
            category = candidate.get("category")
            priority = candidate.get("priority")
            if category in ALLOWED_CATEGORIES and priority in ALLOWED_PRIORITIES:
                return {
                    "category": category,
                    "priority": priority,
                    "sla_minutes": int(candidate.get("sla_minutes", _SLA_MINUTES_MAP[priority])),
                    "assigned_queue": str(candidate.get("assigned_queue") or _QUEUE_MAP[category]),
                    "escalate_immediately": bool(candidate.get("escalate_immediately", priority == "P1")),
                    "confidence": float(candidate.get("confidence", 0.85)),
                    "triage_reasons": list(candidate.get("triage_reasons") or ["llm_classified"]),
                    "suggested_first_response": str(
                        candidate.get("suggested_first_response") or _FIRST_RESPONSE_MAP[category]
                    ),
                    "decision_source": "llm_classifier",
                }
        except Exception:
            pass

    return _rule_based_classify(ticket)
