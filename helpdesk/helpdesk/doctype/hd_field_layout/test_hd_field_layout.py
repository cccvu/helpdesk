# Copyright (c) 2025, Frappe Technologies and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.agent_home.utils import get_default_agent_dashboard
from helpdesk.test_utils import insert_as, make_agent, make_agent_manager, set_value_as

AGENT = "layout_agent@test.com"
OTHER_AGENT = "layout_other_agent@test.com"
MANAGER = "layout_manager@test.com"


def layout_doc(**fields) -> dict:
    return {
        "doctype": "HD Field Layout",
        "layout": get_default_agent_dashboard(),
        **fields,
    }


class TestHDFieldLayout(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make_agent(AGENT, "Layout Agent")
        make_agent(OTHER_AGENT, "Other Layout Agent")
        make_agent_manager(MANAGER, "Layout Manager")

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.delete("HD Field Layout", {"user": ("in", [AGENT, OTHER_AGENT])})

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_layout_for_another_user_is_refused(self):
        for user in (OTHER_AGENT, MANAGER):
            with self.assertRaises(frappe.PermissionError):
                insert_as(user, layout_doc(user=AGENT))
        self.assertFalse(frappe.db.exists("HD Field Layout", {"user": AGENT}))

    def test_layout_cannot_be_moved_to_another_user(self):
        name = insert_as(AGENT, layout_doc(user=AGENT))["name"]
        with self.assertRaises(frappe.PermissionError):
            set_value_as(AGENT, "HD Field Layout", name, {"user": OTHER_AGENT})
        self.assertEqual(frappe.db.get_value("HD Field Layout", name, "user"), AGENT)

    def test_owner_cannot_be_changed(self):
        # Frappe refuses any change of owner on save; the agent's if_owner
        # write is judged on the changed owner first.
        name = insert_as(AGENT, layout_doc(user=AGENT))["name"]
        for user, error in (
            (AGENT, frappe.PermissionError),
            ("Administrator", frappe.CannotChangeConstantError),
        ):
            with self.assertRaises(error):
                set_value_as(user, "HD Field Layout", name, {"owner": OTHER_AGENT})
        self.assertEqual(frappe.db.get_value("HD Field Layout", name, "owner"), AGENT)

    def test_agent_saves_their_own_layout(self):
        layout = insert_as(AGENT, layout_doc())
        self.assertEqual(layout["user"], AGENT)
        set_value_as(AGENT, "HD Field Layout", layout["name"], {"layout": "[]"})
        self.assertEqual(
            frappe.db.get_value("HD Field Layout", layout["name"], "layout"), "[]"
        )

    def test_system_wide_layout_keeps_a_blank_user(self):
        layout = insert_as(
            MANAGER, layout_doc(apply_to_system=1, document_type="HD Ticket")
        )
        self.assertFalse(layout["user"])

    def test_system_manager_sets_another_users_layout(self):
        layout = insert_as("Administrator", layout_doc(user=AGENT))
        self.assertEqual(layout["user"], AGENT)
        set_value_as(
            "Administrator", "HD Field Layout", layout["name"], {"user": OTHER_AGENT}
        )
        self.assertEqual(
            frappe.db.get_value("HD Field Layout", layout["name"], "user"), OTHER_AGENT
        )
