# Copyright (c) 2026, Frappe Technologies and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from helpdesk.utils import is_agent_manager


class HDCustomerMember(Document):
    # a row saved or deleted on its own skips HD Customer's membership check;
    # rows changed through their customer never reach these hooks
    def validate(self):
        self.check_membership_change()

    def on_trash(self):
        self.check_membership_change()

    def check_membership_change(self):
        if self.flags.ignore_permissions or is_agent_manager():
            return
        frappe.throw(
            _("Only managers can change a customer's contacts"),
            frappe.PermissionError,
        )
