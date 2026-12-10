"""Validate and normalize structured LLM investigation output."""
import json
import re

REQUIRED = ("problem_summary", "root_cause_assessment", "evidence", "hypotheses", "propagation", "recovery_plan", "prevention", "verification", "confidence")


def parse_and_validate(text, allowed_services=()):
    try:
        data = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        cleaned = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", str(text), flags=re.IGNORECASE)
        try:
            data = json.loads(cleaned)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("The LLM did not return valid JSON. Retry the investigation.") from exc
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        raise ValueError("LLM response is missing required fields: " + ", ".join(missing))
    if not isinstance(data["recovery_plan"], list) or not isinstance(data["evidence"], list):
        raise ValueError("LLM response has invalid evidence or recovery_plan structure")
    if not isinstance(data["hypotheses"], list) or not isinstance(data["prevention"], list) or not isinstance(data["verification"], list):
        raise ValueError("LLM response has invalid hypotheses, prevention or verification structure")
    if not isinstance(data["root_cause_assessment"], dict) or not isinstance(data["propagation"], dict):
        raise ValueError("LLM response has invalid root-cause or propagation structure")
    allowed = set(allowed_services)
    root_service = data["root_cause_assessment"].get("service")
    if root_service and allowed and root_service not in allowed:
        data["root_cause_assessment"]["service"] = None
        data["root_cause_assessment"]["status"] = "insufficient_evidence"
        data["root_cause_assessment"]["reasoning"] = "The model named a service not present in the incident; root cause remains unconfirmed."
    path = data["propagation"].get("path", [])
    if allowed and isinstance(path, list):
        data["propagation"]["path"] = [service for service in path if service in allowed]
    for item in data["recovery_plan"]:
        if not isinstance(item, dict):
            raise ValueError("Each recovery action must be an object")
        item.setdefault("title", "Investigate")
        item.setdefault("action", "")
        item.setdefault("why", "")
        item.setdefault("risk", "medium")
        item.setdefault("requires_approval", True)
        item["status"] = "proposed"
        target = item.get("service")
        if target and allowed and target not in allowed:
            item["service"] = None
            item["validation_note"] = "LLM named a service outside the incident; verify manually."
    data["confidence"] = str(data["confidence"])[:100]
    data["approval_required"] = True
    data["execution_enabled"] = False
    return data
