from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api import doc
from helpdesk.api.knowledge_base import create_category
from helpdesk.api.onboarding import get_general_category_id
from helpdesk.helpdesk.doctype.hd_ticket.api import get_navigation_filters
from helpdesk.test_utils import create_user, make_agent, make_ticket
from helpdesk.utils import contact_default_rows

AGENT = "list-group-agent@example.com"
NO_ROLE_USER = "list-group-user@example.com"

CATEGORY_VIEW = {"view_type": "group_by", "group_by_field": "category"}


class TestListGroupBy(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.original_user = frappe.session.user
        frappe.set_user("Administrator")
        make_agent(AGENT)
        create_user(NO_ROLE_USER)

        cls.general = get_general_category_id()
        if not cls.general:
            cls.general = (
                frappe.new_doc("HD Article Category", category_name="General")
                .insert()
                .name
            )
        cls.general_article = (
            frappe.new_doc(
                "HD Article", title="Grouped list article", category=cls.general
            )
            .insert()
            .name
        )
        accounts = create_category("Accounts")
        cls.accounts = accounts["category"]
        cls.accounts_article = accounts["article"]
        frappe.db.set_value(
            "HD Article Category", cls.accounts, "description", "Billing questions"
        )

    def setUp(self):
        frappe.set_user(AGENT)

    def tearDown(self):
        frappe.set_user(self.original_user or "Administrator")

    def get_article_groups(
        self, view=CATEGORY_VIEW, order_by="modified desc", articles=None
    ):
        articles = articles or [self.general_article, self.accounts_article]
        result = doc.get_list_data(
            "HD Article",
            filters=[["name", "in", articles]],
            order_by=order_by,
            view=view,
        )
        return [
            (option["label"], option["value"])
            for option in result["group_by_field"]["options"]
        ]

    def test_link_groups_are_labelled_with_titles(self):
        self.assertEqual(
            self.get_article_groups(),
            [("General", self.general), ("Accounts", self.accounts)],
        )

    def test_general_group_comes_first_in_either_order(self):
        for order_by in ("category asc", "category desc"):
            with self.subTest(order_by=order_by):
                self.assertEqual(
                    self.get_article_groups(order_by=order_by)[0],
                    ("General", self.general),
                )

    def test_view_label_keys_do_not_change_labels(self):
        view = {
            **CATEGORY_VIEW,
            "label_doc": "HD Article Category",
            "label_field": "description",
        }
        self.assertEqual(
            self.get_article_groups(view=view, articles=[self.accounts_article]),
            [("Accounts", self.accounts)],
        )

    def test_link_group_labels_fall_back_to_the_value(self):
        # the title is looked up for shared documents only; an unshared one and an
        # empty title both fall back to the value (the title field is patched, so
        # only the fallback is tested). Rolled back: a share of any category gives
        # the user doctype-level select, which later tests rely on not having.
        frappe.db.savepoint("link_group_fallback")
        self.addCleanup(frappe.db.rollback, save_point="link_group_fallback")
        frappe.set_user("Administrator")
        unshared = frappe.new_doc(
            "HD Article Category", category_name="Unshared group"
        ).insert()
        untitled = frappe.new_doc("HD Article Category", category_name="").insert()
        # published: a user without a role lists only published articles
        articles = {
            category: frappe.new_doc(
                "HD Article",
                title=f"Fallback {category}",
                category=category,
                status="Published",
                content="<p>Fallback</p>",
            )
            .insert()
            .name
            for category in (self.accounts, unshared.name, untitled.name)
        }
        for article in articles.values():
            frappe.share.add("HD Article", article, NO_ROLE_USER, read=1)
        for category in (self.accounts, untitled.name):
            frappe.share.add("HD Article Category", category, NO_ROLE_USER, read=1)

        frappe.set_user(NO_ROLE_USER)
        with mock.patch.object(
            doc, "get_link_title_field", return_value="category_name"
        ):
            groups = self.get_article_groups(articles=list(articles.values()))

        self.assertEqual(
            {value: label for label, value in groups},
            {
                self.accounts: "Accounts",
                unshared.name: unshared.name,
                untitled.name: untitled.name,
            },
        )

    def test_link_groups_to_a_doctype_without_titles_use_the_value(self):
        frappe.set_user("Administrator")
        ticket_type = "List Group Ticket Type"
        if not frappe.db.exists("HD Ticket Type", ticket_type):
            frappe.get_doc({"doctype": "HD Ticket Type", "name": ticket_type}).insert(
                ignore_permissions=True
            )
        ticket = make_ticket(subject="Grouped list type", ticket_type=ticket_type)
        frappe.set_user(AGENT)

        result = doc.get_list_data(
            "HD Ticket",
            filters=[["name", "=", ticket.name]],
            view={"view_type": "group_by", "group_by_field": "ticket_type"},
        )

        self.assertEqual(
            result["group_by_field"]["options"],
            [{"label": ticket_type, "value": ticket_type}],
        )

    def test_data_group_is_labelled_with_its_value(self):
        frappe.set_user("Administrator")
        ticket = make_ticket(subject="Grouped list subject")
        frappe.set_user(AGENT)

        result = doc.get_list_data(
            "HD Ticket",
            filters=[["name", "=", ticket.name]],
            view={
                "view_type": "group_by",
                "group_by_field": "subject",
                "label_doc": "HD Article Category",
                "label_field": "description",
            },
        )

        self.assertEqual(
            result["group_by_field"]["options"],
            [{"label": "Grouped list subject", "value": "Grouped list subject"}],
        )

    def test_link_title_field_follows_select_permission(self):
        self.assertEqual(
            doc.get_link_title_field("HD Article Category"), "category_name"
        )

        frappe.set_user(NO_ROLE_USER)
        self.assertIsNone(doc.get_link_title_field("HD Article Category"))

    def test_link_titles_include_only_readable_documents(self):
        frappe.set_user("Administrator")
        frappe.share.add("HD Article Category", self.accounts, NO_ROLE_USER, read=1)
        frappe.set_user(NO_ROLE_USER)

        titles = doc.get_link_titles(
            "HD Article Category", "category_name", {self.general, self.accounts}
        )

        self.assertEqual(titles, {self.accounts: "Accounts"})

    def test_link_title_field_is_none_without_a_listable_doctype(self):
        frappe.clear_messages()
        for doctype in (None, "", "No Such Doctype"):
            with self.subTest(doctype=doctype):
                self.assertIsNone(doc.get_link_title_field(doctype))
        self.assertEqual(frappe.local.message_log, [])

    def test_link_title_field_is_none_for_single_child_and_virtual_doctypes(self):
        # the guard runs before the permission checks, so a doctype that opts in
        # to titles still gets None; the unpatched meta is the control. The flag
        # is set on the real (cached) meta, so Frappe's own checks still see its
        # permissions.
        meta = frappe.get_meta("HD Article Category")
        self.assertEqual(
            doc.get_link_title_field("HD Article Category"), "category_name"
        )
        for flag in ("issingle", "istable", "is_virtual"):
            with self.subTest(flag=flag), mock.patch.object(meta, flag, 1):
                self.assertIs(frappe.get_meta("HD Article Category"), meta)
                self.assertIsNone(doc.get_link_title_field("HD Article Category"))

    def test_default_contact_rows_stay_unchanged(self):
        expected = list(contact_default_rows)
        view = {"view_type": "group_by", "group_by_field": "status"}

        # whatever default view the site holds, the built-in rows are what's tested
        with mock.patch.object(doc, "default_view_exists", return_value=False):
            doc.get_list_data("Contact", is_default=True, view=view)
            with self.assertRaises(frappe.DoesNotExistError):
                doc.get_list_data(
                    "Contact",
                    is_default=True,
                    view={
                        "view_type": "group_by",
                        "group_by_field": "no_such_table.name",
                    },
                )
            doc.get_list_data("Contact", is_default=True)

        self.assertEqual(contact_default_rows, expected)


AT_ME_USER = "at_me_user@example.com"


class TestAtMeFilters(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.original_user = frappe.session.user
        frappe.set_user("Administrator")
        create_user(AT_ME_USER)

    def setUp(self):
        frappe.set_user(AT_ME_USER)

    def tearDown(self):
        frappe.set_user(self.original_user or "Administrator")

    def test_exact_at_me_matches_one_assignee(self):
        # '%"@me"%' becomes the quoted user, unescaped (issue 184).
        exact = f'%"{AT_ME_USER}"%'
        self.assertEqual(
            doc.handle_at_me_support([["_assign", "LIKE", '%"@me"%']]),
            [["_assign", "LIKE", exact]],
        )
        self.assertEqual(
            doc.handle_at_me_support({"_assign": ["LIKE", '%"@me"%']}),
            {"_assign": ["LIKE", exact]},
        )

    def test_legacy_at_me_on_assign_is_exact(self):
        # The standard views store '%@me%' on _assign: it means "assigned to me".
        exact = f'%"{AT_ME_USER}"%'
        self.assertEqual(
            doc.handle_at_me_support([["_assign", "LIKE", "%@me%"]]),
            [["_assign", "LIKE", exact]],
        )
        self.assertEqual(
            doc.handle_at_me_support([["HD Ticket", "_assign", "LIKE", "%@me%"]]),
            [["HD Ticket", "_assign", "LIKE", exact]],
        )
        self.assertEqual(
            doc.handle_at_me_support({"_assign": ["LIKE", "%@me%"]}),
            {"_assign": ["LIKE", exact]},
        )

    def test_legacy_at_me_forms_elsewhere_still_resolve(self):
        # Other fields keep the loose form; saved views and old frontends send it.
        self.assertEqual(
            doc.handle_at_me_support(
                [["owner", "LIKE", "%@me%"], ["owner", "=", "@me"]]
            ),
            [["owner", "LIKE", f"%{AT_ME_USER}%"], ["owner", "=", AT_ME_USER]],
        )
        self.assertEqual(
            doc.handle_at_me_support({"modified_by": ["LIKE", "%@me%"]}),
            {"modified_by": ["LIKE", f"%{AT_ME_USER}%"]},
        )
        self.assertEqual(
            doc.handle_at_me_support({"owner": "@me", "status": "Open"}),
            {"owner": AT_ME_USER, "status": "Open"},
        )
        self.assertEqual(
            doc.handle_at_me_support([["owner", "in", ["@me", "x@example.com"]]]),
            [["owner", "in", [AT_ME_USER, "x@example.com"]]],
        )


AT_ME_AGENT = "at_me_agent@example.com"
# Contains AT_ME_AGENT, so only the quote anchors keep it out.
AT_ME_LONGER = "xat_me_agent@example.com"


class TestAtMeAssigneeQuery(FrappeTestCase):
    """The resolved `@me` pattern through Frappe's filters on MariaDB, where
    a user ID with `_` must still find its tickets (issue 184)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.original_user = frappe.session.user
        frappe.set_user("Administrator")
        make_agent(AT_ME_AGENT)
        create_user(AT_ME_LONGER)
        cls.mine = make_ticket(subject="Assigned to the @me agent").name
        cls.other = make_ticket(subject="Assigned to a longer email").name
        for name, user in ((cls.mine, AT_ME_AGENT), (cls.other, AT_ME_LONGER)):
            frappe.db.set_value(
                "HD Ticket",
                name,
                "_assign",
                frappe.as_json([user]),
                update_modified=False,
            )

    def setUp(self):
        frappe.set_user(AT_ME_AGENT)

    def tearDown(self):
        frappe.set_user(self.original_user or "Administrator")

    def assigned_to_me(self, pattern):
        filters = doc.handle_at_me_support(
            [
                ["_assign", "LIKE", pattern],
                ["name", "in", [self.mine, self.other]],
            ]
        )
        return frappe.get_list("HD Ticket", filters=filters, pluck="name")

    def test_at_me_on_assign_finds_only_my_ticket(self):
        for pattern in ('%"@me"%', "%@me%"):
            with self.subTest(pattern=pattern):
                self.assertEqual(self.assigned_to_me(pattern), [self.mine])

    def test_the_longer_email_is_found_on_its_own(self):
        # Control: this agent can see the other ticket, so only the pattern
        # kept it out above.
        filters = [["_assign", "LIKE", f'%"{AT_ME_LONGER}"%']]
        filters.append(["name", "in", [self.mine, self.other]])
        self.assertEqual(
            frappe.get_list("HD Ticket", filters=filters, pluck="name"), [self.other]
        )


# Differ only where the first has `_`, which LIKE matches against any character.
EXACT_UNDERSCORE = "e5_a@example.com"
EXACT_X = "e5xa@example.com"
# No User: LIKE matches both agents above.
EXACT_NO_USER = "____@example.com"
EXACT_NO_ROLE = "e5-no-role@example.com"


class TestExactAssigneeFilter(FrappeTestCase):
    """An `_assign` filter on '%"<user>"%' matches that one user exactly in the
    list API, its count included (issue 184)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.original_user = frappe.session.user
        frappe.set_user("Administrator")
        make_agent(EXACT_UNDERSCORE)
        make_agent(EXACT_X)
        create_user(EXACT_NO_ROLE)
        cls.x_ticket = make_ticket(subject="Assigned to the x agent").name
        cls.mine = make_ticket(subject="Assigned to the _ agent").name
        cls.unassigned = make_ticket(subject="Assigned to nobody").name
        cls.invalid = make_ticket(subject="Unparsable assignees").name
        for name, value in (
            (cls.x_ticket, frappe.as_json(["e5-other@example.com", EXACT_X])),
            (cls.mine, frappe.as_json([EXACT_UNDERSCORE])),
            (cls.unassigned, None),
            # LIKE finds it for the `_` agent, but it holds no assignee list
            (cls.invalid, f'["{EXACT_UNDERSCORE}"'),
        ):
            frappe.db.set_value(
                "HD Ticket", name, "_assign", value, update_modified=False
            )
        cls.scope = [cls.x_ticket, cls.mine, cls.unassigned, cls.invalid]

    def setUp(self):
        frappe.set_user("Administrator")

    def tearDown(self):
        frappe.set_user(self.original_user or "Administrator")

    def listed(self, filters):
        result = doc.get_list_data("HD Ticket", filters=filters, page_length=50)
        names = sorted(row["name"] for row in result["data"])
        self.assertEqual(result["total_count"], len(names))
        return names

    def shapes(self, operator, user):
        pattern = f'%"{user}"%'
        return {
            "list": [["_assign", operator, pattern], ["name", "in", self.scope]],
            "dict": {"_assign": [operator, pattern], "name": ["in", self.scope]},
            "doctype": [
                ["HD Ticket", "_assign", operator, pattern],
                ["HD Ticket", "name", "in", self.scope],
            ],
        }

    def test_like_alone_would_match_the_other_agent(self):
        # Control: the wildcard is real, so the next test proves the fix.
        filters = [
            ["_assign", "like", f'%"{EXACT_UNDERSCORE}"%'],
            ["name", "in", self.scope],
        ]
        self.assertIn(
            self.x_ticket, frappe.get_list("HD Ticket", filters=filters, pluck="name")
        )

    def test_underscore_does_not_match_another_character(self):
        for shape, filters in self.shapes("LIKE", EXACT_UNDERSCORE).items():
            with self.subTest(shape=shape):
                self.assertEqual(self.listed(filters), [self.mine])

    def test_the_assignee_finds_their_ticket(self):
        for user, ticket in (
            (EXACT_X, self.x_ticket),
            (EXACT_X.upper(), self.x_ticket),
            (EXACT_UNDERSCORE, self.mine),
            (EXACT_UNDERSCORE.upper(), self.mine),
        ):
            for shape, filters in self.shapes("like", user).items():
                with self.subTest(user=user, shape=shape):
                    self.assertEqual(self.listed(filters), [ticket])

    def test_not_like_is_the_complement(self):
        for user, assigned in ((EXACT_UNDERSCORE, self.mine), (EXACT_X, self.x_ticket)):
            expected = sorted(set(self.scope) - {assigned})
            for shape, filters in self.shapes("not like", user).items():
                with self.subTest(user=user, shape=shape):
                    self.assertEqual(self.listed(filters), expected)

    def test_at_me_is_exact(self):
        for user, expected in (
            (EXACT_X, [self.x_ticket]),
            (EXACT_UNDERSCORE, [self.mine]),
        ):
            frappe.set_user(user)
            for pattern in ('%"@me"%', "%@me%"):
                filters = [["_assign", "LIKE", pattern], ["name", "in", self.scope]]
                with self.subTest(user=user, pattern=pattern):
                    self.assertEqual(self.listed(filters), expected)

    def test_an_existing_name_filter_still_narrows(self):
        for names, expected in (([self.unassigned], []), ([self.mine], [self.mine])):
            filters = [
                ["_assign", "like", f'%"{EXACT_UNDERSCORE}"%'],
                ["name", "in", names],
            ]
            with self.subTest(names=names):
                self.assertEqual(self.listed(filters), expected)

    def test_exact_conditions_combine_with_and(self):
        def condition(operator, user):
            return ["_assign", operator, f'%"{user}"%']

        for conditions, expected in (
            ([condition("like", EXACT_UNDERSCORE), condition("like", EXACT_X)], []),
            (
                [condition("like", EXACT_UNDERSCORE), condition("not like", EXACT_X)],
                [self.mine],
            ),
            (
                [
                    condition("like", EXACT_UNDERSCORE),
                    condition("not like", EXACT_NO_USER),
                ],
                [self.mine],
            ),
            (
                [
                    condition("not like", EXACT_UNDERSCORE),
                    condition("like", EXACT_NO_USER),
                ],
                [],
            ),
        ):
            with self.subTest(conditions=conditions):
                filters = [*conditions, ["name", "in", self.scope]]
                self.assertEqual(self.listed(filters), expected)

    def test_a_name_that_is_no_user_holds_no_one(self):
        # Control: LIKE alone matches both agents' tickets.
        filters = [
            ["_assign", "like", f'%"{EXACT_NO_USER}"%'],
            ["name", "in", self.scope],
        ]
        self.assertEqual(
            sorted(frappe.get_list("HD Ticket", filters=filters, pluck="name")),
            sorted([self.x_ticket, self.mine, self.invalid]),
        )
        for operator, expected in (("like", []), ("not like", sorted(self.scope))):
            for shape, filters in self.shapes(operator, EXACT_NO_USER).items():
                with self.subTest(operator=operator, shape=shape):
                    self.assertEqual(self.listed(filters), expected)

    def test_a_plain_name_needs_no_lookup(self):
        # LIKE is already exact for it, so the filters pass through unchanged.
        for operator in ("like", "not like"):
            for shape, filters in self.shapes(operator, EXACT_X).items():
                with self.subTest(operator=operator, shape=shape):
                    self.assertIs(
                        doc.handle_exact_assign_filter(filters, "HD Ticket"), filters
                    )
        lookup = mock.patch.object(
            doc, "_names_assigned_exactly", wraps=doc._names_assigned_exactly
        )
        with lookup as names:
            self.listed(self.shapes("like", EXACT_X)["list"])
            names.assert_not_called()
            self.listed(self.shapes("like", EXACT_UNDERSCORE)["list"])
            names.assert_called_once_with("HD Ticket", EXACT_UNDERSCORE)

    def test_the_lookup_needs_read_permission(self):
        frappe.set_user(EXACT_NO_ROLE)
        with self.assertRaises(frappe.PermissionError):
            doc._names_assigned_exactly("HD Ticket", EXACT_UNDERSCORE)

    def test_navigation_steps_through_the_same_tickets(self):
        for user, pattern in (
            ("Administrator", f'%"{EXACT_UNDERSCORE}"%'),
            (EXACT_UNDERSCORE, "%@me%"),
        ):
            frappe.set_user(user)
            view = frappe.get_doc(
                {
                    "doctype": "HD View",
                    "label": "Exact assignee navigation",
                    "dt": "HD Ticket",
                    "user": user,
                    "filters": frappe.as_json([["_assign", "like", pattern]]),
                }
            ).insert(ignore_permissions=True)
            filters = get_navigation_filters(self.unassigned, view.name)
            filters.append(["name", "in", self.scope])
            with self.subTest(user=user):
                self.assertEqual(
                    frappe.get_list("HD Ticket", filters=filters, pluck="name"),
                    [self.mine],
                )

    def test_loose_values_are_left_as_they_are(self):
        for value in ("%e5_a%", '%"e5%_a"%', '%""%', '"e5_a@example.com"'):
            filters = [["_assign", "like", value]]
            with self.subTest(value=value):
                self.assertIs(
                    doc.handle_exact_assign_filter(filters, "HD Ticket"), filters
                )
        # A condition on another doctype is that doctype's to resolve.
        filters = [["ToDo", "_assign", "like", f'%"{EXACT_UNDERSCORE}"%']]
        self.assertIs(doc.handle_exact_assign_filter(filters, "HD Ticket"), filters)
        filters = {"status": "Open"}
        self.assertIs(doc.handle_exact_assign_filter(filters, "HD Ticket"), filters)

    def test_unparsable_assignees_hold_no_one(self):
        for value in (None, "", "not json", "{}", '"e5xa@example.com"', "[1, null]"):
            with self.subTest(value=value):
                self.assertEqual(doc._assignees(value), set())
        self.assertEqual(doc._assignees('["E5xa@Example.com"]'), {EXACT_X})
