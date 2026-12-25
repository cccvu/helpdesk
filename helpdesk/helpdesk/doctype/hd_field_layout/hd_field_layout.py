# Copyright (c) 2025, Frappe Technologies and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from helpdesk.utils import is_system_manager


class HDFieldLayout(Document):
    def validate(self):
        self.validate_user()

    def validate_user(self):
        """A layout's `user` is whose layout it is: only a System Manager sets
        it for someone else. System-wide layouts keep a blank user."""
        if is_system_manager():
            return

        session_user = frappe.session.user
        if self.is_new():
            if not self.user and not self.apply_to_system:
                self.user = session_user
            if self.user and self.user != session_user:
                frappe.throw(
                    _("You can only save your own layout."), frappe.PermissionError
                )
            return

        before = self.get_doc_before_save() or frappe.db.get_value(
            "HD Field Layout", self.name, ["user"], as_dict=True
        )
        if (self.user or None) != (before.user or None):
            frappe.throw(
                _("You cannot change whose layout this is."), frappe.PermissionError
            )
