import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.test_utils import (
    delete_doc_as,
    frappe_flag,
    insert_as,
    make_agent,
    set_value_as,
)

AGENT = "list-filter.agent@example.com"
OTHER = "list-filter.other@example.com"
SYSTEM_MANAGER = "list-filter.system@example.com"
REFUSED = "Only a System Manager can change a global or another user's list filter"


def list_filter(for_user, name="Open tickets"):
    return {
        "doctype": "List Filter",
        "reference_doctype": "HD Ticket",
        "filter_name": name,
        "for_user": for_user,
        "filters": '[["HD Ticket", "status", "=", "Open"]]',
    }


def rename_past_permissions_as(user, name, new_name):
    # List Filter has no allow_rename, so only a forced rename reaches the hook.
    from frappe.model.rename_doc import rename_doc

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return rename_doc(
            "List Filter", name, new_name, ignore_permissions=True, show_alert=False
        )
    finally:
        frappe.set_user(previous)


def stored(for_user):
    return frappe.get_doc(list_filter(for_user)).insert(ignore_permissions=True).name


class TestListFilterOwner(FrappeTestCase):
    """Only System Managers write global filters or another user's."""

    def setUp(self) -> None:
        make_agent(AGENT, "Filter Agent")
        make_agent(OTHER, "Filter Other")
        make_agent(SYSTEM_MANAGER, "Filter System")
        frappe.get_doc("User", SYSTEM_MANAGER).add_roles("System Manager")
        self.global_filter = stored("")
        self.others = stored(OTHER)
        self.own = stored(AGENT)

    def tearDown(self) -> None:
        frappe.db.rollback()
        frappe.set_user("Administrator")

    def assertRefused(self, method, *args):
        with self.assertRaisesRegex(frappe.PermissionError, REFUSED):
            method(*args)

    def test_agent_can_not_create_a_global_filter_or_one_for_someone_else(self):
        self.assertRefused(insert_as, AGENT, list_filter(""))
        self.assertRefused(insert_as, AGENT, list_filter(OTHER))

    def test_agent_can_not_change_or_remove_a_global_filter(self) -> None:
        self.assertRefused(
            set_value_as, AGENT, "List Filter", self.global_filter, {"filters": "[]"}
        )
        self.assertRefused(
            set_value_as, AGENT, "List Filter", self.global_filter, {"for_user": AGENT}
        )
        self.assertRefused(delete_doc_as, AGENT, "List Filter", self.global_filter)
        self.assertTrue(frappe.db.exists("List Filter", self.global_filter))

    def test_agent_can_not_change_or_remove_someone_elses_filter(self) -> None:
        self.assertRefused(
            set_value_as, AGENT, "List Filter", self.others, {"filters": "[]"}
        )
        self.assertRefused(delete_doc_as, AGENT, "List Filter", self.others)
        self.assertRefused(rename_past_permissions_as, AGENT, self.others, "taken")
        self.assertTrue(frappe.db.exists("List Filter", self.others))

    def test_agent_can_not_give_away_or_publish_their_filter(self) -> None:
        for for_user in (OTHER, ""):
            self.assertRefused(
                set_value_as, AGENT, "List Filter", self.own, {"for_user": for_user}
            )
        self.assertEqual(
            frappe.db.get_value("List Filter", self.own, "for_user"), AGENT
        )

    def test_agent_manages_their_own_filter(self) -> None:
        name = insert_as(AGENT, list_filter(AGENT, "Mine"))["name"]
        set_value_as(AGENT, "List Filter", name, {"filter_name": "Renamed"})
        self.assertEqual(
            frappe.db.get_value("List Filter", name, "filter_name"), "Renamed"
        )
        delete_doc_as(AGENT, "List Filter", name)
        self.assertFalse(frappe.db.exists("List Filter", name))

    def test_a_system_manager_may_change_any_filter(self) -> None:
        name = insert_as(SYSTEM_MANAGER, list_filter("", "Everyone"))["name"]
        set_value_as(SYSTEM_MANAGER, "List Filter", self.others, {"filters": "[]"})
        delete_doc_as(SYSTEM_MANAGER, "List Filter", self.global_filter)
        delete_doc_as(SYSTEM_MANAGER, "List Filter", name)
        self.assertFalse(frappe.db.exists("List Filter", self.global_filter))
        self.assertEqual(
            frappe.db.get_value("List Filter", self.others, "filters"), "[]"
        )

    def test_setting_up_writes_any_filter(self) -> None:
        with frappe_flag("in_migrate"):
            name = insert_as(AGENT, list_filter("", "Migrated"))["name"]
            set_value_as(AGENT, "List Filter", self.others, {"filters": "[]"})
        self.assertFalse(frappe.db.get_value("List Filter", name, "for_user"))
        self.assertEqual(
            frappe.db.get_value("List Filter", self.others, "filters"), "[]"
        )
