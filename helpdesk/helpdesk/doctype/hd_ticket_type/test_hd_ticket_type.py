# -*- coding: utf-8 -*-
# Copyright (c) 2017, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.test_utils import (
    delete_doc_as,
    insert_as,
    make_agent,
    make_agent_manager,
    rename_doc_as,
)

AGENT = "ticket_type_agent@example.com"
MANAGER = "ticket_type_manager@example.com"
TYPE = "Ticket Type Rights"


class TestHDTicketType(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        make_agent(AGENT)
        make_agent_manager(MANAGER)
        for name in (TYPE, f"{TYPE} Renamed"):
            frappe.delete_doc_if_exists("HD Ticket Type", name, force=True)

    def tearDown(self):
        frappe.set_user("Administrator")

    def make_type(self):
        return frappe.get_doc({"doctype": "HD Ticket Type", "name": TYPE}).insert(
            ignore_permissions=True
        )

    def test_agent_reads_but_does_not_change_ticket_types(self):
        self.assertTrue(frappe.has_permission("HD Ticket Type", "read", user=AGENT))
        with self.assertRaises(frappe.PermissionError):
            insert_as(AGENT, {"doctype": "HD Ticket Type", "name": TYPE})
        self.make_type()
        with self.assertRaisesRegex(frappe.ValidationError, "write permission"):
            rename_doc_as(AGENT, "HD Ticket Type", TYPE, f"{TYPE} Renamed")
        with self.assertRaises(frappe.PermissionError):
            delete_doc_as(AGENT, "HD Ticket Type", TYPE)
        self.assertTrue(frappe.db.exists("HD Ticket Type", TYPE))

    def test_agent_manager_changes_ticket_types(self):
        insert_as(MANAGER, {"doctype": "HD Ticket Type", "name": TYPE})
        rename_doc_as(MANAGER, "HD Ticket Type", TYPE, f"{TYPE} Renamed")
        delete_doc_as(MANAGER, "HD Ticket Type", f"{TYPE} Renamed")
        self.assertFalse(frappe.db.exists("HD Ticket Type", f"{TYPE} Renamed"))

    def test_customer_manager_does_not_share_ticket_types(self):
        rows = frappe.get_all(
            "DocPerm",
            filters={"parent": "HD Ticket Type", "role": "HD Customer Manager"},
            pluck="share",
        )
        self.assertEqual(rows, [0])
