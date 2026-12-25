import frappe

from helpdesk.utils import is_system_manager


@frappe.whitelist()
def get_assignment_rules_list():
    if not frappe.has_permission("Assignment Rule", "read"):
        frappe.throw(
            frappe._("You do not have permission to access Assignment Rules"),
            frappe.PermissionError,
        )

    # Rules for other documents are System Managers' to manage
    filters = {} if is_system_manager() else {"document_type": "HD Ticket"}
    assignment_rules = frappe.get_list(
        "Assignment Rule",
        fields=["name", "description", "disabled", "priority"],
        filters=filters,
        order_by="modified desc",
    )

    parents_with_users = set(
        frappe.get_all(
            "Assignment Rule User",
            filters={"parent": ["in", [r.name for r in assignment_rules]]},
            pluck="parent",
        )
    )

    for rule in assignment_rules:
        rule["users_exists"] = rule.name in parents_with_users

    return assignment_rules
