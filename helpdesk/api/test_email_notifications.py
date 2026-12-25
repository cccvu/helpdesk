import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.settings.email_notifications import (
    update_acknowledgement,
    update_reply_to_agents,
    update_reply_via_agent,
    update_share_feedback,
)
from helpdesk.helpdesk.doctype.hd_settings.helpers import get_default_email_content

FIELDS = {
    "acknowledgement_email_content": ("send_acknowledgement_email", "acknowledgement"),
    "reply_email_to_agent_content": ("enable_reply_email_to_agent", "reply_to_agents"),
    "reply_via_agent_email_content": (
        "enable_reply_email_via_agent",
        "reply_via_agent",
    ),
    "feedback_email_content": ("enable_email_ticket_feedback", "share_feedback"),
}


def update(fieldname: str, content: str):
    """Save `content` for `fieldname` the way the email settings page does."""
    if fieldname == "acknowledgement_email_content":
        return update_acknowledgement(enabled=True, content=content)
    if fieldname == "reply_email_to_agent_content":
        return update_reply_to_agents(enabled=True, content=content)
    if fieldname == "reply_via_agent_email_content":
        return update_reply_via_agent(enabled=True, content=content)
    return update_share_feedback(
        ticket_status={"label": "Closed", "value": "Closed"},
        enabled=True,
        content=content,
    )


class TestEmailNotificationTemplates(FrappeTestCase):
    """The email settings page writes HD Settings without its validate, so it
    refuses a template that would fall back to the default when sent."""

    def setUp(self):
        frappe.set_user("Administrator")
        fields = [*FIELDS, *(enabled for enabled, _ in FIELDS.values())]
        fields.append("send_email_feedback_on_status")
        previous = frappe.db.get_value(
            "HD Settings", "HD Settings", fields, as_dict=True
        )
        self.addCleanup(frappe.db.set_single_value, "HD Settings", previous)

    def test_a_broken_template_is_refused_and_nothing_changes(self):
        for fieldname, (enabled_field, _) in FIELDS.items():
            frappe.db.set_single_value("HD Settings", {fieldname: "", enabled_field: 0})
            for content in ("{{ 1/0 }}", "<p>{{ doc.name </p>"):
                with self.subTest(field=fieldname, content=content):
                    with self.assertRaises(frappe.ValidationError):
                        update(fieldname, content)
                    self.assertFalse(
                        frappe.db.get_single_value("HD Settings", fieldname)
                    )
                    self.assertFalse(
                        frappe.db.get_single_value("HD Settings", enabled_field)
                    )

    def test_default_custom_and_empty_templates_save(self):
        for fieldname, (_, content_type) in FIELDS.items():
            for content in (
                get_default_email_content(content_type),
                "<p>Ticket #{{ doc.name }} {{ unknown }}</p>",
                "",
            ):
                with self.subTest(field=fieldname, content=content):
                    update(fieldname, content)
                    self.assertEqual(
                        frappe.db.get_single_value("HD Settings", fieldname) or "",
                        content,
                    )
