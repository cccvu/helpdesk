# Copyright (c) 2025, Frappe Technologies and Contributors
# See license.txt

import json
import uuid

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.website.doctype.web_form.web_form import accept

from helpdesk.test_utils import make_ticket, web_form_published

FEEDBACK_WEB_FORM = "email-feedback"
INVALID_LINK = "This feedback link is invalid or has already been used."


class TestHDEmailFeedback(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        self.ticket = make_ticket(subject="Feedback ticket")
        self.ticket.reload()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.flags.in_web_form = False

    def submit_as_guest(self, key):
        """Submit the feedback web form as a Guest, the way its page does."""
        data = {"key": key, "feedback_rating": 0.8, "feedback_extra": "Thanks"}
        with web_form_published(FEEDBACK_WEB_FORM, True):
            frappe.set_user("Guest")
            try:
                return accept(FEEDBACK_WEB_FORM, json.dumps(data))
            finally:
                frappe.set_user("Administrator")

    def insert_feedback(self, key):
        doc = frappe.new_doc("HD Email Feedback")
        # Assigned directly: Document.set would read a list as table rows.
        doc.key = key
        doc.feedback_rating = 0.6
        return doc.insert(ignore_permissions=True)

    def feedback_count(self) -> int:
        return frappe.db.count("HD Email Feedback", {"ticket": self.ticket.name})

    def test_valid_key_records_feedback_and_closes_ticket(self):
        self.submit_as_guest(self.ticket.key)

        feedback = frappe.get_last_doc(
            "HD Email Feedback", filters={"ticket": self.ticket.name}
        )
        self.assertEqual(feedback.key, self.ticket.key)
        ticket = frappe.get_doc("HD Ticket", self.ticket.name)
        self.assertEqual(ticket.status, "Closed")
        self.assertEqual(ticket.feedback_rating, 0.8)
        self.assertEqual(ticket.feedback_extra, "Thanks")

    def test_ticket_comes_from_the_key_not_the_submitted_value(self):
        other = make_ticket(subject="Another ticket")
        doc = frappe.new_doc("HD Email Feedback")
        doc.key = self.ticket.key
        doc.ticket = other.name
        doc.feedback_rating = 0.6
        doc.insert(ignore_permissions=True)

        self.assertEqual(doc.ticket, self.ticket.name)
        self.assertNotEqual(
            frappe.db.get_value("HD Ticket", other.name, "status"), "Closed"
        )

    def test_reused_key_is_refused(self):
        self.submit_as_guest(self.ticket.key)

        with self.assertRaisesRegex(frappe.ValidationError, INVALID_LINK):
            self.submit_as_guest(self.ticket.key)
        self.assertEqual(self.feedback_count(), 1)

    def test_stored_feedback_saves_again_and_its_key_stays_unique(self):
        feedback = self.insert_feedback(self.ticket.key)
        feedback.feedback_extra = "Edited"
        feedback.save(ignore_permissions=True)
        self.assertEqual(
            frappe.db.get_value("HD Email Feedback", feedback.name, "feedback_extra"),
            "Edited",
        )

        with self.assertRaisesRegex(frappe.ValidationError, INVALID_LINK):
            self.insert_feedback(self.ticket.key)
        self.assertEqual(self.feedback_count(), 1)

    def test_unknown_key_is_refused(self):
        with self.assertRaisesRegex(frappe.ValidationError, INVALID_LINK):
            self.submit_as_guest(str(uuid.uuid4()))
        self.assertEqual(self.feedback_count(), 0)

    def test_malformed_keys_are_refused_alike(self):
        key = self.ticket.key
        for value in (
            None,
            "",
            "%",
            ["like", "%"],
            ["=", key],
            {"key": key},
            uuid.UUID(key),
            key.upper(),
            f"{key} ",
            f"{key}\n",
            key[:-1] + "%",
            str(uuid.uuid1()),
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(frappe.ValidationError, INVALID_LINK),
            ):
                self.insert_feedback(value)
        self.assertEqual(self.feedback_count(), 0)
        self.assertNotEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "status"), "Closed"
        )
