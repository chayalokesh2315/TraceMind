"""Turn an LLM investigation into an approval-gated plan."""


def create_plan(investigation):
    actions = []
    for index, action in enumerate(investigation.get("recovery_plan", []), 1):
        actions.append({"id": f"action-{index}", **action, "status": "proposed", "approved": False})
    return {"incident_id": investigation.get("incident_id"), "status": "awaiting_review",
            "approval_required": True, "execution_enabled": False, "actions": actions,
            "verification": investigation.get("verification", [])}
