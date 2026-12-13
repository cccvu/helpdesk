# Copyright (c) 2025, Frappe Technologies and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from helpdesk.utils import is_agent_manager

READ_RIGHTS = {None, "read", "select", "report", "export", "print", "email"}
WRITE_RIGHTS = {"write", "delete"}


class HDView(Document):
    def validate(self):
        self.validate_owner_and_scope()
        self.validate_default_view()

    def validate_owner_and_scope(self):
        """A view belongs to the user who creates it, so its `user` stays its
        `owner`, which the permission hooks judge; only managers publish or
        standardise views."""
        if frappe.flags.in_install or frappe.flags.in_migrate:
            return

        session_user = frappe.session.user
        manager = is_agent_manager()
        if self.is_new():
            if not self.user:
                self.user = session_user
            elif self.user != session_user:
                frappe.throw(
                    _("You can only create views for yourself."), frappe.PermissionError
                )
            if manager:
                return
            if cint(self.public):
                frappe.throw(
                    _("Only managers can make a view public."), frappe.PermissionError
                )
            self.is_standard = 0
            return

        before = self.get_doc_before_save() or frappe.db.get_value(
            "HD View", self.name, ["user", "public", "is_standard"], as_dict=True
        )
        if self.user != before.user:
            frappe.throw(
                _("You cannot change the user of a view."), frappe.PermissionError
            )
        if manager:
            return
        if cint(self.public) != cint(before.public):
            frappe.throw(
                _("Only managers can change whether a view is public."),
                frappe.PermissionError,
            )
        if cint(self.is_standard) != cint(before.is_standard):
            frappe.throw(
                _("Only managers can change a standard view."), frappe.PermissionError
            )

    def validate_default_view(self):
        if not self.is_default:
            return

        default_view_exists = frappe.db.exists(
            "HD View",
            {
                "is_default": 1,
                "name": ("!=", self.name),
                "user": self.user,
                "owner": self.user,
                "dt": self.dt,
            },
        )

        if default_view_exists:
            frappe.throw(
                _("Only one default view is allowed per user for {0}").format(self.dt)
            )

    def before_save(self):
        self.toggle_pinned_public_view()
        if (
            self.is_standard
            and not (
                frappe.conf.developer_mode
                or frappe.flags.in_migrate
                or frappe.flags.in_install
            )
            and self.is_new()
        ):
            self.is_standard = 0

    def toggle_pinned_public_view(self):
        if self.pinned and self.public:
            if self.has_value_changed("pinned"):
                self.public = 0
            if self.has_value_changed("public"):
                self.pinned = 0

    def on_trash(self):
        if self.is_standard and not frappe.conf.developer_mode:
            frappe.throw(_("Standard Views cannot be deleted."))


def has_permission(doc, ptype=None, user=None):
    """Everyone reads public and standard views; only the owner reads their
    private views and changes them, and only while they stay private.

    Judged by the stored row, so a save can't change what is checked. New
    views are judged in validate, which runs after naming.
    """
    user = user or frappe.session.user
    if is_agent_manager(user):
        return True
    if ptype == "create":
        return True

    name = doc if isinstance(doc, str) else doc.name
    if not name or not frappe.db.exists("HD View", name):
        return False
    stored = frappe.db.get_value(
        "HD View", name, ["owner", "public", "is_standard"], as_dict=True
    )
    is_owner = (stored.owner or "").lower() == user.lower()
    shared = cint(stored.public) or cint(stored.is_standard)

    if ptype in READ_RIGHTS:
        return bool(shared or is_owner)
    if ptype in WRITE_RIGHTS:
        return is_owner and not shared
    return False


def permission_query(user=None):
    user = user or frappe.session.user
    if is_agent_manager(user):
        return ""
    return (
        "(`tabHD View`.`public` = 1 or `tabHD View`.`is_standard` = 1"
        f" or `tabHD View`.`owner` = {frappe.db.escape(user)})"
    )
