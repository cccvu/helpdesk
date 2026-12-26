# Copyright (c) 2025, Frappe Technologies and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document

# HD Ticket.generate_key stores str(uuid.uuid4()): lowercase, hyphenated.
TICKET_KEY = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


class HDEmailFeedback(Document):
    def validate(self):
        self.ticket = self.get_ticket_for_key()
        self.validate_existing_feedback()

    def get_ticket_for_key(self) -> str:
        # The key arrives from a guest form, so only a well-formed string reaches
        # the query, and every failure looks the same to the sender.
        key = self.key
        if not (isinstance(key, str) and len(key) == 36 and TICKET_KEY.fullmatch(key)):
            self.throw_invalid_key()

        ticket = frappe.db.get_value("HD Ticket", {"key": ("=", key)})
        if not ticket:
            self.throw_invalid_key()
        return ticket

    def validate_existing_feedback(self):
        filters = {"key": ("=", self.key)}
        if not self.is_new():
            # A stored row re-saves; another row with its key is still refused.
            filters["name"] = ("!=", self.name)
        if frappe.db.exists("HD Email Feedback", filters):
            self.throw_invalid_key()

    def throw_invalid_key(self):
        frappe.throw(
            _("This feedback link is invalid or has already been used."),
            title=_("Invalid Feedback Link"),
        )

    def before_save(self):
        self.attach_feedback_to_ticket()

    def attach_feedback_to_ticket(self):
        ticket_doc = frappe.get_doc("HD Ticket", self.ticket)
        ticket_doc.feedback_rating = self.feedback_rating
        ticket_doc.feedback_extra = self.feedback_extra
        ticket_doc.status = "Closed"
        ticket_doc.save(ignore_permissions=True)
