"""Safe execution boundary. This release intentionally supports approval recording only.
No shell, Kubernetes, deployment or database action is executed automatically.
"""


def approve_action(plan, action_id, approved):
    action = next((a for a in plan.get("actions", []) if a["id"] == action_id), None)
    if action is None:
        raise KeyError("unknown recovery action")
    action["approved"] = bool(approved)
    action["status"] = "approved_for_manual_execution" if approved else "rejected"
    plan["status"] = "reviewed"
    return plan


def execute_action(*_args, **_kwargs):
    raise RuntimeError("Automated remediation is disabled. MicroRCA currently records approval and provides manual instructions only.")
