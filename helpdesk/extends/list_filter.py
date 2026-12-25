"""Saved list filters kept to their owner.

Frappe gives Desk User, so every System User, create, write and delete on
every List Filter, and List Filter has no owner rule of its own: anyone could
add a global filter (no for_user) to everyone's list sidebar, or change or
remove another user's; only the list sidebar keeps global filters to System
Managers. A user who is not a System Manager may now insert, save, rename or
delete only a filter whose for_user is themselves, as stored and as saved.

Drop this once Frappe keeps List Filter to its for_user.
"""

import frappe
from frappe import _


def check_list_filter(doc, method=None, *args, **kwargs):
    """List Filter before_validate, before_rename and on_trash."""
    if _setting_up() or "System Manager" in frappe.get_roles():
        return
    user = frappe.session.user
    if doc.for_user != user:
        _refuse()
    if not doc.is_new():
        stored = frappe.db.get_value(
            "List Filter", doc.name, ["name", "for_user"], as_dict=True
        )
        if stored and stored.for_user != user:
            _refuse()


def _setting_up():
    flags = frappe.flags
    return bool(
        flags.in_install
        or flags.in_uninstall
        or flags.in_migrate
        or flags.in_patch
        or flags.in_fixtures
    )


def _refuse():
    frappe.throw(
        _("Only a System Manager can change a global or another user's list filter"),
        frappe.PermissionError,
    )
