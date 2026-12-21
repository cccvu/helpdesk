import frappe
from frappe import _
from frappe.model.rename_doc import rename_doc


def sync_agent_name(doc, method=None):
    """Keep an agent's HD Agent name equal to their full name.

    Pickers, mentions and the agent list show HD Agent.agent_name, so a rename on
    the Profile page or in /app/user must reach it. HD Agent's own before_save
    handles the other direction.
    """
    agent_name = frappe.db.get_value("HD Agent", doc.name, "agent_name")
    if agent_name is not None and agent_name != doc.full_name:
        frappe.db.set_value(
            "HD Agent", doc.name, "agent_name", doc.full_name, update_modified=False
        )


def rename_agent(doc, method=None, old=None, new=None, merge=False):
    """Rename a user's HD Agent along with the user.

    An agent is looked up by its user's name, so a row left under the old email
    stops being an agent. A row already named after the new email is merged
    into only when it belongs to that user; otherwise its records would move
    to the wrong account.
    """
    if not frappe.db.exists("HD Agent", old):
        return

    target_user = frappe.db.get_value("HD Agent", new, "user")
    if target_user and target_user != new:
        frappe.throw(
            _(
                "An HD Agent named {0} belongs to another user; rename that agent to its user first."
            ).format(new)
        )

    rename_doc(
        "HD Agent",
        old,
        new,
        merge=bool(target_user),
        ignore_permissions=True,
        show_alert=False,
    )
