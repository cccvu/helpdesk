import json
import random
import time
from unittest import mock

import frappe
import html5lib.treebuilders.base
from bleach._vendor.html5lib.treebuilders import base as bleach_treebuilders
from frappe.model.docstatus import DocStatus
from frappe.tests.utils import FrappeTestCase
from frappe.utils.html_utils import sanitize_html
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from helpdesk.extends import document
from helpdesk.extends.document import (
    CLASS_SEPARATOR,
    DROP_MARKUP_DATA,
    MAX_MARKUP_ATTRIBUTES,
    MAX_MARKUP_DEPTH,
    MAX_MARKUP_ELEMENTS,
    QUILL_EMBED_CLASSES,
    MarkupLimitError,
    _markup_shape,
    _sanitize_doc,
    _text,
    check_markup,
    check_markup_shape,
    drop_markup_data,
    iter_elements,
    parse_fragment,
    sanitize_html_fields,
    sanitize_json_html,
    sanitize_markup,
)
from helpdesk.test_utils import make_mention_html, make_ticket

# Two values Frappe v15's sanitize_html returns unchanged: one parses as JSON,
# one is a single comment to BeautifulSoup but a live <img> to a browser.
JSON_SHAPED = '["<img src=\\"x\\" onerror=\\"1\\">"]'
COMMENT_SHAPED = "<!--><img src=x onerror=1>-->"
# The same tagless payload behind Frappe's "<!-- markdown -->" sentinel, which is
# attacker-controllable content, not a trusted field marker (issue 251).
MARKDOWN_SHAPED = "<!-- markdown --><!--><img src=x onerror=1>-->"
HOSTILE = (JSON_SHAPED, COMMENT_SHAPED, MARKDOWN_SHAPED)

# An Outlook reply as it arrives: conditional comments, a style block, layout
# tables, inline styles, a cid: image and the quoted thread, plus planted markup.
OUTLOOK_REPLY = (
    "<html><head>"
    '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
    '<meta http-equiv="refresh" content="0;url=https://example.com/">'
    "<!--[if gte mso 9]><xml><o:OfficeDocumentSettings><o:AllowPNG/>"
    "</o:OfficeDocumentSettings></xml><![endif]-->"
    "<style><!-- p.MsoNormal {margin:0in; font-family:Calibri} --></style>"
    '<base href="https://example.com/">'
    "<script>alert(1)</script>"
    '</head><body lang="EN-US"><div class="WordSection1">'
    '<p class="MsoNormal" style="color:#1F497D">The lab is booked.<o:p></o:p></p>'
    '<table border="0" cellpadding="0" cellspacing="0" width="600" '
    'style="border-collapse:collapse"><tr>'
    '<td valign="top" style="padding:0in 5.4pt">Room</td>'
    '<td bgcolor="#F2F2F2" onclick="alert(1)">'
    '<a href="https://example.com/lab" onmouseover="alert(1)">Lab 4</a></td>'
    "</tr></table>"
    '<p class="MsoNormal"><img src="cid:image001.png@01DA0000.00000000" '
    'width="120" height="40" alt="Logo" onerror="alert(1)">'
    '<a href="javascript:alert(1)">Unsubscribe</a> '
    '<a href="mailto:help@example.com">Help</a></p>'
    '<iframe src="https://example.com/"></iframe>'
    '<object data="https://example.com/x"></object>'
    "<!--><img src=x onerror=alert(1)>-->"
    '<div id="appendonsend"></div><hr>'
    '<div id="divRplyFwdMsg"><b>From:</b> Ann Lee</div>'
    '<blockquote style="margin:0 0 0 .8ex;border-left:1px solid #ccc">'
    '<p class="MsoNormal">Can we book the lab?</p></blockquote>'
    "</div></body></html>"
)


class TestSanitizeHtmlFields(FrappeTestCase):
    def assertInert(self, value):
        self.assertNotIn("onerror", value)
        self.assertIn("<img", value)

    def _assert_field_sanitized(self, doctype, field, **extra):
        for payload in HOSTILE:
            with self.subTest(doctype=doctype, field=field, payload=payload):
                doc = frappe.get_doc({"doctype": doctype, field: payload, **extra})
                sanitize_html_fields(doc)
                self.assertInert(doc.get(field))

    # Rich-text (Text Editor) fields /app renders as HTML.
    def test_hd_ticket_description(self) -> None:
        self._assert_field_sanitized("HD Ticket", "description", subject="x")

    def test_hd_ticket_comment_content(self) -> None:
        self._assert_field_sanitized("HD Ticket Comment", "content")

    def test_hd_article_content(self) -> None:
        self._assert_field_sanitized("HD Article", "content", title="x")

    def test_hd_saved_reply_message(self) -> None:
        self._assert_field_sanitized("HD Saved Reply", "message", name="x")

    # Data / Small Text fields, the same v15 gap (issue 251, comment 1).
    def test_hd_ticket_subject_data_field(self) -> None:
        self._assert_field_sanitized("HD Ticket", "subject", description="x")

    def test_user_email_signature(self) -> None:
        self._assert_field_sanitized(
            "User", "email_signature", email="sig@example.com", first_name="Sig"
        )

    def test_communication_content_subject_and_sender(self) -> None:
        for field in ("content", "subject", "sender_full_name"):
            self._assert_field_sanitized(
                "Communication",
                field,
                communication_type="Communication",
                communication_medium="Email",
                sender="s@example.com",
            )

    def test_markdown_sentinel_does_not_bypass_sanitization(self) -> None:
        # The "<!-- markdown -->" sentinel must not let a tagless payload skip the
        # hook. sanitize_html keeps HTML comments, so a genuine markdown field is
        # still detected as markdown after sanitization (issue 251).
        doc = frappe.get_doc({"doctype": "HD Saved Reply", "message": MARKDOWN_SHAPED})
        sanitize_html_fields(doc)
        self.assertInert(doc.message)
        self.assertIn("<!-- markdown -->", doc.message)

    def test_plain_text_is_kept(self) -> None:
        for value in ("a < b, <3 and <= 2", "Thanks & regards, 5 > 4"):
            with self.subTest(value=value):
                doc = frappe.get_doc(
                    {"doctype": "HD Ticket", "subject": value, "description": value}
                )
                sanitize_html_fields(doc)
                self.assertEqual(doc.subject, value)
                self.assertEqual(doc.description, value)

    def test_safe_html_is_kept(self) -> None:
        value = "<p>Hi <b>there</b></p>"
        doc = frappe.get_doc(
            {"doctype": "HD Ticket", "description": value, "subject": "x"}
        )
        sanitize_html_fields(doc)
        self.assertEqual(doc.description, value)

    def test_code_fields_are_left_alone(self) -> None:
        # A Code field (HD Form Script.script) is JavaScript, not HTML; Frappe
        # skips it and so must we, or every script would be mangled.
        payload = "if (a < b) { doc.set('<x>', 1); }"
        doc = frappe.get_doc(
            {"doctype": "HD Form Script", "dt": "HD Ticket", "script": payload}
        )
        sanitize_html_fields(doc)
        self.assertEqual(doc.script, payload)

    def test_list_value_for_a_controller_converted_field_saves(self) -> None:
        # HD Saved Reply's validate turns an actions list into JSON text; the
        # hook runs first and must not refuse the list (the Settings UI sends one).
        doc = frappe.get_doc(
            {
                "doctype": "HD Saved Reply",
                "title": "sanitize-hook-list-test",
                "message": COMMENT_SHAPED,
                "actions": [],
            }
        ).insert(ignore_permissions=True)
        self.assertInert(frappe.db.get_value("HD Saved Reply", doc.name, "message"))
        self.assertEqual(
            frappe.db.get_value("HD Saved Reply", doc.name, "actions"), "[]"
        )

    def test_non_empty_list_value_for_a_controller_converted_field_saves(
        self,
    ) -> None:
        actions = [
            {"action_type": "Set Priority", "value": "High"},
            {"action_type": "Add Comment", "value": "<p>Escalated</p>"},
        ]
        doc = frappe.get_doc(
            {
                "doctype": "HD Saved Reply",
                "title": "sanitize-hook-list-items-test",
                "message": COMMENT_SHAPED,
                "actions": actions,
            }
        ).insert(ignore_permissions=True)
        self.assertInert(frappe.db.get_value("HD Saved Reply", doc.name, "message"))
        stored = frappe.db.get_value("HD Saved Reply", doc.name, "actions")
        self.assertEqual(json.loads(stored), actions)

    def test_non_string_value_in_a_read_only_field_is_sanitized(self) -> None:
        # A save stores a Read Only field's non-string value as its text
        # (get_valid_dict's cstr), so the hook sanitizes that text too.
        doc = frappe.get_doc(
            {
                "doctype": "ToDo",
                "description": "sanitize-hook-read-only-test",
                "assigned_by_full_name": {"name": COMMENT_SHAPED},
            }
        ).insert(ignore_permissions=True)
        self.assertInert(frappe.db.get_value("ToDo", doc.name, "assigned_by_full_name"))

    def test_insert_runs_the_hook(self) -> None:
        # End to end: the registered "*" hook sanitizes on insert.
        doc = frappe.get_doc(
            {
                "doctype": "HD Saved Reply",
                "name": "sanitize-hook-test",
                "title": "sanitize-hook-test",
                "message": COMMENT_SHAPED,
            }
        ).insert(ignore_permissions=True)
        self.assertInert(frappe.db.get_value("HD Saved Reply", doc.name, "message"))

    def test_a_real_mail_body_is_stored_safe_and_intact(self) -> None:
        # Through save(), Frappe's own _sanitize_content pass included.
        self.addCleanup(frappe.db.rollback)
        comm = frappe.get_doc(
            {
                "doctype": "Communication",
                "communication_type": "Communication",
                "communication_medium": "Email",
                "sent_or_received": "Received",
                "sender": "ann@example.com",
                "subject": "Lab booking",
                "content": "<p>placeholder</p>",
            }
        ).insert(ignore_permissions=True)
        comm.content = OUTLOOK_REPLY
        comm.save(ignore_permissions=True)
        stored = frappe.db.get_value("Communication", comm.name, "content")
        for kept in (
            "<!--[if gte mso 9]",
            "<style>",
            "p.MsoNormal {margin:0in; font-family:Calibri}",
            '<p class="MsoNormal" style="color:#1F497D',
            "The lab is booked.",
            '<table border="0" cellpadding="0" cellspacing="0" width="600"',
            "border-collapse:collapse",
            '<td bgcolor="#F2F2F2">',
            '<a href="https://example.com/lab">Lab 4</a>',
            '<img src="cid:image001.png@01DA0000.00000000"',
            '<a href="mailto:help@example.com">Help</a>',
            '<div id="appendonsend"></div>',
            "<blockquote",
            "Can we book the lab?",
        ):
            with self.subTest(kept=kept):
                self.assertIn(kept, stored)
        for dropped in (
            "onclick",
            "onmouseover",
            "onerror",
            "javascript:",
            "http-equiv",
            "<script",
            "<base",
            "<iframe",
            "<object",
        ):
            with self.subTest(dropped=dropped):
                self.assertNotIn(dropped, stored)

    # Quill makes an embed of any element with one of these classes, whatever
    # its tag, and splits class names on U+FEFF too (issue 309).
    def test_quill_embed_classes_are_dropped(self) -> None:
        video = '<img class="ql-video" src="https://example.com/v">'
        for html, expected in {
            f"<p>{video}</p>": '<p><img src="https://example.com/v"></p>',
            '<p><img class="a ql-video b" src="https://example.com/v"></p>': (
                '<p><img class="a b" src="https://example.com/v"></p>'
            ),
            '<div class="ql-video">x</div>': "<div>x</div>",
            '<p>before<span class="ql-formula">x</span>after</p>': (
                "<p>before<span>x</span>after</p>"
            ),
            '<div class="ql-align-center ql-formula">x</div>': (
                '<div class="ql-align-center">x</div>'
            ),
            '<p><span class="ql-&#118;ideo">x</span></p>': "<p><span>x</span></p>",
            '<p><span class="x\ufeffql-video">a</span></p>': (
                '<p><span class="x">a</span></p>'
            ),
            '<p><span class="x&#65279;ql-formula y">a</span></p>': (
                '<p><span class="x y">a</span></p>'
            ),
            '<p><span class="x\x1cql-video">a</span></p>': (
                '<p><span class="x">a</span></p>'
            ),
            f'<p><span class="x\ufeffmention">{ENCODED_IMG}</span></p>': (
                f'<p><span class="x">{ENCODED_IMG}</span></p>'
            ),
            f'<p><span class="x&#65279;mention">{ENCODED_IMG}</span></p>': (
                f'<p><span class="x">{ENCODED_IMG}</span></p>'
            ),
        }.items():
            with self.subTest(html=html):
                cleaned = drop_markup_data(html)
                self.assertEqual(cleaned, expected)
                self.assertIs(drop_markup_data(cleaned), cleaned)

    def test_other_quill_classes_are_kept_exactly(self) -> None:
        mention = f"<p>{make_mention_html('agent@example.com', 'Ann Lee')} hi</p>"
        for html in (
            mention,
            QUILL_MENTION,
            '<p class="ql-align-center">a</p><p class="ql-indent-1">b</p>'
            '<p class="ql-direction-rtl  ql-align-right">c</p>',
            '<p><span class="ql-videos">ql-video</span></p>',
        ):
            with self.subTest(html=html):
                self.assertIs(drop_markup_data(html), html)

    def test_quill_embed_classes_are_dropped_on_save(self) -> None:
        html = (
            '<p><img class="ql-video" src="https://example.com/v">before'
            '<span class="ql-formula">x</span>after'
            f'<span class="x\ufeffmention">{ENCODED_IMG}</span></p>'
        )
        expected = (
            '<p><img src="https://example.com/v">before<span>x</span>after'
            f'<span class="x">{ENCODED_IMG}</span></p>'
        )
        ticket = frappe.get_doc(
            {"doctype": "HD Ticket", "subject": "x", "description": html}
        )
        comment = frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "HD Ticket",
                "content": html,
            }
        )
        for doc, field in ((ticket, "description"), (comment, "content")):
            with self.subTest(doctype=doc.doctype):
                sanitize_html_fields(doc)
                self.assertEqual(doc.get(field), expected)

    def test_quill_embed_classes_are_not_stored(self) -> None:
        # Through the whole save, Frappe's own _sanitize_content pass included.
        self.addCleanup(frappe.db.rollback)
        ticket = make_ticket(
            subject="quill embed classes",
            description=(
                '<p><img class="ql-video" src="https://example.com/v">before'
                '<span class="ql-formula">x</span>after'
                f'<span class="x\ufeffmention">{ENCODED_IMG}</span></p>'
            ),
        )
        stored = frappe.get_doc("HD Ticket", ticket.name).description
        for name in ("ql-video", "ql-formula", "mention"):
            self.assertNotIn(name, stored)
        self.assertIn('src="https://example.com/v"', stored)
        self.assertIn("after", stored)


# Values that are markup only once the browser decodes them: in data-* attributes
# Frappe's mention blot reads (data-value, data-label as Helpdesk's own mentions
# write it, data-denotation-char), and in a mention's text, which the blot falls
# back to. sanitize_html keeps all four as they are, entity-encoded.
ENCODED_IMG = "&lt;img src=x onerror=alert(1)&gt;"
MENTION_DATA = {
    "data-value": f'<span class="mention" data-id="a@b.c" data-value="{ENCODED_IMG}">@x</span>',
    "data-label": (
        f'<span class="mention" data-type="mention" data-id="a@b.c" '
        f'data-label="{ENCODED_IMG}">@x</span>'
    ),
    "data-denotation-char": (
        f'<span class="mention" data-id="a@b.c" data-value="x" '
        f'data-denotation-char="{ENCODED_IMG}">@x</span>'
    ),
}
MENTION_TEXT = f'<p><span class="mention">{ENCODED_IMG}</span></p>'
# Frappe's own Text Editor writes its mentions like this.
QUILL_MENTION = (
    '<p><span class="mention" data-index="0" data-denotation-char="@" '
    'data-id="a@b.c" data-value="Ann Lee"><span contenteditable="false">'
    '<span class="ql-mention-denotation-char">@</span>Ann Lee</span></span> hi</p>'
)


def assert_no_live_mention_markup(test, html):
    """Re-parse html as a browser does (HTML5, foreign content, references
    decoded): no data-* value anywhere, and no mention's text, holds markup,
    and no element keeps a Quill embed class (class names split as Quill does)."""
    for element in iter_elements(parse_fragment(html)):
        for name, value in element.attrib.items():
            if name.rsplit("}", 1)[-1].startswith("data-"):
                test.assertNotRegex(value, "[<>]", html)
        classes = set(CLASS_SEPARATOR.split(element.get("class") or ""))
        test.assertFalse(classes & QUILL_EMBED_CLASSES, html)
        if "mention" in classes:
            test.assertNotRegex(_text(element), "[<>]", html)


# Shapes a raw-substring check or Python's html.parser missed: the class spelled
# with a character reference, and mentions inside SVG and MathML, whose content
# a browser parses as foreign content (HTML inside an SVG title or MathML mtext;
# a foreign style's text decoded).
BYPASSES = {
    "decimal reference": f'<p><span class="&#109;ention">{ENCODED_IMG}</span></p>',
    "hex reference": f'<p><span class="&#x6d;ention x">{ENCODED_IMG}</span></p>',
    "partial reference": f'<p><span class="men&#116;ion">{ENCODED_IMG}</span></p>',
    "svg title data": (
        f'<svg><title><span class="mention" data-value="{ENCODED_IMG}">@x</span>'
        "</title></svg>"
    ),
    "svg title text": (
        f'<svg><title><a class="mention">{ENCODED_IMG}</a></title></svg>'
    ),
    "svg desc text": (
        f'<svg><desc><span class="mention">{ENCODED_IMG}</span></desc></svg>'
    ),
    "svg style text": (
        f'<span class="mention"><svg><style>{ENCODED_IMG}</style></svg></span>'
    ),
    "math style text": (
        f'<span class="mention"><math><style>{ENCODED_IMG}</style></math></span>'
    ),
    "mtext data": (
        f'<math><mtext><span class="mention" data-label="{ENCODED_IMG}">@x</span>'
        "</mtext></math>"
    ),
}


class TestDropMarkupData(FrappeTestCase):
    def test_no_shape_keeps_live_mention_markup(self) -> None:
        for label, payload in {
            **BYPASSES,
            **MENTION_DATA,
            "text": MENTION_TEXT,
        }.items():
            with self.subTest(label):
                doc = frappe.get_doc(
                    {"doctype": "HD Ticket", "subject": "x", "description": payload}
                )
                sanitize_html_fields(doc)
                assert_no_live_mention_markup(self, doc.description)

    def test_comment_content_is_defused_though_its_controller_sanitizes(self) -> None:
        # Comment.content has ignore_xss_filter, and /app's timeline loads every
        # comment into a mention-enabled editor for every viewer.
        for label, payload in {"text": MENTION_TEXT, **BYPASSES}.items():
            with self.subTest(label):
                doc = frappe.get_doc(
                    {
                        "doctype": "Comment",
                        "comment_type": "Comment",
                        "reference_doctype": "HD Ticket",
                        "content": payload,
                    }
                )
                sanitize_html_fields(doc)
                assert_no_live_mention_markup(self, doc.content)
        real = f"<p>{make_mention_html('agent@example.com', 'Ann Lee')} hi</p>"
        doc = frappe.get_doc(
            {"doctype": "Comment", "comment_type": "Comment", "content": real}
        )
        sanitize_html_fields(doc)
        self.assertEqual(doc.content, real)

    def test_markup_in_a_mention_data_attribute_is_dropped(self) -> None:
        for attribute, payload in MENTION_DATA.items():
            with self.subTest(attribute=attribute):
                doc = frappe.get_doc(
                    {"doctype": "HD Ticket", "subject": "x", "description": payload}
                )
                sanitize_html_fields(doc)
                self.assertNotIn(attribute + "=", doc.description)
                self.assertNotIn("&lt;img", doc.description)
                self.assertIn('class="mention"', doc.description)
                self.assertIn("@x", doc.description)

    def test_markup_in_a_mention_text_loses_the_mention_class(self) -> None:
        doc = frappe.get_doc({"doctype": "HD Ticket Comment", "content": MENTION_TEXT})
        sanitize_html_fields(doc)
        self.assertNotIn("mention", doc.content)
        # Kept as text, which the editor shows as typed.
        self.assertIn(ENCODED_IMG, doc.content)

    def test_markup_in_any_data_attribute_is_dropped(self) -> None:
        html = f'<p data-note="{ENCODED_IMG}" data-x="1">hi</p>'
        self.assertEqual(drop_markup_data(html), '<p data-x="1">hi</p>')
        self.assertEqual(drop_markup_data('<p data-note="a > b">hi</p>'), "<p>hi</p>")

    def test_a_mention_keeps_its_other_classes(self) -> None:
        html = f'<span class="x mention y">{ENCODED_IMG}</span>'
        self.assertEqual(
            drop_markup_data(html), f'<span class="x y">{ENCODED_IMG}</span>'
        )

    def test_real_mentions_are_kept_exactly(self) -> None:
        helpdesk = f"<p>{make_mention_html('agent@example.com', 'Ann Lee')} hi</p>"
        for html in (helpdesk, QUILL_MENTION):
            with self.subTest(html=html):
                self.assertEqual(drop_markup_data(html), html)
                doc = frappe.get_doc(
                    {"doctype": "HD Ticket", "subject": "x", "description": html}
                )
                sanitize_html_fields(doc)
                self.assertEqual(doc.description, html)

    def test_the_rest_of_a_changed_value_is_written_as_it_was(self) -> None:
        # Attribute order, void elements and text survive the rewrite.
        real = make_mention_html("agent@example.com", "Ann Lee")
        html = (
            f'<p>{real}<br><img src="x" alt="a">'
            f'<span data-note="{ENCODED_IMG}">Café &amp; co</span></p>'
        )
        self.assertEqual(
            drop_markup_data(html),
            f'<p>{real}<br><img src="x" alt="a"><span>Café &amp; co</span></p>',
        )

    def test_a_mention_is_checked_on_its_text_content(self) -> None:
        # Its descendants' text and tails count; its own tail and a comment's
        # text don't, as in the browser's textContent.
        for html, expected in {
            f'<span class="mention"><b>x</b>{ENCODED_IMG}</span>': (
                f"<span><b>x</b>{ENCODED_IMG}</span>"
            ),
            f'<span class="mention"><b><i>{ENCODED_IMG}</i></b></span>': (
                f"<span><b><i>{ENCODED_IMG}</i></b></span>"
            ),
            f'<span class="mention"><!--c-->{ENCODED_IMG}</span>': (
                f"<span><!--c-->{ENCODED_IMG}</span>"
            ),
            f'<span class="mention"><span class="mention">{ENCODED_IMG}</span></span>': (
                f"<span><span>{ENCODED_IMG}</span></span>"
            ),
            f'<p><span class="mention">@a</span>{ENCODED_IMG}</p>': None,
            '<span class="mention"><!--<x>-->@a</span>': None,
        }.items():
            with self.subTest(html=html):
                self.assertEqual(drop_markup_data(html), expected or html)

    def test_nested_mentions_scan_each_text_once(self) -> None:
        # Untrusted input: the check stays linear however deep mentions nest.
        depth, text = MAX_MARKUP_DEPTH - 12, "a" * 20_000
        opening = '<span class="mention">' * depth
        html = f"<p>{opening}{text}{'</span>' * depth}</p>"
        with mock.patch.object(
            document, "DECODED_MARKUP", wraps=document.DECODED_MARKUP
        ) as pattern:
            self.assertIs(drop_markup_data(html), html)
        scanned = sum(len(call.args[0]) for call in pattern.search.call_args_list)
        self.assertLessEqual(scanned, len(text))

    def test_html_that_never_settles_is_stored_with_every_tag_escaped(self) -> None:
        html = '<p><img src="x" alt="a">hi</p>'
        with mock.patch.object(document, "_defuse", return_value=True):
            cleaned = drop_markup_data(html)
        self.assertEqual(
            cleaned, sanitize_html(html, always_sanitize=True, disallowed_tags="*")
        )
        self.assertNotIn("<", cleaned)

    def test_an_inserted_comment_is_stored_sanitized(self) -> None:
        # Comment.validate keeps the mention class, so only the hook drops it.
        self.addCleanup(frappe.db.rollback)
        ticket = make_ticket(subject="comment insert")
        comment = frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "HD Ticket",
                "reference_name": ticket.name,
                "content": f'<p><img src="x" onerror="alert(1)"></p>{MENTION_TEXT}',
            }
        ).insert(ignore_permissions=True)
        stored = frappe.db.get_value("Comment", comment.name, "content")
        self.assertNotIn('onerror="', stored)
        self.assertNotIn("mention", stored)
        self.assertIn('<img src="x">', stored)
        self.assertIn(ENCODED_IMG, stored)

    def test_an_image_source_needs_a_web_scheme(self) -> None:
        # The editor's image viewer opens a stored src as a link.
        self.addCleanup(frappe.db.rollback)
        ticket = make_ticket(subject="image sources")
        dropped = (
            "javascript:x()",
            "JaVaScRiPt:x()",
            "java&#x09;script:x()",
            "&#106;avascript:x()",
            " javascript:x()",
            "vbscript:x()",
            "data:text/html;base64,eA==",
            "data:image/svg+xml;base64,eA==",
        )
        kept = ("/files/kept.png", "https://example.com/kept.png")
        content = "".join(f'<p><img src="{src}"></p>' for src in dropped + kept)
        comment = frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "HD Ticket",
                "reference_name": ticket.name,
                "content": content,
            }
        ).insert(ignore_permissions=True)
        stored = frappe.db.get_value("Comment", comment.name, "content")
        self.assertEqual(stored.count("src="), len(kept))
        for src in kept:
            self.assertIn(f'src="{src}"', stored)

    def test_text_without_markup_in_a_mention_or_data_is_kept(self) -> None:
        for html in (
            '<p data-x="a &amp; b">x</p>',
            '<span class="mention">@a &amp; b</span>',
            "<p>a &lt; b, no data attribute</p>",
            "<p>a mention of mentions</p>",
        ):
            with self.subTest(html=html):
                self.assertIs(drop_markup_data(html), html)


def _json_escaped(text):
    """text with "<" and ">" written as JSON escapes, as JSON.stringify can."""
    return text.replace("<", chr(92) + "u003c").replace(">", chr(92) + "u003e")


HEADER = '<span class="h4"><b>Reports &amp; Masters</b></span>'


def workspace_content(*texts):
    return json.dumps(
        [
            {"id": f"b{i}", "type": "paragraph", "data": {"text": text, "col": 12}}
            for i, text in enumerate(texts)
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    )


class TestSanitizeJsonHtml(FrappeTestCase):
    def test_escaped_markup_in_a_workspace_block_is_sanitized(self) -> None:
        content = _json_escaped(workspace_content("<img src=x onerror=alert(1)>"))
        self.assertNotIn("<", content)  # MARKUP would not see it
        doc = frappe.get_doc(
            {"doctype": "Workspace", "title": "x", "label": "x", "content": content}
        )
        sanitize_html_fields(doc)
        text = json.loads(doc.content)[0]["data"]["text"]
        self.assertIn("<img", text)
        self.assertNotIn("onerror", text)

    def test_quotes_and_safe_markup_are_kept(self) -> None:
        # Sanitizing the JSON text as HTML wrote class="h4" as class='"h4"'.
        content = workspace_content(HEADER, "Plain text, a < b", "Café")
        doc = frappe.get_doc(
            {"doctype": "Workspace", "title": "x", "label": "x", "content": content}
        )
        sanitize_html_fields(doc)
        self.assertEqual(doc.content, content)
        self.assertEqual(json.loads(doc.content)[0]["data"]["text"], HEADER)

    def test_only_the_strings_with_markup_change(self) -> None:
        content = workspace_content(HEADER, "<b onclick=x>bold</b>", "Café")
        cleaned = json.loads(sanitize_json_html(content))
        self.assertEqual(
            [block["data"]["text"] for block in cleaned],
            [HEADER, "<b>bold</b>", "Café"],
        )

    def test_escaped_markup_in_a_saved_list_filter_is_sanitized(self) -> None:
        filters = _json_escaped(
            json.dumps([["HD Ticket", "<img src=x onerror=alert(1)>", "=", "1"]])
        )
        doc = frappe.get_doc(
            {
                "doctype": "List Filter",
                "reference_doctype": "HD Ticket",
                "filter_name": "x",
                "filters": filters,
            }
        )
        sanitize_html_fields(doc)
        self.assertNotIn("onerror", json.loads(doc.filters)[0][1])
        plain = json.dumps([["HD Ticket", "status", "=", "Open"]])
        doc.filters = plain
        sanitize_html_fields(doc)
        self.assertEqual(doc.filters, plain)

    def test_mention_data_in_a_block_is_dropped(self) -> None:
        content = workspace_content(MENTION_DATA["data-value"])
        self.assertNotIn("data-value", sanitize_json_html(content))

    def test_nested_values_are_sanitized(self) -> None:
        content = json.dumps({"a": [{"b": ["<img src=x onerror=1>"]}], "n": 1})
        self.assertEqual(
            json.loads(sanitize_json_html(content)),
            {"a": [{"b": ['<img src="x">']}], "n": 1},
        )

    def test_json_too_deeply_nested_is_refused(self) -> None:
        # A RecursionError used to fall back to the HTML check, which can't see
        # JSON-escaped markup, and the value was stored unchanged.
        for depth in (33, 600, 5000):
            with self.subTest(depth=depth):
                deep = (
                    "[" * depth
                    + '"'
                    + _json_escaped("<img onerror=x>")
                    + '"'
                    + "]" * depth
                )
                with self.assertRaises(frappe.ValidationError):
                    sanitize_json_html(deep)

    def test_json_at_the_depth_limit_is_walked(self) -> None:
        deep = "[" * 31 + json.dumps({"t": "<b onclick=x>b</b>"}) + "]" * 31
        self.assertNotIn("onclick", sanitize_json_html(deep))

    def test_a_value_that_is_not_json_is_sanitized_as_html(self) -> None:
        self.assertNotIn("onerror", sanitize_json_html("<img src=x onerror=1> ["))
        self.assertEqual(sanitize_json_html("not json"), "not json")


class _FakeMeta:
    def __init__(self, fields):
        self._fields = fields

    def get_field(self, fieldname):
        return self._fields.get(fieldname)

    def get_valid_columns(self):
        return list(self._fields)


class _FakeDoc:
    """A document with controlled field metadata, so each skip branch of
    _sanitize_doc can be exercised without depending on a real doctype having a
    field with that exact fieldtype, option or flag."""

    doctype = "Fake"

    def __init__(self, values, fields, docstatus=0, children=None):
        self._values = dict(values)
        self.meta = _FakeMeta(fields)
        self.docstatus = DocStatus(docstatus)
        self._children = children or []

    def get_all_children(self):
        return list(self._children)

    def get_doc_before_save(self):
        return None

    def get(self, fieldname):
        return self._values.get(fieldname)

    def set(self, fieldname, value):
        self._values[fieldname] = value


HTML = frappe._dict(fieldtype="Text Editor")
PAYLOAD = COMMENT_SHAPED


class TestSanitizeSkipBranches(FrappeTestCase):
    """Each branch that must NOT sanitize keeps the value verbatim; deleting any
    one would silently over-sanitize an intended-raw field with the suite green."""

    def _kept(self, fields, **doc_args):
        doc = _FakeDoc({"f": PAYLOAD}, fields, **doc_args)
        _sanitize_doc(doc)
        self.assertEqual(doc.get("f"), PAYLOAD)

    def test_sanitizes_a_plain_html_field(self) -> None:
        doc = _FakeDoc({"f": PAYLOAD}, {"f": HTML})
        _sanitize_doc(doc)
        self.assertNotIn("onerror", doc.get("f"))

    def test_skips_field_without_meta(self) -> None:
        # A default column (e.g. name) has no docfield; sanitizing it under
        # always_sanitize would corrupt JSON columns like _comments/_assign that
        # Frappe spares via its is_json early return (issue 251 review).
        self._kept({"f": None})

    def test_skips_virtual_fields(self) -> None:
        # A virtual field has no stored column; its value is computed on read.
        self._kept({"f": frappe._dict(fieldtype="Text Editor", is_virtual=1)})

    def test_read_only_field_sanitizes_the_text_a_save_stores(self) -> None:
        for value in ({"k": PAYLOAD}, (PAYLOAD,)):
            with self.subTest(value=value):
                doc = _FakeDoc({"f": value}, {"f": frappe._dict(fieldtype="Read Only")})
                _sanitize_doc(doc)
                self.assertIsInstance(doc.get("f"), str)
                self.assertNotIn("onerror", doc.get("f"))

    def test_other_non_string_values_are_left_for_the_save_to_check(self) -> None:
        # A save refuses a list in any non-table field (get_valid_dict) and a
        # dict outside Read Only (the database driver), so the hook leaves them.
        cases = [
            ("Data", {"k": PAYLOAD}),
            ("Data", [PAYLOAD]),
            ("Data", 5),
            ("Data", None),
            ("Read Only", [PAYLOAD]),
            ("Read Only", None),
        ]
        for fieldtype, value in cases:
            with self.subTest(fieldtype=fieldtype, value=value):
                doc = _FakeDoc({"f": value}, {"f": frappe._dict(fieldtype=fieldtype)})
                _sanitize_doc(doc)
                self.assertEqual(doc.get("f"), value)

    def test_skips_ignore_xss_filter(self) -> None:
        self._kept({"f": frappe._dict(fieldtype="Text Editor", ignore_xss_filter=1)})

    def test_skips_non_html_fieldtypes(self) -> None:
        for fieldtype in ("Code", "Attach", "Attach Image", "Barcode", "JSON"):
            with self.subTest(fieldtype=fieldtype):
                self._kept({"f": frappe._dict(fieldtype=fieldtype)})

    def test_skips_email_option_text_fields(self) -> None:
        for fieldtype in ("Data", "Small Text", "Text"):
            with self.subTest(fieldtype=fieldtype):
                self._kept({"f": frappe._dict(fieldtype=fieldtype, options="Email")})

    def test_skips_cancelled_documents(self) -> None:
        self._kept({"f": HTML}, docstatus=2)

    def test_skips_submitted_without_allow_on_submit(self) -> None:
        self._kept({"f": frappe._dict(fieldtype="Text Editor")}, docstatus=1)

    def test_sanitizes_submitted_with_allow_on_submit(self) -> None:
        doc = _FakeDoc(
            {"f": PAYLOAD},
            {"f": frappe._dict(fieldtype="Text Editor", allow_on_submit=1)},
            docstatus=1,
        )
        _sanitize_doc(doc)
        self.assertNotIn("onerror", doc.get("f"))

    def test_json_shaped_string_in_a_text_field_is_still_sanitized(self) -> None:
        # Only the JSON *fieldtype* is skipped; a JSON-shaped value in a normal
        # field is the v15 gap this closes, so it must be sanitized (issue 251).
        doc = _FakeDoc({"f": JSON_SHAPED}, {"f": frappe._dict(fieldtype="Data")})
        _sanitize_doc(doc)
        self.assertNotIn("onerror", doc.get("f"))

    def test_sanitizes_child_table_rows(self) -> None:
        # doc_events["*"] reaches only the parent; the hook sanitizes children too
        # (Frappe sanitizes them in _validate). A child's HTML field is a sink
        # wherever /app renders it.
        child = _FakeDoc({"f": PAYLOAD}, {"f": HTML})
        parent = _FakeDoc(
            {"f": "plain"}, {"f": frappe._dict(fieldtype="Data")}, children=[child]
        )
        sanitize_html_fields(parent)
        self.assertNotIn("onerror", child.get("f"))


COMMENT_TAGS = ("form", "input", "button")
# Tags (and the text between them) the random corpus mixes: formatting tags
# bleach reopens, tables, foreign content, raw text, tags bleach escapes,
# unknown tags and the mention class drop_markup_data acts on.
SOUP_TAGS = (
    "div p b i a span table tr td th tbody caption colgroup col select option "
    "input form button svg math mi mtext foreignObject title desc annotation-xml "
    "object applet marquee xmp noembed iframe noscript plaintext textarea style "
    "template li ul dd dt h1 pre listing nobr font em strong code big small tt "
    "s u strike sub sup ruby rt br hr img area image foo html head body frameset"
).split()
SOUP_TEXT = ("x", " ", "&lt;", "<", "&amp;", "<!--c-->")


def tag_soup(rng):
    """A small random run of start tags, end tags and text."""
    parts = []
    for _ in range(rng.randint(1, 60)):
        roll, tag = rng.random(), rng.choice(SOUP_TAGS)
        if roll < 0.5:
            parts.append(f"<{tag} id={rng.randint(0, 3)}>")
        elif roll < 0.55:
            parts.append(f'<{tag} class="mention">')
        elif roll < 0.85:
            parts.append(f"</{tag}>")
        else:
            parts.append(rng.choice(SOUP_TEXT))
    return "".join(parts)


def parse_shape(run):
    """(depth, elements): the most open elements any HTML5 parse (by html5lib
    or by bleach's copy of it) holds while run() runs, and the most elements
    one parse opens (fragment root not counted in either). The hook's own
    measuring parses, parse_fragment's included, are not seen: they stop at
    the limits."""
    deepest = opened = 0

    class Recording(list):
        count = 0

        def append(self, element):
            super().append(element)
            self.record()

        def insert(self, index, element):
            super().insert(index, element)
            self.record()

        def __setitem__(self, index, element):
            super().__setitem__(index, element)
            self.record()

        def record(self):
            nonlocal deepest, opened
            self.count += 1
            deepest = max(deepest, len(self) - 1)
            opened = max(opened, self.count - 1)

    def recording(reset):
        def wrapped(builder):
            reset(builder)
            builder.openElements = Recording()

        return wrapped

    with mock.patch.object(
        html5lib.treebuilders.base.TreeBuilder,
        "reset",
        recording(html5lib.treebuilders.base.TreeBuilder.reset),
    ), mock.patch.object(
        bleach_treebuilders.TreeBuilder,
        "reset",
        recording(bleach_treebuilders.TreeBuilder.reset),
    ):
        run()
    return deepest, opened


# Formatting tags and <div>s each this many deep: within the depth limit as one
# parse nests them, past it as the other does (twice as deep).
NEAR_DEPTH = MAX_MARKUP_DEPTH * 3 // 5


def shape(value, parse=None):
    """_markup_shape's (depth, elements) with no limit in reach."""
    return _markup_shape(value, parse, 10**6, 10**7)[:2]


def depth(value, parse=None):
    return shape(value, parse)[0]


class TestMarkupLimits(FrappeTestCase):
    def setUp(self) -> None:
        frappe.flags.markup_checked = frappe.flags.markup_elements = 0
        self.addCleanup(setattr, frappe.flags, "markup_checked", 0)
        self.addCleanup(setattr, frappe.flags, "markup_elements", 0)

    def in_request(self):
        """Run the rest of the test as if serving a web request."""
        previous = getattr(frappe.local, "request", None)
        frappe.local.request = Request(EnvironBuilder(path="/").get_environ())
        self.addCleanup(setattr, frappe.local, "request", previous)

    def limits(self, **values):
        """Lower the module's limits for the rest of the test."""
        for name, value in values.items():
            patcher = mock.patch.object(document, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_length_limit_boundary(self) -> None:
        at_limit = "<p>" + "a" * (document.MAX_MARKUP_LENGTH - 3)
        check_markup(at_limit, parses=())
        with self.assertRaisesRegex(MarkupLimitError, "Description is too long"):
            check_markup(at_limit + "a", "Description", parses=())

    def test_depth_limit_boundary(self) -> None:
        check_markup_shape("<div>" * MAX_MARKUP_DEPTH)
        with self.assertRaisesRegex(MarkupLimitError, "nested too deeply"):
            check_markup_shape("<div>" * (MAX_MARKUP_DEPTH + 1))
        self.assertEqual(depth("<div>" * 1000), 1000)

    def test_element_limit_boundary(self) -> None:
        # Void elements count: each is opened, then closed at once.
        check_markup_shape("<br>" * MAX_MARKUP_ELEMENTS)
        with self.assertRaisesRegex(MarkupLimitError, "too much formatting"):
            check_markup_shape("<br>" * (MAX_MARKUP_ELEMENTS + 1))
        self.assertEqual(shape("<br>" * 30_000), (1, 30_000))

    def assertRefusedBeforeSanitizing(self, value, message):
        """A ticket description of value is refused within 2 s, unparsed."""
        doc = frappe.get_doc({"doctype": "HD Ticket", "description": value})
        with mock.patch.object(document, "sanitize_html") as bleach:
            start = time.monotonic()
            with self.assertRaisesRegex(MarkupLimitError, message):
                sanitize_html_fields(doc)
            elapsed = time.monotonic() - start
        self.assertLess(elapsed, 2)
        self.assertEqual(bleach.call_count, 0)

    def test_reopened_formatting_elements_count(self) -> None:
        # Each paragraph's text reopens every formatting element the <div>
        # closed, so a few tags open thousands of elements, none of them deep.
        count = MAX_MARKUP_DEPTH - 2
        formatting = "".join(f"<b id={i}>" for i in range(count))
        value = "<div>" + formatting + "</div>" + "<p>x</p>" * 50
        self.assertEqual(shape(value), (count + 1, 1 + count * 51 + 50))
        limit = document.MAX_MARKUP_LENGTH
        value = (value + "<p>x</p>" * limit)[:limit]
        self.assertRefusedBeforeSanitizing(value, "too much formatting")

    def test_sibling_elements_count(self) -> None:
        limit = document.MAX_MARKUP_LENGTH
        value = ("<div>" + "<p><br>" * limit)[:limit]
        self.assertRefusedBeforeSanitizing(value, "too much formatting")
        with mock.patch.object(document, "MAX_MARKUP_ELEMENTS", 9):
            check_markup_shape("<div>" + "<p><br>" * 4)
            with self.assertRaises(MarkupLimitError):
                check_markup_shape("<div>" + "<p><br>" * 5)

    def test_depth_is_how_bleach_nests_not_a_tag_count(self) -> None:
        cases = {
            # Bleach escapes <object>, so </div> closes each <div>.
            "<div><object></div>" * 2000: 1,
            # A formatting tag with attributes is never merged away.
            "<b id=1>" * 600: 600,
            # Each <table><tr><td> also opens an implied <tbody>.
            "<table><tr><td>" * 128: 512,
            "<table><tr><td>" * 129: 516,
            "<svg>" + "<g>" * 511: 512,
            "<math>" + "<mrow>" * 600: 601,
            # Each <p> closes the one before.
            "<p>" * 2000: 1,
            # Escaped, never opened.
            "<foo>" * 2000 + "<xmp>" * 2000: 0,
            # A <form> leaves the open elements early, so the tree, and a
            # parse of it written out, nests deeper than they did.
            "<form><div></form>" * 300: 600,
        }
        for value, expected in cases.items():
            with self.subTest(value=value[:40]):
                self.assertEqual(depth(value), expected)
        self.assertEqual(depth("<foo>" * 600, DROP_MARKUP_DATA), 600)

    def test_disallowed_tags_change_the_depth(self) -> None:
        # As text, a disallowed tag reopens the formatting elements a <div>
        # closed; as a tag, a <form> doesn't.
        value = (
            "<div>"
            + "".join(f"<b id={i}>" for i in range(NEAR_DEPTH))
            + "</div>"
            + "<div>" * NEAR_DEPTH
            + "<form>"
        )
        self.assertLessEqual(depth(value), MAX_MARKUP_DEPTH)
        self.assertGreater(depth(value, COMMENT_TAGS), MAX_MARKUP_DEPTH)
        check_markup_shape(value)
        with self.assertRaises(MarkupLimitError):
            check_markup_shape(value, disallowed_tags=COMMENT_TAGS)
        self.assertEqual(depth(value, "*"), 0)

    def test_no_parse_is_larger_than_measured(self) -> None:
        targeted = [
            "<div><xmp></div>",
            "<p><form>",
            "<select><input>",
            "<foo><bar><baz>",
            "<b><p>x</b>y</p>z",
            "<b id=1><i id=2><p>x</b>y</i>z</p>",
            "<table><td><table><td>",
            "<svg><g><foreignObject><div>",
            "<math><mi><b>",
            "<form><h1></form><sub>",
            '<font class="mention"><xmp><div id=2></xmp></div><h1>' * 8,
        ]
        rng = random.Random(20261226)
        corpus = targeted + [tag_soup(rng) for _ in range(2000)]
        for value in corpus:
            with self.subTest(value=value):
                for tags in (None, COMMENT_TAGS, "*"):
                    self.assertNoLarger(
                        lambda tags=tags: sanitize_html(
                            value, always_sanitize=True, disallowed_tags=tags
                        ),
                        shape(value, tags),
                    )
                self.assertSaveStaysWithinLimits(value)
                dropped = drop_markup_data(value)
                self.assertNoLarger(
                    lambda: sanitize_html(
                        dropped, always_sanitize=True, disallowed_tags=COMMENT_TAGS
                    ),
                    shape(dropped, COMMENT_TAGS),
                )

    def assertSaveStaysWithinLimits(self, value):
        """With the limits lowered to what value itself just passes, every
        parse a Text Editor save or a comment save runs on it (both hook
        passes, then Frappe's or the controller's sanitize_html) stays within
        them, or the save is refused. Sanitized output written out and parsed
        again can reopen far more elements than its first parse did."""
        text_editor = shape(value)
        comment = tuple(map(max, shape(value, DROP_MARKUP_DATA), text_editor))

        def save(parses, sanitize):
            current = value
            for _pass in range(2):
                check_markup(current, parses=parses)
                current = sanitize(current)
            return current

        def comment_sanitize(current):
            cleaned = drop_markup_data(current)
            check_markup_shape(cleaned, disallowed_tags=COMMENT_TAGS)
            return sanitize_html(
                cleaned, always_sanitize=True, disallowed_tags=COMMENT_TAGS
            )

        runs = {
            "text editor": (
                text_editor,
                lambda: sanitize_html(save((None,), sanitize_markup)),
            ),
            "comment": (comment, lambda: save((DROP_MARKUP_DATA,), comment_sanitize)),
        }
        for path, (limits, run) in runs.items():
            depth_, elements = (max(limit, 1) for limit in limits)

            def refused_or_saved(run=run):
                try:
                    run()
                except MarkupLimitError:
                    pass

            with self.subTest(path=path), mock.patch.multiple(
                document, MAX_MARKUP_DEPTH=depth_, MAX_MARKUP_ELEMENTS=elements
            ):
                self.assertNoLarger(refused_or_saved, (depth_, elements))

    def assertNoLarger(self, run, measured):
        actual = parse_shape(run)
        self.assertLessEqual(actual[0], measured[0], "depth")
        self.assertLessEqual(actual[1], measured[1], "elements")

    def test_refused_before_any_parse_and_quickly(self) -> None:
        deep = "".join(f"<b id={i}>" for i in range(200_000))[
            : document.MAX_MARKUP_LENGTH
        ]
        long = "<p>" + "a" * document.MAX_MARKUP_LENGTH
        for value in (deep, long):
            for doctype, field in (
                ("HD Ticket", "description"),
                ("Comment", "content"),
            ):
                with self.subTest(doctype=doctype, value=value[:20]):
                    doc = frappe.get_doc({"doctype": doctype, field: value})
                    with mock.patch.object(
                        document, "sanitize_html"
                    ) as bleach, mock.patch.object(
                        document, "drop_markup_data"
                    ) as drop:
                        start = time.monotonic()
                        with self.assertRaises(MarkupLimitError):
                            sanitize_html_fields(doc)
                        self.assertLess(time.monotonic() - start, 2)
                    self.assertEqual(bleach.call_count, 0)
                    self.assertEqual(drop.call_count, 0)

    def test_request_total_counts_every_field_and_row(self) -> None:
        self.limits(MAX_MARKUP_LENGTH=1000, MAX_REQUEST_MARKUP=2000)
        value = "<p>" + "a" * 797  # 800 characters

        def fake(values, children=()):
            return _FakeDoc(values, {"f": HTML, "g": HTML}, children=list(children))

        # Outside a request nothing is totalled.
        for _ in range(5):
            sanitize_html_fields(fake({"f": value, "g": value}))
        self.in_request()
        # Both passes of one document: 4 x 800 > 2000.
        doc = fake({"f": value, "g": value})
        sanitize_html_fields(doc)
        with self.assertRaisesRegex(
            MarkupLimitError, "f can't be saved: .* formatted text"
        ):
            sanitize_html_fields(doc)
        # A child row counts too.
        frappe.flags.markup_checked = frappe.flags.markup_elements = 0
        parent = fake({"f": value}, [fake({"f": value}), fake({"f": value})])
        with self.assertRaises(MarkupLimitError):
            sanitize_html_fields(parent)

    def test_request_total_counts_elements(self) -> None:
        # Short values can each open as many elements as a long one.
        self.limits(MAX_REQUEST_ELEMENTS=250)
        self.in_request()
        value = "<br>" * 100
        check_markup(value)
        check_markup(value)
        self.assertEqual(
            (frappe.flags.markup_checked, frappe.flags.markup_elements), (800, 200)
        )
        with self.assertRaisesRegex(MarkupLimitError, "250 elements"):
            check_markup(value)
        self.assertEqual(frappe.flags.markup_elements, 200)

    def test_json_strings_are_checked(self) -> None:
        def refused(content):
            doc = frappe.get_doc(
                {"doctype": "Workspace", "title": "x", "label": "x", "content": content}
            )
            with self.assertRaises(MarkupLimitError):
                sanitize_html_fields(doc)

        refused(workspace_content("<div>" * (MAX_MARKUP_DEPTH + 1)))
        with self.assertRaises(MarkupLimitError):
            sanitize_json_html("<div>" * (MAX_MARKUP_DEPTH + 1) + " [")
        self.limits(MAX_MARKUP_LENGTH=1000)
        refused(workspace_content("<p>" + "a" * 1000))
        # The whole value too, before its strings are read.
        whole = workspace_content(*["<b>x</b>" * 10] * 20)
        self.assertGreater(len(whole), 1000)
        refused(whole)

    def test_a_comment_is_checked_as_its_parses_nest(self) -> None:
        # The hook gives a comment to drop_markup_data unsanitized, whose HTML5
        # parse nests tags bleach would escape; its controller then sanitizes it
        # with form, input and button escaped.
        for value in (
            "<foo>" * (MAX_MARKUP_DEPTH + 1),
            "<div>"
            + "".join(f"<b id={i}>" for i in range(NEAR_DEPTH))
            + "</div>"
            + "<div>" * NEAR_DEPTH
            + "<form>",
        ):
            with self.subTest(value=value[:20]):
                doc = frappe.get_doc(
                    {"doctype": "Comment", "comment_type": "Comment", "content": value}
                )
                with self.assertRaises(MarkupLimitError):
                    sanitize_html_fields(doc)
        # The second only nests too deeply as its controller parses it.
        self.assertLessEqual(depth(value, DROP_MARKUP_DATA), MAX_MARKUP_DEPTH)
        self.assertLessEqual(depth(drop_markup_data(value)), MAX_MARKUP_DEPTH)

    def test_an_unchanged_stored_value_past_a_limit_is_kept(self) -> None:
        self.addCleanup(frappe.db.rollback)
        self.limits(MAX_MARKUP_LENGTH=1000)
        ticket = make_ticket(subject="markup limit", description="<p>x</p>")
        legacy = "<p>" + "a" * 1500 + "</p>"
        frappe.db.set_value(
            "HD Ticket", ticket.name, "description", legacy, update_modified=False
        )
        ticket = frappe.get_doc("HD Ticket", ticket.name)
        ticket.subject = "markup limit, renamed"
        ticket.save(ignore_permissions=True)
        stored = frappe.db.get_value(
            "HD Ticket", ticket.name, ["subject", "description"], as_dict=True
        )
        self.assertEqual(stored.subject, "markup limit, renamed")
        self.assertEqual(stored.description, legacy)
        ticket.description = legacy + "<p>more</p>"
        with self.assertRaisesRegex(MarkupLimitError, "Description is too long"):
            ticket.save(ignore_permissions=True)
        # A child row has no stored value to compare: it fails closed.
        row = _FakeDoc({"f": legacy}, {"f": HTML})
        with self.assertRaises(MarkupLimitError):
            _sanitize_doc(row)

    def test_attribute_limit_boundary(self) -> None:
        def tag(count, end=""):
            return f"<{end}b " + " ".join(f"a{i}" for i in range(count)) + ">x"

        check_markup_shape(tag(MAX_MARKUP_ATTRIBUTES))
        for value in (
            tag(MAX_MARKUP_ATTRIBUTES + 1),
            tag(MAX_MARKUP_ATTRIBUTES + 1, "/"),
        ):
            for parse in (None, COMMENT_TAGS, "*", DROP_MARKUP_DATA):
                with self.subTest(value=value[:3], parse=parse):
                    with self.assertRaisesRegex(
                        MarkupLimitError, "too many attributes"
                    ):
                        check_markup_shape(value, disallowed_tags=parse)
            with self.assertRaisesRegex(MarkupLimitError, "too many attributes"):
                parse_fragment(value)

    def test_many_attributes_are_refused_before_sanitizing(self) -> None:
        # html5lib's tokenizer compares each attribute name with every earlier
        # one on its tag: minutes for one tag with 100,000 of them.
        names = (f"a{i:x}" for i in range(10**6))
        value = ("<b " + " ".join(names))[: document.MAX_MARKUP_LENGTH]
        self.assertRefusedBeforeSanitizing(value, "too many attributes")
        doc = frappe.get_doc(
            {"doctype": "Comment", "comment_type": "Comment", "content": value}
        )
        start = time.monotonic()
        with self.assertRaisesRegex(MarkupLimitError, "too many attributes"):
            sanitize_html_fields(doc)
        self.assertLess(time.monotonic() - start, 2)

    def test_reparsed_output_past_the_limits_is_refused(self) -> None:
        # Inside the table bleach's parse neither closes the outer <li> nor
        # reopens the <b>s, but writes the items out before the table: parsed
        # again, each item closes the one before and its text reopens every <b>.
        value = (
            "<li>"
            + "".join(f"<b id={i}>" for i in range(MAX_MARKUP_DEPTH - 12))
            + "<table>"
            + "<li>x" * 19_000
        )
        self.assertLessEqual(shape(value)[1], MAX_MARKUP_ELEMENTS)
        check_markup(value)
        sanitized = sanitize_html(value, always_sanitize=True)
        with self.assertRaisesRegex(MarkupLimitError, "too much formatting"):
            parse_fragment(sanitized)
        doc = frappe.get_doc({"doctype": "HD Ticket", "description": value})
        start = time.monotonic()
        with self.assertRaisesRegex(MarkupLimitError, "too much formatting"):
            sanitize_html_fields(doc)
        self.assertLess(time.monotonic() - start, 10)

    def test_a_value_the_parser_fails_on_is_refused(self) -> None:
        # Written out by bleach, a <dd> lands inside a <table>; html5lib's
        # tree construction raises on parsing that again.
        value = "<strong><table><dd><strong id=1><dd>" + "<strong id=1>" * 3
        sanitized = sanitize_html(value, always_sanitize=True)
        with self.assertRaisesRegex(MarkupLimitError, "the HTML parser fails on"):
            parse_fragment(sanitized)
        with self.assertRaisesRegex(MarkupLimitError, "the HTML parser fails on"):
            check_markup(sanitized)
        doc = frappe.get_doc({"doctype": "HD Ticket", "description": value})
        with self.assertRaisesRegex(MarkupLimitError, "Description has formatting"):
            sanitize_html_fields(doc)
        # Unchanged from the stored document, it is kept as stored, silently.
        doc = frappe.get_doc({"doctype": "HD Ticket", "description": value})
        stored = frappe.get_doc({"doctype": "HD Ticket", "description": value})
        messages = len(frappe.local.message_log)
        _sanitize_doc(doc, before=stored)
        self.assertEqual(doc.description, value)
        self.assertEqual(len(frappe.local.message_log), messages)

    def test_a_kept_value_leaves_earlier_messages(self) -> None:
        value = "<strong><table><dd><strong id=1><dd>" + "<strong id=1>" * 3
        self.addCleanup(frappe.clear_messages)
        muted = frappe.flags.mute_messages
        self.addCleanup(setattr, frappe.flags, "mute_messages", muted)
        frappe.flags.mute_messages = False
        frappe.msgprint("earlier")
        earlier = list(frappe.local.message_log)
        self.assertTrue(earlier)
        for muted in (False, True):
            with self.subTest(muted=muted):
                frappe.flags.mute_messages = muted
                doc = frappe.get_doc({"doctype": "HD Ticket", "description": value})
                stored = frappe.get_doc({"doctype": "HD Ticket", "description": value})
                _sanitize_doc(doc, before=stored)
                self.assertEqual(doc.description, value)
                self.assertEqual(frappe.local.message_log, earlier)

    def test_a_parser_failure_is_logged_by_class_only(self) -> None:
        value = "<strong><table><dd><strong id=1><dd>" + "<strong id=1>" * 3
        doc = frappe.get_doc({"doctype": "HD Ticket", "description": value})
        with mock.patch.object(frappe, "logger") as logger:
            with self.assertRaisesRegex(MarkupLimitError, "the HTML parser fails on"):
                sanitize_html_fields(doc)
        logger.assert_called_with("helpdesk")
        message, name = logger.return_value.warning.call_args.args
        self.assertIn("sanitize_html_fields", message)
        self.assertIn(name, {"AssertionError", "IndexError", "KeyError", "ValueError"})

    def test_a_json_value_is_counted_once(self) -> None:
        self.in_request()
        texts = ("<b>x</b>" * 100, "<i>y</i>")
        content = workspace_content(*texts)
        doc = frappe.get_doc(
            {"doctype": "Workspace", "title": "x", "label": "x", "content": content}
        )
        sanitize_html_fields(doc)
        # Each string with markup, as it is parsed; not the JSON around them.
        self.assertEqual(frappe.flags.markup_checked, sum(map(len, texts)))
        self.assertEqual(frappe.flags.markup_elements, 101)

    def test_an_unchanged_json_value_past_a_limit_is_kept(self) -> None:
        deep = workspace_content("<div>" * (MAX_MARKUP_DEPTH + 1), "<b>x</b>")

        def workspace(content):
            return frappe.get_doc(
                {"doctype": "Workspace", "title": "x", "label": "x", "content": content}
            )

        doc = workspace(deep)
        _sanitize_doc(doc, before=workspace(deep))
        self.assertEqual(doc.content, deep)
        changed = workspace_content("<div>" * (MAX_MARKUP_DEPTH + 1), "<b>y</b>")
        with self.assertRaisesRegex(MarkupLimitError, "nested too deeply"):
            _sanitize_doc(workspace(changed), before=workspace(deep))

    def test_an_insert_past_the_limit_is_refused_with_417(self) -> None:
        self.limits(MAX_MARKUP_LENGTH=1000)
        doc = frappe.get_doc(
            {
                "doctype": "HD Saved Reply",
                "title": "markup-limit-test",
                "message": "<p>" + "a" * 1000,
            }
        )
        with self.assertRaises(MarkupLimitError) as caught:
            doc.insert(ignore_permissions=True)
        self.assertEqual(caught.exception.http_status_code, 417)
        self.assertFalse(
            frappe.db.exists("HD Saved Reply", {"title": "markup-limit-test"})
        )
