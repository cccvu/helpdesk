import ast
import os
import time
import unittest
from html import unescape
from unittest.mock import patch

import frappe
from frappe.core.doctype.file.utils import find_file_by_url
from frappe.email.email_body import EMBED_PATTERN
from frappe.tests.utils import FrappeTestCase

from helpdesk.file_access import can_read_file_url, disarm_embeds, remove_private_media
from helpdesk.overrides.file import HelpdeskFile
from helpdesk.test_utils import make_agent, make_private_file, make_ticket

OWNER = "file-owner@example.com"
OTHER = "file-other@example.com"


class TestFileAccess(FrappeTestCase):
    """The File access checks in helpdesk.overrides.file and
    helpdesk.extends.attach_field, and the helper they share."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make_agent(OWNER, first_name="File Owner")
        make_agent(OTHER, first_name="File Other")

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_can_read_file_url(self):
        mine = make_private_file(OWNER)
        self.assertTrue(can_read_file_url(mine.file_url, user=OWNER))
        self.assertTrue(can_read_file_url(mine.file_url, user="Administrator"))
        self.assertFalse(can_read_file_url(mine.file_url, user=OTHER))
        self.assertFalse(can_read_file_url("/private/files/missing.txt", user=OWNER))
        self.assertFalse(can_read_file_url("", user=OWNER))
        # the database matches file_url case-insensitively; files on disk don't
        self.assertFalse(can_read_file_url(mine.file_url.upper(), user=OWNER))

    def test_identical_bytes_from_two_users_share_a_readable_url(self):
        content = frappe.generate_hash().encode()
        first = make_private_file(OWNER, content=content)
        second = make_private_file(OTHER, content=content)
        self.assertEqual(second.file_url, first.file_url)
        self.assertTrue(can_read_file_url(second.file_url, user=OTHER))

        # and the second uploader can still use it in an Attach field, which
        # attaches their own File, never the first uploader's
        ticket = make_ticket()
        frappe.set_user(OTHER)
        ticket.reload()
        ticket.attachment = second.file_url
        ticket.save()
        self.assertEqual(
            frappe.db.get_value("File", second.name, "attached_to_name"), ticket.name
        )
        self.assertFalse(frappe.db.get_value("File", first.name, "attached_to_name"))

    def test_file_url_and_owner_cannot_change(self):
        victim = make_private_file(OWNER)
        ticket = make_ticket()
        mine = make_private_file(
            OTHER, attached_to_doctype="HD Ticket", attached_to_name=ticket.name
        )
        frappe.set_user(OTHER)
        for fieldname, value in (("file_url", victim.file_url), ("owner", OWNER)):
            with self.subTest(fieldname):
                doc = frappe.get_doc("File", mine.name)
                doc.set(fieldname, value)
                with self.assertRaises(frappe.PermissionError):
                    doc.save()
        self.assertEqual(frappe.db.get_value("File", mine.name, "owner"), OTHER)

    def test_fixed_fields_refused_under_ignore_permissions(self):
        mine = make_private_file(OTHER)
        frappe.set_user(OTHER)
        doc = frappe.get_doc("File", mine.name)
        doc.owner = OWNER
        doc.flags.ignore_permissions = True
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        self.assertEqual(frappe.db.get_value("File", mine.name, "owner"), OTHER)

    def test_administrator_can_change_fixed_fields(self):
        # called directly: Frappe itself refuses an owner change on save
        mine = make_private_file(OTHER)
        doc = frappe.get_doc("File", mine.name)
        doc.load_doc_before_save()
        doc.owner = OWNER
        doc.file_url = "/private/files/another-name.txt"
        frappe.set_user("Administrator")
        doc.validate_fixed_fields()
        frappe.set_user(OTHER)
        with self.assertRaises(frappe.PermissionError):
            doc.validate_fixed_fields()

    def test_reattachment_needs_write_on_the_file_and_the_new_document(self):
        """Frappe's own checks since v15.128 (File.validate_attachment_change
        and validate_attachment_references), which replaced the fork's guard."""
        ticket = make_ticket()
        victim = make_private_file(OWNER)
        mine = make_private_file(OTHER)
        frappe.set_user(OTHER)

        # someone else's unattached file, onto a ticket the caller can write
        doc = frappe.get_doc("File", victim.name)
        doc.attached_to_doctype, doc.attached_to_name = "HD Ticket", ticket.name
        with self.assertRaises(frappe.PermissionError):
            doc.save()

        # the caller's own file, onto a document the caller can't write
        doc = frappe.get_doc("File", mine.name)
        doc.attached_to_doctype, doc.attached_to_name = "User", OWNER
        with self.assertRaises(frappe.PermissionError):
            doc.save()

        frappe.set_user("Administrator")
        self.assertFalse(frappe.db.get_value("File", victim.name, "attached_to_name"))
        self.assertFalse(frappe.db.get_value("File", mine.name, "attached_to_name"))

    def test_own_file_can_be_attached_to_a_writable_ticket(self):
        ticket = make_ticket()
        mine = make_private_file(OTHER)
        frappe.set_user(OTHER)
        doc = frappe.get_doc("File", mine.name)
        doc.attached_to_doctype, doc.attached_to_name = "HD Ticket", ticket.name
        doc.save()
        self.assertEqual(
            frappe.db.get_value("File", mine.name, "attached_to_name"), ticket.name
        )

    def test_privacy_change_refused_on_a_shared_file(self):
        content = frappe.generate_hash().encode()
        victim = make_private_file(OWNER, content=content)
        twin = make_private_file(OTHER, content=content)
        frappe.set_user(OTHER)

        doc = frappe.get_doc("File", twin.name)
        doc.is_private = 0
        with self.assertRaises(frappe.ValidationError):
            doc.save()

        # a content_hash set by the caller counts too: the rewrite uses it
        doc = frappe.get_doc("File", make_private_file(OTHER).name)
        doc.content_hash = victim.content_hash
        doc.is_private = 0
        with self.assertRaises(frappe.ValidationError):
            doc.save()

        self.assertEqual(
            frappe.db.get_value("File", victim.name, ["is_private", "file_url"]),
            (1, victim.file_url),
        )

    def test_privacy_sent_as_text_is_no_change(self):
        """A form can send is_private as "1" for a stored 1."""
        content = frappe.generate_hash().encode()
        make_private_file(OWNER, content=content)
        twin = make_private_file(OTHER, content=content)
        frappe.set_user(OTHER)
        doc = frappe.get_doc("File", twin.name)
        doc.is_private = "1"
        doc.save()
        self.assertEqual(
            frappe.db.get_value("File", twin.name, ["is_private", "file_url"]),
            (1, twin.file_url),
        )

    def test_privacy_sent_as_text_skips_the_unique_url_check(self):
        # called directly: unchanged, only a shared file trips this check, and
        # a save refuses that one in validate_unshared_privacy_change first
        content = frappe.generate_hash().encode()
        make_private_file(OWNER, content=content)
        doc = frappe.get_doc("File", make_private_file(OTHER, content=content).name)
        doc.load_doc_before_save()
        doc.is_private = "1"
        doc.validate_privacy_change_keeps_url_unique()
        # control: taken as a change, the same file is refused
        with patch.object(HelpdeskFile, "_privacy_changed", return_value=True):
            with self.assertRaises(frappe.ValidationError) as ctx:
                doc.validate_privacy_change_keeps_url_unique()
        self.assertIn("A file with the same name already exists", str(ctx.exception))

    def test_privacy_change_on_an_unshared_own_file(self):
        mine = make_private_file(OWNER)
        frappe.set_user(OWNER)
        doc = frappe.get_doc("File", mine.name)
        doc.is_private = 0
        doc.save()
        # the class's database rollback runs File.on_rollback, a
        # frappe.db.after_rollback callback, which moves the file back
        self.assertTrue(doc.file_url.startswith("/files/"))

    def test_optimize_file_works_on_the_stored_record(self):
        victim = make_private_file(OWNER)
        frappe.set_user(OTHER)
        # run_doc_method can build the document from the request
        forged = frappe.get_doc({**victim.as_dict(), "owner": OTHER})
        with self.assertRaises(frappe.PermissionError):
            forged.optimize_file()

    def test_non_canonical_file_url_refused(self):
        victim = make_private_file(OWNER)
        name = victim.file_url.rsplit("/", 1)[1]
        frappe.set_user(OTHER)
        for url in (
            f"/private/files/./{name}",
            f"/private/files//{name}",
            f"/private/files/%2e/{name}",
            f"/private/files/%252e/{name}",
            f"//private/files/{name}",
        ):
            with self.subTest(url):
                file = frappe.get_doc(
                    {"doctype": "File", "file_url": url, "is_private": 1}
                )
                with self.assertRaises(frappe.ValidationError):
                    file.insert(ignore_permissions=True)

    def test_site_url_cannot_alias_a_private_file(self):
        """A file_url on this site's URL is read from disk by its path, so it
        gets the same checks as that path: Frappe's since v15.130 (frappe/frappe
        90fa8d88ef1) and the fork's canonical-URL check."""
        victim = make_private_file(OWNER)
        name = victim.file_url.rsplit("/", 1)[1]
        victim_path = os.path.realpath(victim.get_full_path())
        own = make_private_file(OTHER)
        site = frappe.utils.get_url()
        scheme, rest = site.split("://", 1)
        host, _, port = rest.partition(":")
        other_scheme = "https" if scheme == "http" else "http"
        variants = (
            # upstream's test_site_url_and_update_cannot_bypass_private_file_access
            f"{site}/private/files/{name}",
            f"{site}/private/files/./{name}",
            f"/private/files/./{name}",
            f"/private/files/%2e/{name}",
            # and more ways to spell the same path
            f"{site}//private/files/{name}",
            f"{site}/private/files//{name}",
            f"{site}/private/files/x/%2e%2e/{name}",
            f"{site}/private/files/%2e/{name}",
            f"{site}/private/files/{name}?",
            f"{site}/private/files/{name}#",
            # not this site's URL as get_url() spells it: stays remote, never read from disk
            f"{other_scheme}://{rest}/private/files/{name}",
            f"{scheme}://{host.upper()}{':' + port if port else ''}/private/files/{name}",
            f"{site}.example.com/private/files/{name}",
        )
        frappe.set_user(OTHER)
        # control: the caller may create Files, so each refusal below is the check's
        frappe.get_doc(
            {
                "doctype": "File",
                "file_name": "control.txt",
                "content": b"control",
                "is_private": 1,
            }
        ).insert()
        for url in variants:
            with self.subTest(url, path="insert"):
                file = frappe.get_doc(
                    {
                        "doctype": "File",
                        "file_url": url,
                        "file_name": name,
                        "is_private": 1,
                    }
                )
                try:
                    file.insert()
                except (frappe.PermissionError, frappe.ValidationError):
                    pass
                else:
                    self.assertTrue(
                        file.is_remote_file, f"{file.file_url} was read from disk"
                    )
                    self.assertNotEqual(
                        os.path.realpath(file.get_full_path()), victim_path
                    )
                    self.assertFalse(
                        frappe.has_permission("File", "read", doc=victim, user=OTHER)
                    )
            with self.subTest(url, path="update"):
                doc = frappe.get_doc("File", own.name)
                doc.file_url = url
                with self.assertRaises(frappe.PermissionError):
                    doc.save()

        # the exact URL is refused by the access check itself, as upstream does
        file = frappe.get_doc(
            {
                "doctype": "File",
                "file_url": f"{site}/private/files/{name}",
                "file_name": name,
                "is_private": 1,
            }
        )
        with self.assertRaises(frappe.PermissionError):
            file.insert()

        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("File", own.name, "file_url"), own.file_url
        )
        aliases = frappe.get_all(
            "File",
            filters={
                "file_url": ("like", f"%/private/files/%{name}%"),
                "name": ("!=", victim.name),
            },
            pluck="file_url",
        )
        self.assertEqual(
            [url for url in aliases if not url.startswith(("http://", "https://"))], []
        )

    def test_site_url_of_a_readable_private_file_passes_the_access_check(self):
        """Frappe's own prefix-aware access check (v15.130, frappe/frappe
        90fa8d88ef1), which replaced the fork's backport."""
        mine = make_private_file(OTHER)
        frappe.set_user(OTHER)
        file = frappe.get_doc(
            {
                "doctype": "File",
                "file_url": frappe.utils.get_url() + mine.file_url,
                "is_private": 1,
            }
        )
        self.assertEqual(file.get_site_url_prefix(), frappe.utils.get_url())
        file.validate_private_file_access()  # the caller's own file: no error
        file.file_url = frappe.utils.get_url() + ".example.com" + mine.file_url
        self.assertEqual(file.get_site_url_prefix(), "")

    def test_attach_field_refuses_an_unreadable_private_file(self):
        ticket = make_ticket()
        victim = make_private_file(OWNER)
        frappe.set_user(OTHER)
        ticket.reload()
        ticket.attachment = victim.file_url
        with self.assertRaises(frappe.PermissionError):
            ticket.save()
        frappe.set_user("Administrator")
        self.assertFalse(frappe.db.get_value("File", victim.name, "attached_to_name"))

    def test_attach_field_takes_own_upload(self):
        ticket = make_ticket()
        mine = make_private_file(OWNER)
        frappe.set_user(OWNER)
        ticket.reload()
        ticket.attachment = mine.file_url
        ticket.save()
        self.assertEqual(
            frappe.db.get_value("File", mine.name, "attached_to_name"), ticket.name
        )

    def test_attach_field_check_skips_administrator(self):
        ticket = make_ticket()
        victim = make_private_file(OWNER)
        ticket.reload()
        ticket.attachment = victim.file_url
        with patch(
            "helpdesk.extends.attach_field.can_read_file_url", return_value=False
        ) as check:
            ticket.save()
        check.assert_not_called()

    def test_attach_field_check_skips_an_unchanged_value(self):
        ticket = make_ticket()
        victim = make_private_file(OWNER)
        frappe.db.set_value("HD Ticket", ticket.name, "attachment", victim.file_url)
        frappe.set_user(OTHER)
        ticket.reload()
        ticket.subject = "Renamed"
        with patch(
            "helpdesk.extends.attach_field.can_read_file_url", return_value=False
        ) as check:
            ticket.save()
        check.assert_not_called()

    def test_case_variant_upload_gets_its_own_url(self):
        """The database matches file_url case-insensitively, so a new file
        whose URL differs from another's only in case would share its rows."""
        name = f"probe{frappe.generate_hash(length=6)}"
        first = make_private_file(OWNER, file_name=f"{name}.txt")
        second = make_private_file(OTHER, file_name=f"{name}.txt".upper())

        self.assertNotEqual(second.file_url.lower(), first.file_url.lower())
        self.assertFalse(can_read_file_url(first.file_url, user=OTHER))
        self.assertFalse(frappe.has_permission("File", "read", doc=first, user=OTHER))
        frappe.set_user(OTHER)
        self.assertIsNone(find_file_by_url(first.file_url))

    def test_file_without_url_or_content_refused(self):
        victim = make_private_file(OWNER)
        frappe.set_user(OTHER)
        file = frappe.get_doc(
            {
                "doctype": "File",
                "file_name": victim.file_url.rsplit("/", 1)[1],
                "is_private": 1,
            }
        )
        with self.assertRaises(frappe.ValidationError):
            file.insert(ignore_permissions=True)

    def test_empty_upload_refused(self):
        frappe.set_user(OTHER)
        for content in (b"", ""):
            with self.subTest(content=content):
                file = frappe.get_doc(
                    {
                        "doctype": "File",
                        "file_name": "empty.txt",
                        "content": content,
                        "is_private": 1,
                    }
                )
                with self.assertRaises(frappe.MandatoryError) as ctx:
                    file.insert()
                self.assertIn("This file is empty", str(ctx.exception))

        file = frappe.get_doc({"doctype": "File", "is_private": 1})
        with self.assertRaises(frappe.MandatoryError) as ctx:
            file.insert()
        self.assertIn("must be set for File", str(ctx.exception))

    def test_upload_refused_when_no_free_name_is_found(self):
        with patch.object(HelpdeskFile, "_url_taken", return_value=True):
            with self.assertRaises(frappe.ValidationError) as ctx:
                make_private_file(OWNER)
        self.assertIn("Could not find a free name for this file", str(ctx.exception))

    def test_file_name_fixed_on_a_file_without_url(self):
        """Such a File is read from disk by its file_name."""
        victim = make_private_file(OWNER)
        # made before this check existed, or by a path that skips it
        stray = frappe.get_doc(
            {
                "doctype": "File",
                "file_name": "stray.txt",
                "is_private": 1,
            }
        )
        stray.name = frappe.generate_hash(length=10)
        stray.db_insert()
        frappe.db.set_value("File", stray.name, "owner", OTHER)

        frappe.set_user(OTHER)
        doc = frappe.get_doc("File", stray.name)
        doc.file_name = victim.file_url.rsplit("/", 1)[1]
        with self.assertRaises(frappe.PermissionError):
            doc.save()

    def test_disarm_embeds(self):
        kept = "/private/files/kept.png"
        html = (
            # an attribute value hiding a second match inside the first
            "<p title=\"embed='/private/files/a'\" embed=\"embed='/private/files/b'\">"
            f'<img embed="{kept}"></p>'
        )
        self.assertEqual(EMBED_PATTERN.findall(disarm_embeds(html, {kept})), [kept])
        self.assertIsNone(EMBED_PATTERN.search(disarm_embeds(html)))
        self.assertEqual(disarm_embeds(""), "")

    def test_disarm_embeds_compares_unescaped_paths(self):
        """The mail builder unescapes the path it reads, once; `keep` holds
        decoded paths and is never unescaped."""
        kept = "/private/files/Q&A.png"
        html = '<img embed="/private/files/Q&amp;A.png">'
        self.assertEqual(disarm_embeds(html, {kept}), html)
        self.assertIsNone(EMBED_PATTERN.search(disarm_embeds(html)))

        # a decoded name that looks like an entity keeps only itself
        kept = "/private/files/a&lowbar;b.png"
        other = '<p>embed="/private/files/a_b.png"</p>'
        self.assertIsNone(EMBED_PATTERN.search(disarm_embeds(other, {kept})))
        own = '<img embed="/private/files/a&amp;lowbar;b.png">'
        self.assertEqual(disarm_embeds(own, {kept}), own)

    def test_disarm_embeds_matches_inserting_at_each_match(self):
        """Cutting once at the end gives what inserting at each match gave."""

        def reference(html, keep):
            pos = 0
            while match := EMBED_PATTERN.search(html, pos):
                if unescape(match.group(1)) not in keep:
                    cut = match.start() + len("embed")
                    html = html[:cut] + "\u200b" + html[cut:]
                pos = match.start() + 1
            return html

        kept = "/private/files/kept.png"
        html = (
            "<p title=\"embed='/private/files/a'\" embed=\"embed='/private/files/b'\">"
            f'embed="{kept}" text embed=\'/files/c\' <img data-embed="{kept}">'
            "embedembed='x' embed=\"unclosed</p>"
        )
        for keep in (set(), {kept}):
            with self.subTest(keep=keep):
                self.assertEqual(disarm_embeds(html, keep), reference(html, keep))

    def test_disarm_embeds_is_linear(self):
        chunk = '<p embed="/private/files/x.png">a</p>'
        for html in (
            chunk * (2**20 // len(chunk)),  # about 1 MiB, 28,000 embeds
            'embed="a"' * (2**20 // 9),  # about 1 MiB, 116,000 embeds
        ):
            with self.subTest(html=html[:20]):
                started = time.monotonic()
                disarmed = disarm_embeds(html)
                # copying the string once per match took 30 to 40 s on these
                self.assertLess(time.monotonic() - started, 2)
                self.assertIsNone(EMBED_PATTERN.search(disarmed))

    def test_privacy_toggle_cannot_make_a_case_variant_url(self):
        """Frappe's toggle only checks that the exact path is free on disk."""
        name = f"probe{frappe.generate_hash(length=6)}"
        victim = make_private_file(OWNER, file_name=f"{name}.txt")
        public = make_private_file(OTHER, file_name=f"{name}.txt".upper(), is_private=0)
        # a public URL doesn't clash with the private one, so no rename
        self.assertEqual(public.file_url, "/files/" + f"{name}.txt".upper())
        frappe.set_user(OTHER)

        doc = frappe.get_doc("File", public.name)
        doc.is_private = 1
        with self.assertRaises(frappe.ValidationError):
            doc.save()

        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("File", public.name, "file_url"), public.file_url
        )
        self.assertEqual(
            frappe.db.get_value("File", victim.name, "file_url"), victim.file_url
        )

    def test_mention_mail_title_embeds_nothing(self):
        """The title names the mentioner, who chose their own name."""
        mentioner = frappe.get_doc(
            {
                "doctype": "User",
                "email": "file-mentioner@example.com",
                "first_name": 'Ann embed="/private/files/x.png"',
                "send_welcome_email": 0,
            }
        ).insert(ignore_permissions=True, ignore_if_duplicate=True)
        self.assertIn("embed=", mentioner.full_name, "the name is kept as typed")
        with patch("frappe.sendmail") as sendmail:
            frappe.get_doc(
                {
                    "doctype": "HD Notification",
                    "notification_type": "Mention",
                    "user_from": mentioner.name,
                    "user_to": OWNER,
                    "message": "<p>Hello</p>",
                }
            ).insert(ignore_permissions=True)
        sent = sendmail.call_args.kwargs
        for text in (sent["message"], sent["args"]["title"]):
            self.assertIsNone(EMBED_PATTERN.search(text))

    def test_mention_mail_embeds_nothing(self):
        notification = frappe.get_doc(
            {
                "doctype": "HD Notification",
                "message": '<p>embed="/private/files/x.png"</p>',
            }
        )
        self.assertIsNone(EMBED_PATTERN.search(notification.parse_html()))


# Each non-test frappe.sendmail call in the app, as (path in the app, function).
SENDMAIL_SITES = {
    ("helpdesk/doctype/hd_notification/hd_notification.py", "after_insert"),
    ("helpdesk/doctype/hd_ticket/hd_ticket.py", "handle_email_feedback"),
    ("helpdesk/doctype/hd_ticket/hd_ticket.py", "reply_via_agent"),
    ("helpdesk/doctype/hd_ticket/hd_ticket.py", "send_acknowledgement_email"),
    ("helpdesk/doctype/hd_ticket/hd_ticket.py", "send_reply_email_to_agent"),
}


def find_sendmail_sites() -> set[tuple[str, str]]:
    """(path in the app, enclosing function) of each `sendmail(...)` call
    outside tests."""
    root = frappe.get_app_path("helpdesk")
    sites = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("public", "__pycache__")]
        for filename in filenames:
            if not filename.endswith(".py") or filename.startswith("test_"):
                continue
            path = os.path.join(dirpath, filename)
            with open(path) as f:
                tree = ast.parse(f.read())
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(function):
                    callee = getattr(node, "func", None)
                    name = getattr(callee, "attr", None) or getattr(callee, "id", None)
                    if isinstance(node, ast.Call) and name == "sendmail":
                        sites.add((os.path.relpath(path, root), function.name))
    return sites


class TestMailSites(unittest.TestCase):
    def test_every_mail_path_disarms_embeds(self):
        self.assertEqual(
            find_sendmail_sites(),
            SENDMAIL_SITES,
            "A mail path was added or moved: route the new mail path through "
            "disarm_embeds, then update SENDMAIL_SITES.",
        )


class TestRemovePrivateMedia(unittest.TestCase):
    def assertRemoved(self, html, expected):
        self.assertEqual(remove_private_media(html), (expected, True))

    def assertKept(self, html):
        self.assertEqual(remove_private_media(html), (html, False))

    def test_any_element_loading_a_private_file_is_removed(self):
        for html in (
            '<audio src="/private/files/a.mp3"></audio>',
            '<embed src="/private/files/e.pdf">',
            '<object data="/private/files/o.pdf"></object>',
            '<input type="image" src="/private/files/i.png">',
            '<iframe src="/private/files/f.html"></iframe>',
            '<link rel="stylesheet" href="/private/files/s.css">',
            '<table background="/private/files/bg.png"><tr><td>x</td></tr></table>',
            '<img srcset="/files/a.png 1x, /private/q,/../files/b.png 2x">',
            # a browser reads the first value; the parser would keep the last
            '<img src="/private/files/first.png" src="/files/second.png">',
            '<img src="/files/first.png" src="/private/files/second.png">',
        ):
            with self.subTest(html=html):
                self.assertRemoved(f"<p>Hi</p>{html}", "<p>Hi</p>")
        for html in (
            '<svg><image href="/private/files/s.png"></image></svg>',
            '<svg><use xlink:href="/private/files/s.svg#x"></use></svg>',
            '<SVG><IMAGE XLINK:HREF="/private/files/s.png"/></SVG>',
        ):
            with self.subTest(html=html):
                self.assertRemoved(html, "<svg></svg>")
        self.assertRemoved(
            '<video><track src="/private/files/t.vtt"></video>', "<video></video>"
        )

    def test_links_to_private_files_are_kept(self):
        self.assertKept('<p><a href="/private/files/guide.pdf">guide</a></p>')
        self.assertKept('<map><area href="/private/files/guide.pdf"></map>')
        self.assertKept('<svg><a xlink:href="/private/files/guide.pdf">g</a></svg>')

    def test_css_naming_a_private_file_is_removed(self):
        for css in (
            "background:url(/private/files/x.png)",
            "background:URL( /private/./files/x.png )",
            "background:url(/\\70 rivate/files/x.png)",
            "background:url(/\\000070rivate/files/x.png)",
            "background:\\75 rl(/\\70\\72 ivate/files/x.png)",
            "background:url(/private/x\\)/../files/y.png)",
            "background:url('/\\70 rivate/files/x.png')",
            "background:image-set('/private/files/a.png' 1x)",
            "background:url(/%70rivate/files/x.png)",
            "background:url(\\2f private/files/x.png)",
            "background:url(/private/files/x.png",
        ):
            with self.subTest(css=css):
                self.assertRemoved(f'<p style="{css}">t</p>', "<p>t</p>")
                self.assertRemoved(f"<p>t</p><style>p{{{css}}}</style>", "<p>t</p>")
        self.assertRemoved(
            '<p style="background:url(&quot;/private/files/x.png&quot;)">t</p>',
            "<p>t</p>",
        )
        # in the attribute, an entity is decoded before the CSS escape
        self.assertRemoved(
            '<p style="background:url(/&#92;70 rivate/files/x.png)">t</p>',
            "<p>t</p>",
        )
        self.assertRemoved(
            '<a href="/files/a" style="background:url(/private/files/x.png)">l</a>',
            '<a href="/files/a">l</a>',
        )
        for html in (
            '<style>@import "/private/files/x.css";</style>',
            "<style>@import '/pri\\76 ate/files/x.css';</style>",
            '<style>/* " */ p{background:url(/private/files/x.png)}</style>',
            # a line break ends a string: what follows it is read anew
            '<style>@import "x\n"/*"; @import "/private/files/x.css";</style>',
            # an escaped line break joins a string's lines, a CRLF included
            '<style>@import "/pri\\\x0cvate/files/x.css";</style>',
            '<style>@import "/pri\\\r\nvate/files/x.css";</style>',
            # a hex escape takes the line break after it
            '<style>@import "/pri\\76\r\nate/files/x.css";</style>',
        ):
            with self.subTest(html=html):
                self.assertRemoved(f"<p>t</p>{html}", "<p>t</p>")
        # an SVG's style element decodes entities
        self.assertRemoved(
            "<svg><style>@import &quot;/private/files/x.css&quot;</style></svg>",
            "<svg></svg>",
        )

    def test_preload_and_refresh_naming_a_private_file_are_removed(self):
        for html in (
            '<link rel="preload" as="image" '
            'imagesrcset="/files/a.png 1x, /private/files/b.png 2x">',
            '<meta http-equiv="refresh" content="0;url=/private/files/x.pdf">',
            '<meta http-equiv="refresh" content="0; URL=\'private/files/x.pdf\'">',
            '<meta http-equiv="refresh" content="5, ../private/./files/x.pdf">',
            '<meta http-equiv="refresh" content="0 private/files/x.pdf">',
        ):
            with self.subTest(html=html):
                self.assertRemoved(f"<p>Hi</p>{html}", "<p>Hi</p>")
        self.assertKept(
            '<link rel="preload" as="image" imagesrcset="/files/private.png 2x">'
            '<meta http-equiv="refresh" content="0;url=/files/private.pdf">'
        )

    def test_ping_naming_a_private_file_is_removed(self):
        # a link may name a private file; its ping loads one unasked
        self.assertRemoved(
            '<a href="/private/files/g.pdf" ping="/p /private/files/x">l</a>',
            '<a href="/private/files/g.pdf">l</a>',
        )
        self.assertRemoved(
            '<map><area href="/files/g.pdf" ping="/private/files/x"></map>',
            '<map><area href="/files/g.pdf"/></map>',
        )
        self.assertKept('<a href="/files/g.pdf" ping="/files/private">l</a>')

    def test_svg_paint_naming_a_private_file_is_removed(self):
        for attribute in (
            "fill",
            "stroke",
            "clip-path",
            "mask",
            "filter",
            "marker-start",
            "marker-mid",
            "marker-end",
            "cursor",
        ):
            with self.subTest(attribute=attribute):
                self.assertRemoved(
                    f'<svg><rect {attribute}="url(/private/files/s.svg#a)" '
                    'width="1"></rect></svg>',
                    '<svg><rect width="1"></rect></svg>',
                )
                self.assertRemoved(
                    f'<svg><rect {attribute}="url(/\\70 rivate/files/s.svg#a)">'
                    "</rect></svg>",
                    "<svg><rect></rect></svg>",
                )
                self.assertKept(
                    f'<svg><rect {attribute}="url(/files/private.svg#a)"></rect></svg>'
                )

    def test_css_that_only_says_private_is_kept(self):
        for html in (
            # an Outlook paste: the word in a font's name, escapes in another
            "<p style=\"font-family:'Private Sans', \\5FAE\\8F6F\\96C5\\9ED1\">t</p>",
            '<style>p{font-family:"Private Sans"}</style><p>private</p>',
            '<p style="background:url(/files/private.png)">t</p>',
            "<p>see /private/files/x.pdf (or \\ this)</p>",
        ):
            with self.subTest(html=html):
                self.assertKept(html)

    def test_public_files_are_kept(self):
        self.assertKept(
            '<img src="/files/logo.png" srcset="/files/logo@2x.png 2x">'
            '<video poster="/files/f.png"><source src="/files/v.mp4"></video>'
            '<table background="/files/bg.png"></table>'
        )
        self.assertEqual(remove_private_media(""), ("", False))

    def test_text_that_cant_name_a_private_file_is_not_parsed(self):
        with patch("helpdesk.file_access.BeautifulSoup") as soup:
            self.assertKept('<img src="/files/a.png"><p style="color:red">x</p>')
        soup.assert_not_called()
        # a backslash may start a CSS escape, which spells "private" unseen
        html = '<p style="background:url(/\\70 rivate/files/x.png)">t</p>'
        self.assertNotIn("private", html)
        self.assertRemoved(html, "<p>t</p>")

    def test_css_is_read_in_linear_time(self):
        # quadratic scans of these take minutes; each stays far under a second
        for css in (
            "\\" * 400_000,
            "url(" * 200_000,
            "(" * 400_000,
            "'" * 400_000,
            "/*" * 200_000,
            "\\70 " * 100_000,
            "".join(f"url({i})" for i in range(100_000)),
        ):
            for html in (
                f"<style>{css}private</style>",
                f'<p style="{css}private">t</p>',
            ):
                with self.subTest(html=html[:12]):
                    started = time.monotonic()
                    remove_private_media(html)
                    self.assertLess(time.monotonic() - started, 1)

    def test_url_lists_are_read_in_linear_time(self):
        for html in (
            '<meta content="{}private">'.format(";url=" * 100_000),
            '<link imagesrcset="{}private">'.format("a, " * 150_000),
            '<a ping="{}private">l</a>'.format("/p " * 150_000),
            '<svg><rect fill="{}private"></rect></svg>'.format("url(" * 100_000),
        ):
            with self.subTest(html=html[:12]):
                started = time.monotonic()
                remove_private_media(html)
                self.assertLess(time.monotonic() - started, 1)
