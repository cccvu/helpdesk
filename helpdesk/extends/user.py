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
        # modified moves so an HD Agent form opened before the rename can't save over it
        frappe.db.set_value("HD Agent", doc.name, "agent_name", doc.full_name)


def rename_agent(doc, method=None, old=None, new=None, merge=False):
    """Rename a user's HD Agent along with the user.

    An agent is looked up by its user's name, so a row left under the old email
    stops being an agent. A row already named after the new email is merged
    into only when it belongs to that user; otherwise its records would move
    to the wrong account.
    """
    # Frappe has already pointed the row's user at the new name; a stale row
    # named after the old email that belongs to someone else stays as it is
    if frappe.db.get_value("HD Agent", old, "user") != new:
        return

    # names compare case- and accent-insensitively, so a case-only rename
    # finds the agent's own row; Frappe renames that in place, as for the User
    target = frappe.db.get_value("HD Agent", new, ["name", "user"], as_dict=True)
    if target and target.name != new:
        target = None
    if target and target.user != new:
        frappe.throw(
            _(
                "An HD Agent named {0} belongs to another user; rename that agent to its user first."
            ).format(new)
        )

    rename_doc(
        "HD Agent",
        old,
        new,
        merge=bool(target),
        ignore_permissions=True,
        show_alert=False,
    )
    if merge and not target:
        # a merged-away user's roles are deleted with it, and an agent needs
        # the Agent role to read anything
        frappe.get_doc("User", new).add_roles("Agent")
