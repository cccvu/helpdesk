# Copyright (c) 2021, Frappe Technologies and Contributors
# See license.txt
import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.knowledge_base import get_article
from helpdesk.test_utils import create_contact, make_agent

KB_CUSTOMER = "kb_visibility_customer@example.com"
KB_AGENT = "kb_visibility_agent@example.com"


class TestHDArticleFeedback(FrappeTestCase):
    def setUp(self):
        self.article = frappe.get_doc(
            {
                "doctype": "HD Article",
                "title": "Test Article",
                "status": "Published",
                "content": "<p>Test content</p>",
            }
        ).insert()

    def tearDown(self):
        frappe.db.delete("HD Article Feedback", {"article": self.article.name})
        frappe.delete_doc("HD Article", self.article.name, force=True)

    def get_counts(self):
        likes = frappe.db.count(
            "HD Article Feedback",
            filters={"article": self.article.name, "feedback": 1},
        )
        dislikes = frappe.db.count(
            "HD Article Feedback",
            filters={"article": self.article.name, "feedback": 2},
        )
        return likes, dislikes

    def test_like_increases_like_count(self):
        self.article.set_feedback(1)
        likes, dislikes = self.get_counts()
        self.assertEqual(likes, 1)
        self.assertEqual(dislikes, 0)

    def test_dislike_increases_dislike_count(self):
        self.article.set_feedback(2)
        likes, dislikes = self.get_counts()
        self.assertEqual(likes, 0)
        self.assertEqual(dislikes, 1)

    def test_like_then_dislike_updates_correctly(self):
        self.article.set_feedback(1)
        likes, dislikes = self.get_counts()
        self.assertEqual(likes, 1)
        self.assertEqual(dislikes, 0)

        # on switching to dislike, like count should reduce and dislike should increase hence set feedback to 2
        self.article.set_feedback(2)
        likes, dislikes = self.get_counts()
        self.assertEqual(likes, 0)
        self.assertEqual(dislikes, 1)

    def test_dislike_then_like_updates_correctly(self):
        self.article.set_feedback(2)
        likes, dislikes = self.get_counts()
        self.assertEqual(likes, 0)
        self.assertEqual(dislikes, 1)

        # switch to like, dislike should reduce and like should increase
        self.article.set_feedback(1)
        likes, dislikes = self.get_counts()
        self.assertEqual(likes, 1)
        self.assertEqual(dislikes, 0)

    def test_same_feedback_does_not_change_count(self):
        self.article.set_feedback(1)
        likes_before, _ = self.get_counts()

        self.article.set_feedback(1)
        likes_after, _ = self.get_counts()

        self.assertEqual(likes_before, likes_after)

    def test_feedback_creates_single_record(self):
        # multiple calls should not create multiple records
        self.article.set_feedback(1)
        self.article.set_feedback(2)
        self.article.set_feedback(1)

        total = frappe.db.count(
            "HD Article Feedback",
            filters={
                "article": self.article.name,
                "user": frappe.session.user,
            },
        )
        self.assertEqual(total, 1)


class TestHDArticleVisibility(FrappeTestCase):
    """Whoever is not an agent sees only published articles."""

    def setUp(self):
        frappe.set_user("Administrator")
        create_contact("KB Customer", KB_CUSTOMER)
        make_agent(KB_AGENT)
        category = frappe.get_doc(
            {"doctype": "HD Article Category", "category_name": "KB Visibility"}
        ).insert(ignore_permissions=True)
        self.published, self.draft = (
            frappe.get_doc(
                {
                    "doctype": "HD Article",
                    "title": f"KB {status}",
                    "status": status,
                    "category": category.name,
                    "content": "<p>Body</p>",
                }
            ).insert(ignore_permissions=True)
            for status in ("Published", "Draft")
        )

    def tearDown(self):
        frappe.set_user("Administrator")

    def readable(self, user):
        return {
            name
            for name in (self.published.name, self.draft.name)
            if frappe.has_permission("HD Article", "read", doc=name, user=user)
        }

    def listed(self, user):
        frappe.set_user(user)
        try:
            return set(
                frappe.get_list(
                    "HD Article",
                    filters={"name": ["in", [self.published.name, self.draft.name]]},
                    pluck="name",
                )
            )
        finally:
            frappe.set_user("Administrator")

    def test_non_agent_reads_only_published_articles(self):
        self.assertEqual(self.readable(KB_CUSTOMER), {self.published.name})
        self.assertEqual(self.listed(KB_CUSTOMER), {self.published.name})

    def test_agent_reads_every_article(self):
        both = {self.published.name, self.draft.name}
        self.assertEqual(self.readable(KB_AGENT), both)
        self.assertEqual(self.listed(KB_AGENT), both)

    def test_status_is_read_from_the_stored_article(self):
        doc = frappe.get_doc("HD Article", self.draft.name)
        doc.status = "Published"
        self.assertFalse(
            frappe.has_permission("HD Article", "read", doc=doc, user=KB_CUSTOMER)
        )

    def test_guest_reads_published_articles_on_the_public_page(self):
        frappe.set_user("Guest")
        self.assertEqual(get_article(self.published.name)["title"], "KB Published")
        with self.assertRaises(frappe.PermissionError):
            get_article(self.draft.name)
