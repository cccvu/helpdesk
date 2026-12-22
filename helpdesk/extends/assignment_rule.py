from functools import partial

import frappe
from frappe import _
from frappe.cache_manager import get_doctype_map_key
from frappe.utils import escape_html, get_absolute_url

from helpdesk.utils import is_json_valid


def on_assignment_rule_trash(doc, event):
    validate_document_type(doc)
    if doc.document_type != "HD Ticket":
        return
    if not frappe.get_all(
        "Assignment Rule",
        filters={"document_type": "HD Ticket", "name": ["!=", doc.name]},
    ):
        frappe.throw(_("There should be at least 1 assignment rule for ticket"))


def pin_assignment_rules(doc, event):
    """Read the document's rule lists in this transaction for Frappe's apply and
    update_due_date, which run after this hook. Request-local only."""
    # The shared map is cleared only before commit, so a concurrent save can
    # re-cache a deleted rule there until the next clear (issue 452).
    doctype = doc.doctype
    due_date_field = f"due_date_rules_for_{doctype}"
    pinned = frappe.local.cache.setdefault(
        frappe.cache.make_key(get_doctype_map_key("Assignment Rule")), {}
    )
    pinned[doctype] = frappe.get_all(
        "Assignment Rule",
        filters={"document_type": doctype, "disabled": 0},
        order_by="priority desc",
        ignore_ddl=True,
    )
    pinned[due_date_field] = frappe.get_all(
        "Assignment Rule",
        filters={
            "due_date_based_on": ["is", "set"],
            "document_type": doctype,
            "disabled": 0,
        },
        ignore_ddl=True,
    )
    unpin = partial(unpin_assignment_rules, pinned, (doctype, due_date_field))
    frappe.db.after_commit.add(unpin)
    frappe.db.after_rollback.add(unpin)


def unpin_assignment_rules(pinned: dict, fields: tuple):
    for field in fields:
        pinned.pop(field, None)


def on_assignment_rule_before_rename(doc, event, old, new, merge=False):
    """A rename skips validate, and a merge points every link to `old` (a
    team's, for one) at `new`: only System Managers rename or merge rules for
    other documents."""
    if "System Manager" in frappe.get_roles():
        return
    document_types = {doc.document_type}
    if merge:
        document_types.add(frappe.db.get_value("Assignment Rule", new, "document_type"))
    if document_types != {"HD Ticket"}:
        frappe.throw(
            _(
                "Only a System Manager can set up assignment rules for documents other than tickets"
            ),
            frappe.PermissionError,
        )


def on_assignment_rule_validate(doc, event):
    validate_document_type(doc)

    if doc.assign_condition_json and not is_json_valid(doc.assign_condition_json):
        frappe.throw(
            _("The Assign Condition JSON '{0}' is invalid: </br> {1}").format(
                escape_html(doc.assign_condition_json),
                "Condition format should be like this e.g [['status','==','open']], it's recommended to use portal view to create conditions.",
            )
        )

    if doc.unassign_condition_json and not is_json_valid(doc.unassign_condition_json):
        frappe.throw(
            _("The Unassign Condition JSON '{0}' is invalid: </br> {1}").format(
                escape_html(doc.unassign_condition_json),
                "Condition format should be like this e.g [['status','==','open']], it's recommended to use portal view to create conditions.",
            )
        )

    validate_users(doc)


def validate_document_type(doc):
    """Only System Managers set up rules for documents other than tickets, or
    change such a rule. A rule assigns and shares the documents it matches and
    renders their fields into the assignment."""
    if "System Manager" in frappe.get_roles():
        return

    document_types = {doc.document_type}
    if not doc.is_new():
        before = doc.get_doc_before_save()
        document_types.add(
            before.document_type
            if before
            else frappe.db.get_value("Assignment Rule", doc.name, "document_type")
        )

    if document_types != {"HD Ticket"}:
        frappe.throw(
            _(
                "Only a System Manager can set up assignment rules for documents other than tickets"
            ),
            frappe.PermissionError,
        )


def validate_users(doc):
    """
    When AR's users or weighted_users change, show a message if the AR is linked to a team and the user is not part of the team.
    """
    if doc.document_type != "HD Ticket" or doc.disabled:
        return
    team_name = frappe.db.get_value("HD Team", {"assignment_rule": doc.name}, "name")
    if not team_name:
        return

    team_agents = frappe.get_all(
        "HD Team Member", filters={"parent": team_name}, pluck="user"
    )

    msg = _(
        "This Assignment Rule is linked to the Team {0}.</br> User {1} is added in the Assignment Rule but not in the linked Team. Please add the user in the {2} to ensure proper team structure."
    )
    team_link = (
        f'<a href="{escape_html(get_absolute_url("HD Team", team_name))}">'
        f"<b>{escape_html(team_name)}</b></a>"
    )

    if doc.rule == "Weighted Distribution":
        users = [u.user for u in doc.weighted_users if u.user]
    elif doc.rule == "Round Robin" or doc.rule == "Load Balancing":
        users = [u.user for u in doc.users]
    else:
        return

    for user in users:
        if user not in team_agents:
            frappe.msgprint(
                msg.format(team_link, f"<u>{escape_html(user)}</u>", team_link)
            )
