# Copyright (c) 2025, Frappe Technologies and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.doc import default_view_exists
from helpdesk.helpdesk.doctype.hd_ticket.api import (
    get_navigation_order_by,
    get_navigation_tickets,
)
from helpdesk.test_utils import (
    delete_doc_as,
    get_list_as,
    insert_as,
    make_agent,
    make_agent_manager,
    set_value_as,
    share_doc_as,
)

AGENT = "view_agent@test.com"
OTHER_AGENT = "view_other_agent@test.com"
MANAGER = "view_manager@test.com"


def view_doc(**fields) -> dict:
    return {
        "doctype": "HD View",
        "dt": "HD Ticket",
        "type": "list",
        "label": "Test View",
        "route_name": "TicketsAgent",
        "filters": '{"status": "Open"}',
        "order_by": "modified desc",
        **fields,
    }


def make_standard_view() -> str:
    """A standard, public view as install creates it (owned by Administrator)."""
    previous = frappe.flags.in_install
    frappe.flags.in_install = True
    try:
        doc = frappe.get_doc(
            view_doc(label="Standard", is_standard=1, public=1, user="Administrator")
        ).insert(ignore_permissions=True)
    finally:
        frappe.flags.in_install = previous
    return doc.name


def visible_views(user: str) -> set[str]:
    return set(get_list_as(user, "HD View", pluck="name", limit_page_length=0))


def navigate_as(user: str, view: str):
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return get_navigation_tickets("0", view)
    finally:
        frappe.set_user(previous)


class TestHDView(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make_agent(AGENT, "View Agent")
        make_agent(OTHER_AGENT, "Other View Agent")
        make_agent_manager(MANAGER, "View Manager")

    def setUp(self):
        frappe.set_user("Administrator")
        self.private = insert_as(AGENT, view_doc(label="Mine"))["name"]
        self.standard = make_standard_view()

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_other_agent_cannot_read_a_private_view(self):
        self.assertNotIn(self.private, visible_views(OTHER_AGENT))
        frappe.set_user(OTHER_AGENT)
        self.assertFalse(frappe.has_permission("HD View", "read", self.private))

    def test_other_agent_cannot_edit_or_delete_a_private_view(self):
        with self.assertRaises(frappe.PermissionError):
            set_value_as(OTHER_AGENT, "HD View", self.private, {"label": "Taken"})
        with self.assertRaises(frappe.PermissionError):
            delete_doc_as(OTHER_AGENT, "HD View", self.private)
        self.assertEqual(frappe.db.get_value("HD View", self.private, "label"), "Mine")

    def test_agent_cannot_share_a_view(self):
        with self.assertRaises(frappe.PermissionError):
            share_doc_as(AGENT, "HD View", self.private, OTHER_AGENT)

    def test_agent_cannot_plant_a_view_for_another_user(self):
        with self.assertRaises(frappe.PermissionError):
            insert_as(OTHER_AGENT, view_doc(user=AGENT, is_default=1))
        with self.assertRaises(frappe.PermissionError):
            set_value_as(AGENT, "HD View", self.private, {"user": OTHER_AGENT})

    def test_manager_cannot_make_or_give_a_view_to_another_user(self):
        with self.assertRaises(frappe.PermissionError):
            insert_as(MANAGER, view_doc(user=AGENT))
        with self.assertRaises(frappe.PermissionError):
            set_value_as(MANAGER, "HD View", self.private, {"user": OTHER_AGENT})
        self.assertEqual(frappe.db.get_value("HD View", self.private, "user"), AGENT)

    def test_a_default_view_saved_under_another_users_name_is_ignored(self):
        defaults = {"is_default": 1, "user": ("in", [AGENT, OTHER_AGENT])}
        frappe.db.delete("HD View", defaults)
        self.addCleanup(frappe.db.delete, "HD View", defaults)
        planted = insert_as(
            OTHER_AGENT, view_doc(is_default=1, order_by="subject asc")
        )["name"]
        # as rows an agent could plant before views were kept to their owner
        frappe.db.set_value("HD View", planted, "user", AGENT)

        frappe.set_user(AGENT)
        self.assertFalse(default_view_exists("HD Ticket"))
        self.assertEqual(get_navigation_order_by(None), "modified desc")
        frappe.set_user("Administrator")
        own = insert_as(AGENT, view_doc(is_default=1, order_by="creation asc"))
        self.assertEqual(own["is_default"], 1)
        frappe.set_user(AGENT)
        self.assertTrue(default_view_exists("HD Ticket"))
        self.assertEqual(get_navigation_order_by(None), "creation asc")

    def test_owner_cannot_be_changed(self):
        # Frappe refuses any change of owner on save, the managers' too.
        for user in (AGENT, MANAGER):
            with self.assertRaises(frappe.CannotChangeConstantError):
                set_value_as(user, "HD View", self.private, {"owner": OTHER_AGENT})
        self.assertEqual(frappe.db.get_value("HD View", self.private, "owner"), AGENT)

    def test_agent_cannot_make_a_view_public(self):
        with self.assertRaises(frappe.PermissionError):
            insert_as(AGENT, view_doc(public=1))
        with self.assertRaises(frappe.PermissionError):
            set_value_as(AGENT, "HD View", self.private, {"public": 1})
        self.assertEqual(frappe.db.get_value("HD View", self.private, "public"), 0)

    def test_agent_cannot_make_a_view_standard(self):
        frappe.conf.developer_mode, previous = 1, frappe.conf.developer_mode
        try:
            view = insert_as(AGENT, view_doc(is_standard=1))
        finally:
            frappe.conf.developer_mode = previous
        self.assertEqual(view["is_standard"], 0)
        with self.assertRaises(frappe.PermissionError):
            set_value_as(AGENT, "HD View", self.private, {"is_standard": 1})

    def test_agent_cannot_change_a_standard_or_public_view(self):
        public = insert_as(MANAGER, view_doc(label="Team", public=1))["name"]
        for name in (self.standard, public):
            with self.assertRaises(frappe.PermissionError):
                set_value_as(AGENT, "HD View", name, {"label": "Changed"})
            with self.assertRaises(frappe.PermissionError):
                delete_doc_as(AGENT, "HD View", name)

    def test_owner_manages_their_own_view(self):
        self.assertIn(self.private, visible_views(AGENT))
        view = insert_as(AGENT, view_doc(label="Second"))
        self.assertEqual((view["user"], view["owner"]), (AGENT, AGENT))

        set_value_as(AGENT, "HD View", view["name"], {"label": "Renamed"})
        set_value_as(AGENT, "HD View", view["name"], {"pinned": 1})
        self.assertEqual(
            frappe.db.get_value("HD View", view["name"], ["label", "pinned"]),
            ("Renamed", 1),
        )
        delete_doc_as(AGENT, "HD View", view["name"])
        self.assertFalse(frappe.db.exists("HD View", view["name"]))

    def test_agent_creates_their_default_view(self):
        view = insert_as(AGENT, view_doc(is_default=1, user=AGENT))
        self.assertEqual(view["user"], AGENT)
        view = insert_as(OTHER_AGENT, view_doc(is_default=1))
        self.assertEqual(view["user"], OTHER_AGENT)

    def test_everyone_reads_public_and_standard_views(self):
        public = insert_as(MANAGER, view_doc(label="Team", public=1))["name"]
        for user in (AGENT, OTHER_AGENT):
            self.assertLessEqual({self.standard, public}, visible_views(user))

    def test_agent_duplicates_a_standard_or_public_view(self):
        public = insert_as(MANAGER, view_doc(label="Team", public=1))["name"]
        for source_name in (self.standard, public):
            # As the duplicate dialog does: the listed row, made private and the user's.
            source = get_list_as(
                AGENT, "HD View", fields=["*"], filters={"name": source_name}
            )[0]
            copy = insert_as(
                AGENT,
                {
                    **source,
                    "doctype": "HD View",
                    "label": "Copy",
                    "public": False,
                    "pinned": False,
                    "user": AGENT,
                },
            )
            self.assertNotEqual(copy["name"], source_name)
            self.assertEqual(
                (copy["owner"], copy["user"], copy["is_standard"], copy["public"]),
                (AGENT, AGENT, 0, 0),
            )

            set_value_as(AGENT, "HD View", copy["name"], {"label": "Copy 2"})
            set_value_as(AGENT, "HD View", copy["name"], {"pinned": 1})
            delete_doc_as(AGENT, "HD View", copy["name"])
            self.assertTrue(frappe.db.exists("HD View", source_name))

    def test_manager_makes_a_view_public(self):
        view = insert_as(MANAGER, view_doc(label="Team", public=1))
        self.assertEqual(view["public"], 1)
        set_value_as(MANAGER, "HD View", self.private, {"public": 1})
        self.assertEqual(frappe.db.get_value("HD View", self.private, "public"), 1)
        self.assertIn(self.private, visible_views(OTHER_AGENT))

    def test_manager_updates_and_deletes_another_agents_view(self):
        set_value_as(MANAGER, "HD View", self.private, {"label": "Managed"})
        self.assertEqual(
            frappe.db.get_value("HD View", self.private, "label"), "Managed"
        )
        delete_doc_as(MANAGER, "HD View", self.private)
        self.assertFalse(frappe.db.exists("HD View", self.private))

    def test_navigation_through_a_readable_view(self):
        public = insert_as(MANAGER, view_doc(label="Team", public=1))["name"]
        for view in (self.standard, public, self.private):
            self.assertEqual(navigate_as(AGENT, view)[0], "0")

    def test_navigation_through_another_agents_private_view_is_refused(self):
        with self.assertRaises(frappe.PermissionError):
            navigate_as(OTHER_AGENT, self.private)
        # an unknown view falls back to the user's default, as before
        self.assertEqual(navigate_as(OTHER_AGENT, "VIEW-missing")[0], "0")
