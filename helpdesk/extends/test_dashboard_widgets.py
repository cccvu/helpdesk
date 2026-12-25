import json

import frappe
from frappe.desk.doctype.dashboard_chart.dashboard_chart import (
    create_dashboard_chart,
    create_report_chart,
)
from frappe.desk.doctype.number_card.number_card import create_number_card
from frappe.tests.utils import FrappeTestCase

from helpdesk.test_utils import insert_as, make_agent

AGENT = "widgets.agent@example.com"
SYSTEM_MANAGER = "widgets.system@example.com"


def chart(name="Widget Test Chart"):
    return {"chart_name": name, "chart_type": "Custom", "filters_json": "[]"}


def card(label="Widget Test Card"):
    return {
        "label": label,
        "type": "Document Type",
        "document_type": "HD Ticket",
        "function": "Count",
        "filters_json": "[]",
    }


def as_user(user, method, *args):
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return method(*args)
    finally:
        frappe.set_user(previous)


class TestWidgetCreate(FrappeTestCase):
    """Dashboard Charts and Number Cards need their doctype's create right,
    even through Frappe's create methods, which insert past permissions."""

    def setUp(self) -> None:
        make_agent(AGENT, "Widgets Agent")
        make_agent(SYSTEM_MANAGER, "Widgets System")
        frappe.get_doc("User", SYSTEM_MANAGER).add_roles("System Manager")

    def tearDown(self) -> None:
        frappe.db.rollback()
        frappe.set_user("Administrator")

    def assertRefused(self, method, *args):
        with self.assertRaises(frappe.PermissionError):
            method(*args)

    def test_agent_can_not_create_a_chart_or_card(self) -> None:
        self.assertRefused(as_user, AGENT, create_dashboard_chart, json.dumps(chart()))
        self.assertRefused(as_user, AGENT, create_report_chart, json.dumps(chart()))
        self.assertRefused(as_user, AGENT, create_number_card, json.dumps(card()))
        self.assertRefused(insert_as, AGENT, {"doctype": "Dashboard Chart", **chart()})
        self.assertRefused(insert_as, AGENT, {"doctype": "Number Card", **card()})
        self.assertFalse(frappe.db.exists("Dashboard Chart", "Widget Test Chart"))
        self.assertFalse(frappe.db.exists("Number Card", {"label": "Widget Test Card"}))

    def test_a_system_manager_creates_charts_and_cards(self) -> None:
        made = as_user(SYSTEM_MANAGER, create_dashboard_chart, json.dumps(chart()))
        self.assertEqual(made.name, "Widget Test Chart")
        insert_as(
            SYSTEM_MANAGER,
            {"doctype": "Dashboard Chart", **chart("Widget Test Second")},
        )
        card_doc = as_user(SYSTEM_MANAGER, create_number_card, json.dumps(card()))
        self.assertTrue(frappe.db.exists("Number Card", card_doc.name))
