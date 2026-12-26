"""The ticket reader rule.

A ticket reader is a user who is not an agent and holds one of HD Settings'
ticket reader roles: it reads the tickets an agent would and changes nothing.
Every check of the rule lives here; HD Ticket, the File override and the
ToDo, Comment and File hooks call into it.
"""

import frappe
from frappe import _
from frappe.permissions import AUTOMATIC_ROLES

from helpdesk.utils import is_agent

# What a ticket reader may do with a ticket.
READER_PTYPES = frozenset({"read", "select"})


def get_ticket_reader_roles() -> set[str]:
    """HD Settings' ticket reader roles, one per line. A role every user holds
    (All, Guest, Desk User) is ignored: it would make everyone a reader."""
    value = frappe.db.get_single_value("HD Settings", "ticket_reader_roles") or ""
    roles = {line.strip() for line in value.splitlines()}
    return roles - {""} - set(AUTOMATIC_ROLES)


def is_ticket_reader(user: str | None = None) -> bool:
    """Whether `user` is not an agent and holds one of the ticket reader roles.

    A reader reads every ticket an agent would (with the DocPerms that let its
    role read HD Ticket) and nothing else: no change, creation, deletion,
    share, email, print or export of a ticket, and no reply, assignment or
    comment on one. Of a ticket's files it reads only its emails'. Notes and
    activity follow their own role permissions."""
    user = user or frappe.session.user
    roles = get_ticket_reader_roles()
    if not roles or not roles.intersection(frappe.get_roles(user)):
        return False
    return not is_agent(user)


def refuse_ticket_readers():
    """Refuse a ticket reader a method that acts on a ticket it may only read:
    Frappe runs a document's whitelisted methods for anyone who may read it."""
    if is_ticket_reader():
        frappe.throw(_("Not permitted"), frappe.PermissionError)


def refuse_ticket_reader_activity(doc, method=None):
    """A ToDo (an assignment) or Comment on a ticket or one of its emails, by a
    ticket reader. Frappe lets anyone who may read a document assign it,
    unassign it and comment on it (frappe.desk.form.assign_to,
    frappe.desk.form.utils.add_comment)."""
    reference = doc.reference_type if doc.doctype == "ToDo" else doc.reference_doctype
    if reference in ("HD Ticket", "Communication"):
        refuse_ticket_readers()


def ticket_reader_file_permission(doc, ptype=None, user=None, debug=False):
    """A ticket reader reads only files attached to a Communication (a ticket's
    emails): Frappe lets anyone who may read a document read its files, and a
    ticket's own files include its notes' attachments. Undecided otherwise."""
    if doc.attached_to_doctype != "Communication" and is_ticket_reader(user):
        return False
    return None
