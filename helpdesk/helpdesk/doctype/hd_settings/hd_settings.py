# -*- coding: utf-8 -*-
# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from __future__ import unicode_literals

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import append_number_if_name_exists
from frappe.realtime import get_website_room
from frappe.utils import strip_html

from helpdesk.helpdesk.doctype.hd_settings.helpers import (
    TEMPLATE_CONTEXTS,
    get_sample_ticket,
    validate_settings_template,
)
from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import (
    remove_guest_ticket_creation_permission,
    set_guest_ticket_creation_permission,
)

# Longest brand name stored; it also becomes the site name in emails.
BRAND_NAME_MAX_LENGTH = 140


def clean_brand_name(brand_name: str | None) -> str:
    """Plain text of the brand name: tags removed, then any remaining angle
    brackets, trimmed and capped at BRAND_NAME_MAX_LENGTH characters."""
    text = strip_html(brand_name or "")
    text = text.replace("<", "").replace(">", "").strip()
    return text[:BRAND_NAME_MAX_LENGTH].strip()


class HDSettings(Document):
    def validate(self):
        self.clean_brand()
        self.validate_auto_close_days()
        self.validate_templates()
        self.validate_send_feedback_when_ticket_closed()

    def clean_brand(self):
        # Emails put the brand name into HTML as it is.
        if self.brand_name:
            self.brand_name = clean_brand_name(self.brand_name)

    def validate_auto_close_days(self):
        if self.auto_close_tickets and self.auto_close_after_days <= 0:
            frappe.throw(
                _("Day count for auto closing tickets cannot be negative or zero")
            )

    def validate_send_feedback_when_ticket_closed(self):
        if not self.enable_email_ticket_feedback:
            return
        status_category = frappe.db.get_value(
            "HD Ticket Status", self.send_email_feedback_on_status, "category"
        )
        if status_category != "Resolved":
            frappe.throw(
                _(
                    "The status for sending feedback must be of <u>Resolved</u> category."
                )
            )

    def get_base_support_rotation(self):
        """Returns the base support rotation rule if it exists, else creats once and returns it"""

        if not self.base_support_rotation:
            self.create_base_support_rotation()

        return self.base_support_rotation

    def create_base_support_rotation(self):
        """Creates the base support rotation rule, and set it to frappe desk settings"""

        rule_doc = frappe.new_doc("Assignment Rule")
        rule_doc.name = append_number_if_name_exists(
            "Assignment Rule", "Support Rotation"
        )
        rule_doc.document_type = "HD Ticket"
        rule_doc.assign_condition = "status == 'Open'"
        rule_doc.assign_condition_json = '[["status", "==", "Open"]]'
        rule_doc.priority = 0
        rule_doc.disabled = True  # Disable the rule by default, when agents are added to the group, the rule will be enabled

        for day in [
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        ]:
            day_doc = frappe.get_doc({"doctype": "Assignment Rule Day", "day": day})
            rule_doc.append("assignment_days", day_doc)

        rule_doc.save(ignore_permissions=True)
        self.base_support_rotation = rule_doc.name
        self.save(ignore_permissions=True)

        return

    def before_save(self):
        self.update_ticket_permissions()

    def on_update(self):
        event = "helpdesk:settings-updated"
        room = get_website_room()

        frappe.publish_realtime(event, room=room, after_commit=True)

    def update_ticket_permissions(self):
        if self.allow_anyone_to_create_tickets:
            set_guest_ticket_creation_permission()
        if not self.allow_anyone_to_create_tickets:
            remove_guest_ticket_creation_permission()

    def validate_templates(self):
        """Refuse a changed template that would fall back to its default when
        used: it renders with data only (see helpdesk.data_template)."""
        changed = [f for f in TEMPLATE_CONTEXTS if self.has_value_changed(f)]
        if not changed:
            return
        sample = get_sample_ticket()
        for fieldname in changed:
            validate_settings_template(fieldname, self.get(fieldname), sample)

    @property
    def hd_search(self):
        from helpdesk.api.article import search

        return search
