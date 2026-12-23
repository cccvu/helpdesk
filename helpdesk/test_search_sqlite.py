from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.search import get_filter_options, search
from helpdesk.search_sqlite import HelpdeskSearch
from helpdesk.test_utils import (
    add_comment,
    add_message,
    create_user,
    make_agent,
    make_ticket,
)

RESTRICTED_USER = "helpdesk-search-user@example.com"


class TestSearchPermissionFilter(FrappeTestCase):
    """Under PREFILTER_LIMIT the permission filter binds exactly; over it,
    _drop_unpermitted gates the results instead."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # HD Customer grants doctype-level read; row visibility still comes from
        # the permission query. A role-less user cannot get_list at all.
        create_user(RESTRICTED_USER).add_roles("HD Customer")
        cls.own_ticket = make_ticket(
            subject="Search perm own", raised_by=RESTRICTED_USER
        )
        cls.other_ticket = make_ticket(subject="Search perm other")

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_small_sites_bind_an_exact_prefilter(self):
        search = HelpdeskSearch()
        filters = search.get_search_filters()

        self.assertIn(self.own_ticket.name, filters["reference_ticket"])
        self.assertFalse(search.is_post_filter_required)

    def test_large_sites_skip_the_prefilter_and_flag_post_filtering(self):
        search = HelpdeskSearch()
        with patch("helpdesk.search_sqlite.PREFILTER_LIMIT", 1):
            filters = search.get_search_filters()

        self.assertEqual(filters, {})
        self.assertTrue(search.is_post_filter_required)

    def test_post_filter_drops_tickets_the_user_cannot_see(self):
        rows = [
            {"reference_ticket": self.own_ticket.name},
            {"reference_ticket": self.other_ticket.name},
            # Rows indexed before Communications stored reference_ticket.
            {"reference_ticket": None, "reference_name": self.own_ticket.name},
            # No resolvable ticket: must fail closed.
            {"reference_ticket": None, "reference_name": None},
        ]

        frappe.set_user(RESTRICTED_USER)
        kept = HelpdeskSearch()._drop_unpermitted(rows)

        self.assertEqual(
            [HelpdeskSearch._ticket_of(r) for r in kept],
            [self.own_ticket.name, self.own_ticket.name],
        )

    def test_filter_options_bind_a_constant_number_of_variables(self):
        """Runs the json_each facets query for real."""
        options = HelpdeskSearch().get_filter_options()

        self.assertEqual(
            set(options), {"teams", "statuses", "priorities", "customers", "doctypes"}
        )


NOTE_WORD = "zebracornnote"
NOTE_INDEX = "test_note_search.db"
NOTE_AGENT = "helpdesk-search-agent@example.com"


class TestSearchHidesNotesFromNonAgents(FrappeTestCase):
    """Notes (HD Ticket Comment) are internal: search never finds them for
    anyone but agents, even on tickets they can read. Runs against a
    throwaway index so the site's own one is never touched."""

    def setUp(self):
        create_user(RESTRICTED_USER).add_roles("HD Customer")
        make_agent(NOTE_AGENT)
        self.index = HelpdeskSearch(db_name=NOTE_INDEX)
        self.index.drop_index()
        self.index._ensure_fts_table()
        self.addCleanup(self.index.drop_index)

        ticket = make_ticket(
            subject="Search note test",
            description=f"Ticket {NOTE_WORD}",
            raised_by=RESTRICTED_USER,
        )
        note = add_comment(ticket.name, f"Internal {NOTE_WORD}")
        add_message(ticket.name, "Sent", NOTE_AGENT, subject=f"Mail {NOTE_WORD}")
        mail = frappe.db.get_value(
            "Communication",
            {"reference_name": ticket.name, "subject": f"Mail {NOTE_WORD}"},
            "name",
        )
        for doctype, name in (
            ("HD Ticket", ticket.name),
            ("HD Ticket Comment", note.name),
            ("Communication", mail),
        ):
            self.index.index_doc(doctype, name)

        searches = patch(
            "helpdesk.search_sqlite.HelpdeskSearch",
            lambda: HelpdeskSearch(db_name=NOTE_INDEX),
        )
        searches.start()
        self.addCleanup(searches.stop)

    def tearDown(self):
        frappe.set_user("Administrator")

    def found_as(self, user: str, filters: str | None = None) -> tuple[list, dict]:
        frappe.set_user(user)
        result = search(NOTE_WORD, filters=filters)
        return [r["doctype"] for r in result["results"]], result["summary"]

    def test_agents_find_notes(self):
        doctypes, _ = self.found_as(NOTE_AGENT)
        self.assertIn("HD Ticket Comment", doctypes)
        self.assertIn("HD Ticket", doctypes)

    def test_others_find_their_tickets_but_no_notes(self):
        doctypes, summary = self.found_as(RESTRICTED_USER)
        self.assertIn("HD Ticket", doctypes)
        self.assertNotIn("HD Ticket Comment", doctypes)
        self.assertEqual(
            summary["total_matches"], len(doctypes), "no count of hidden notes"
        )

    def test_others_find_no_notes_when_results_are_filtered_after_search(self):
        with patch("helpdesk.search_sqlite.PREFILTER_LIMIT", 0):
            doctypes, summary = self.found_as(RESTRICTED_USER)
        self.assertNotIn("HD Ticket Comment", doctypes)
        self.assertEqual(summary["filtered_matches"], len(doctypes))

    def test_others_cannot_ask_for_notes(self):
        doctypes, _ = self.found_as(
            RESTRICTED_USER, filters='{"doctype": "HD Ticket Comment"}'
        )
        self.assertNotIn("HD Ticket Comment", doctypes)

    def test_only_index_columns_filter(self):
        expected, _ = self.found_as(RESTRICTED_USER)
        for filters in ('{"not a column": "x"}', '{"subject": "x", "status": []}'):
            with self.subTest(filters=filters):
                doctypes, summary = self.found_as(RESTRICTED_USER, filters=filters)
                expected_here = [] if "status" in filters else expected
                self.assertEqual(sorted(doctypes), sorted(expected_here))
                self.assertNotIn("not a column", summary["applied_filters"])
                self.assertNotIn("subject", summary["applied_filters"])

    def test_filter_options_count_no_notes_for_others(self):
        frappe.set_user(RESTRICTED_USER)
        self.assertNotIn("HD Ticket Comment", get_filter_options()["doctypes"])
        frappe.set_user(NOTE_AGENT)
        self.assertIn("HD Ticket Comment", get_filter_options()["doctypes"])


MAIL_WORD = "quokkamailword"
MAIL_INDEX = "test_mail_search.db"
OTHER_REQUESTER = "helpdesk-search-other@example.com"


class TestSearchFindsEmails(FrappeTestCase):
    """Email text (sent and received Communication content) is found by
    anyone who can read the ticket, each document has one index row, and a
    requester finds only the emails of tickets they can read. Runs against a
    throwaway index so the site's own one is never touched."""

    def setUp(self):
        create_user(RESTRICTED_USER).add_roles("HD Customer")
        create_user(OTHER_REQUESTER).add_roles("HD Customer")
        make_agent(NOTE_AGENT)
        self.index = HelpdeskSearch(db_name=MAIL_INDEX)
        self.index.drop_index()
        self.index._ensure_fts_table()
        self.addCleanup(self.index.drop_index)

        # The word is only in the emails, never in a ticket's subject or description.
        self.own_ticket = make_ticket(
            subject="Mail search own", description="Own", raised_by=RESTRICTED_USER
        )
        self.other_ticket = make_ticket(
            subject="Mail search other", description="Other", raised_by=OTHER_REQUESTER
        )
        add_message(
            self.own_ticket.name, "Sent", NOTE_AGENT, subject=f"Sent {MAIL_WORD}"
        )
        add_message(
            self.own_ticket.name,
            "Received",
            RESTRICTED_USER,
            subject=f"Got {MAIL_WORD}",
        )
        add_message(
            self.other_ticket.name,
            "Received",
            OTHER_REQUESTER,
            subject=f"Other {MAIL_WORD}",
        )
        self.mails = {
            (ticket, direction): frappe.db.get_value(
                "Communication",
                {"reference_name": ticket, "sent_or_received": direction},
                "name",
            )
            for ticket, direction in (
                (self.own_ticket.name, "Sent"),
                (self.own_ticket.name, "Received"),
                (self.other_ticket.name, "Received"),
            )
        }
        for ticket in (self.own_ticket, self.other_ticket):
            self.index.index_doc("HD Ticket", ticket.name)
        for mail in self.mails.values():
            self.index.index_doc("Communication", mail)

        searches = patch(
            "helpdesk.search_sqlite.HelpdeskSearch",
            lambda: HelpdeskSearch(db_name=MAIL_INDEX),
        )
        searches.start()
        self.addCleanup(searches.stop)

    def tearDown(self):
        frappe.set_user("Administrator")

    def found_as(self, user: str) -> set[str]:
        frappe.set_user(user)
        result = search(MAIL_WORD)
        return {r["name"] for r in result["results"] if r["doctype"] == "Communication"}

    def test_agents_find_sent_and_received_emails_through_the_prefilter(self):
        # An agent reads every ticket on the site: raise the limit so the
        # prefilter applies however many tickets the test site holds.
        with patch("helpdesk.search_sqlite.PREFILTER_LIMIT", 10_000):
            frappe.set_user(NOTE_AGENT)
            self.assertIn("reference_ticket", HelpdeskSearch().get_search_filters())

            self.assertEqual(self.found_as(NOTE_AGENT), set(self.mails.values()))

    def test_reindexing_a_document_leaves_one_row(self):
        mail = self.mails[(self.own_ticket.name, "Sent")]
        for doctype, name in (
            ("HD Ticket", self.own_ticket.name),
            ("Communication", mail),
        ):
            with self.subTest(doctype=doctype):
                self.index.index_doc(doctype, name)
                rows = self.index.sql(
                    "SELECT COUNT(*) AS n FROM search_fts WHERE doc_id = ?",
                    (f"{doctype}:{name}",),
                    read_only=True,
                )
                self.assertEqual(rows[0]["n"], 1)

    def test_requesters_find_emails_on_their_tickets_only(self):
        own = {
            self.mails[(self.own_ticket.name, "Sent")],
            self.mails[(self.own_ticket.name, "Received")],
        }
        for limit in (500, 0):  # exact prefilter, then filtered after the search
            with self.subTest(prefilter_limit=limit), patch(
                "helpdesk.search_sqlite.PREFILTER_LIMIT", limit
            ):
                self.assertEqual(self.found_as(RESTRICTED_USER), own)
                self.assertEqual(
                    self.found_as(OTHER_REQUESTER),
                    {self.mails[(self.other_ticket.name, "Received")]},
                )
