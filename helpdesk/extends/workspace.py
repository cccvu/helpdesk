import frappe
from frappe import _
from frappe.desk.doctype.workspace.workspace import is_workspace_manager
from frappe.utils import cint, escape_html

from helpdesk.extends.document import parent_doctype, stored_row_parent
from helpdesk.extends.setup_flags import setting_up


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

    Frappe checks such a row against the parent it names as saved, for the same
    right (create, write or delete), and finds that parent through the
    database, which ignores case, accents and trailing spaces. So a row could
    be added to, changed on or deleted from a public page. A row stored under
    or saved to a Workspace, in any spelling of the name the database matches,
    now follows check_workspace_write's rule. Moving a stored row is
    check_row_parent's (helpdesk.extends.document).

    Drop this once Frappe runs the parent's validation when a row is written on
    its own.
    """
    if not doc.meta.istable or not _checked():
        return
    for row in (stored_row_parent(doc), doc):
        if row and parent_doctype(row.get("parenttype")) == "Workspace":
            _check_page(row.get("parent"))


def _check_page(name):
    page = isinstance(name, str) and frappe.db.get_value(
        "Workspace", name, ["public", "for_user"], as_dict=True
    )
    if not page or not _own_private(page.public, page.for_user):
        _refuse(name if isinstance(name, str) else "")


def _checked():
    return not (setting_up() or is_workspace_manager())


def _own_private(public, for_user):
    return not cint(public) and bool(for_user) and for_user == frappe.session.user


def _refuse(name):
    frappe.throw(
        _(
            "Only a Workspace Manager can change the workspace {0}: it is public, or another user's private workspace"
        ).format(escape_html(name or "")),
        frappe.PermissionError,
    )
