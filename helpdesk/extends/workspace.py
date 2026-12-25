import frappe
from frappe import _
from frappe.desk.doctype.workspace.workspace import is_workspace_manager
from frappe.utils import cint, escape_html

ROW_PARENT = ("parenttype", "parent", "parentfield")


def check_workspace_write(doc, method=None):
    """Let only Workspace Managers write a public Workspace or another user's
    private one, whichever path inserts, saves, renames or deletes it.

    Frappe gives Desk User, so every System User, create, write and delete on
    every Workspace. Its validate refuses a public page and another user's
    private one, but not a private page with no for_user; its owner check is
    off during a data import and its public-page check under tests. Everyone
    else may now insert, save, rename or delete only a private Workspace whose
    for_user is themselves, before and after the change. The sidebar's methods
    (new_page, update_page, hide_page, delete_page) already keep to that, and
    save with ignore_permissions, which this check deliberately ignores. One
    edge they don't: update_page also saves every private page whose parent
    has the edited page's title, other users' included, and is then refused
    whole. Child rows written on their own are checked by check_workspace_row.

    Drop this once Frappe applies its owner and public checks on every path.
    """
    if not _checked():
        return
    if not doc.is_new():
        stored = frappe.db.get_value(
            "Workspace", doc.name, ["public", "for_user"], as_dict=True
        )
        if stored and not _own_private(stored.public, stored.for_user):
            _refuse(doc.name)
    if not _own_private(doc.public, doc.for_user):
        _refuse(doc.name)


def check_workspace_change(doc, method=None, *args):
    """The same rule on rename (before_rename) and delete (on_trash), on the
    stored Workspace."""
    if _checked() and not _own_private(doc.public, doc.for_user):
        _refuse(doc.name)


def check_workspace_row(doc, method=None):
    """Any child row inserted, saved or deleted on its own ("*" before_validate
    and on_trash), which runs none of its parent's hooks.

    Frappe checks such a row against its parent for the same right (create,
    write or delete), and only against the parent the row names as saved. So a
    row could be added to, changed on or deleted from a public page, or moved
    off a parent the user can't write onto one they can. A row stored under or
    saved to a Workspace now follows check_workspace_write's rule, and moving
    any stored row to another parent is for System Managers only (Frappe's own
    forms never move a row).

    Drop this once Frappe checks a row's stored parent and runs the parent's
    validation when a row is written on its own.
    """
    if not doc.meta.istable or _setting_up():
        return
    stored = None
    if doc.name:
        stored = frappe.db.get_value(
            doc.doctype, doc.name, list(ROW_PARENT), as_dict=True
        )
    moved = stored and any(
        str(stored[field] or "") != str(doc.get(field) or "") for field in ROW_PARENT
    )
    if moved and "System Manager" not in frappe.get_roles():
        frappe.throw(
            _("Only a System Manager can move a row to another document"),
            frappe.PermissionError,
        )
    if is_workspace_manager():
        return
    pages = {
        row.get("parent")
        for row in (stored, doc)
        if row and row.get("parenttype") == "Workspace"
    }
    for name in pages:
        page = frappe.db.get_value(
            "Workspace", name, ["public", "for_user"], as_dict=True
        )
        if not page or not _own_private(page.public, page.for_user):
            _refuse(name)


def _setting_up():
    flags = frappe.flags
    return bool(
        flags.in_install
        or flags.in_uninstall
        or flags.in_migrate
        or flags.in_patch
        or flags.in_fixtures
    )


def _checked():
    return not (_setting_up() or is_workspace_manager())


def _own_private(public, for_user):
    return not cint(public) and bool(for_user) and for_user == frappe.session.user


def _refuse(name):
    frappe.throw(
        _(
            "Only a Workspace Manager can change the workspace {0}: it is public, or another user's private workspace"
        ).format(escape_html(name or "")),
        frappe.PermissionError,
    )
