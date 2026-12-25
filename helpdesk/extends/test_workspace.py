import json

import frappe
from frappe import client as frappe_client
from frappe.desk.doctype.workspace import workspace as frappe_workspace
from frappe.desk.form.save import savedocs
from frappe.tests.utils import FrappeTestCase

from helpdesk.extends.document import check_row_parent
from helpdesk.extends.workspace import check_workspace_row
from helpdesk.overrides.workspace import duplicate_page
from helpdesk.test_utils import (
    delete_doc_as,
    frappe_flag,
    insert_as,
    make_agent,
    set_value_as,
    share_doc_as,
)

AGENT = "workspace.agent@example.com"
OTHER = "workspace.other@example.com"
MANAGER = "workspace.manager@example.com"
SYSTEM_MANAGER = "workspace.system@example.com"
# The refusals of check_workspace_row and check_row_parent
PAGE = "Only a Workspace Manager can change the workspace"
ROW_MOVED = "Only a System Manager can move a row to another document"
ROW_TYPE = "A row's parent document type must be the exact name of a DocType"
# Spellings the database matches to Workspace
SPELLINGS = ("workspace", "WORKSPACE", "Workspace ", "Wörkspace")
CONTENT = '[{"id":"b0","type":"paragraph","data":{"text":"hello","col":12}}]'


def private_page(title, user, **extra):
    return {
        "doctype": "Workspace",
        "title": title,
        "label": f"{title}-{user}",
        "for_user": user,
        "public": 0,
        "content": CONTENT,
        **extra,
    }


def as_user(user, method, *args, **kwargs):
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return method(*args, **kwargs)
    finally:
        frappe.set_user(previous)


# As user, past Frappe's permission checks, as the sidebar's methods write: the
# guard ignores ignore_permissions, so these test it whatever the site's
# Workspace permissions are (a site may have taken Desk User's write).
def save_as(user, name, values):
    def save():
        doc = frappe.get_doc("Workspace", name)
        doc.update(values)
        return doc.save(ignore_permissions=True)

    return as_user(user, save)


def delete_as(user, name):
    return as_user(user, frappe.delete_doc, "Workspace", name, ignore_permissions=True)


def rename_as(user, name, new_name):
    from frappe.model.rename_doc import rename_doc

    return as_user(
        user,
        rename_doc,
        "Workspace",
        name,
        new_name,
        ignore_permissions=True,
        show_alert=False,
    )


def insert_past_permissions_as(user, page):
    return as_user(user, lambda: frappe.get_doc(page).insert(ignore_permissions=True))


class TestWorkspaceOwnership(FrappeTestCase):
    """Only Workspace Managers write a public Workspace or another user's private
    one. Frappe's own public check is off under tests (disable_saving_as_public),
    so every refusal here is the fork's."""

    def setUp(self) -> None:
        make_agent(AGENT, "Workspace Agent")
        make_agent(OTHER, "Workspace Other")
        make_agent(MANAGER, "Workspace Manager")
        frappe.get_doc("User", MANAGER).add_roles("Workspace Manager")
        self.others = frappe.get_doc(private_page("Others Page", OTHER)).insert(
            ignore_permissions=True
        )
        self.public = frappe.get_doc(
            {
                "doctype": "Workspace",
                "title": "Shared Test Page",
                "label": "Shared Test Page",
                "public": 1,
                "content": CONTENT,
            }
        ).insert(ignore_permissions=True)
        self.own = frappe.get_doc(private_page("Own Page", AGENT)).insert(
            ignore_permissions=True
        )

    def tearDown(self) -> None:
        frappe.db.rollback()
        frappe.set_user("Administrator")

    def assertRefused(self, method, *args, **kwargs):
        with self.assertRaises(frappe.PermissionError):
            method(*args, **kwargs)

    def test_agent_can_not_create_a_page_for_someone_else(self) -> None:
        # Desk User keeps create, so over REST too.
        self.assertRefused(insert_as, AGENT, private_page("Planted", OTHER))
        for page in (private_page("Planted", OTHER), private_page("Nobody", "")):
            self.assertRefused(insert_past_permissions_as, AGENT, page)

    def test_agent_can_not_create_a_public_page(self) -> None:
        page = private_page("Public Try", AGENT, public=1)
        self.assertRefused(insert_past_permissions_as, AGENT, page)

    def test_agent_can_not_change_someone_elses_page(self) -> None:
        self.assertRefused(save_as, AGENT, self.others.name, {"content": "[]"})
        self.assertRefused(save_as, AGENT, self.others.name, {"for_user": AGENT})

    def test_agent_can_not_make_a_public_page_private(self) -> None:
        self.assertRefused(save_as, AGENT, self.public.name, {"public": 0})
        self.assertRefused(
            save_as,
            AGENT,
            self.public.name,
            {"public": 0, "for_user": AGENT},
        )
        self.assertEqual(
            frappe.db.get_value("Workspace", self.public.name, "public"), 1
        )

    def test_agent_can_not_move_or_publish_their_own_page(self) -> None:
        self.assertRefused(save_as, AGENT, self.own.name, {"for_user": OTHER})
        self.assertRefused(save_as, AGENT, self.own.name, {"public": 1})

    def test_a_share_with_write_does_not_help(self) -> None:
        # Desk User may share any Workspace, and a share with write grants write.
        share_doc_as("Administrator", "Workspace", self.others.name, AGENT, write=1)
        self.assertRefused(
            set_value_as, AGENT, "Workspace", self.others.name, {"content": "[]"}
        )

    def test_agent_can_not_delete_or_rename_someone_elses_page(self) -> None:
        self.assertRefused(delete_as, AGENT, self.others.name)
        # Frappe's own on_trash refuses a public page first.
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            delete_as(AGENT, self.public.name)
        self.assertRefused(rename_as, AGENT, self.others.name, f"Mine-{AGENT}")
        self.assertTrue(frappe.db.exists("Workspace", self.others.name))
        self.assertTrue(frappe.db.exists("Workspace", self.public.name))

    def test_agent_changes_their_own_page(self) -> None:
        save_as(AGENT, self.own.name, {"content": "[]"})
        self.assertEqual(
            frappe.db.get_value("Workspace", self.own.name, "content"), "[]"
        )
        delete_as(AGENT, self.own.name)
        self.assertFalse(frappe.db.exists("Workspace", self.own.name))

    def test_the_sidebar_methods_still_work_for_an_agent(self) -> None:
        name = f"Sidebar Page-{AGENT}"
        new = {
            "title": "Sidebar Page",
            "icon": "",
            "indicator_color": "",
            "parent_page": "",
            "public": 0,
            "for_user": AGENT,
            "label": name,
            "content": "[]",
        }
        as_user(AGENT, frappe_workspace.new_page, json.dumps(new))
        header = '<span class="h4"><b>Mine</b></span>'
        blocks = json.dumps(
            [{"id": "h", "type": "header", "data": {"text": header, "col": 12}}]
        )
        as_user(AGENT, frappe_workspace.save_page, "Sidebar Page", 0, "{}", blocks)
        stored = json.loads(frappe.db.get_value("Workspace", name, "content"))
        self.assertEqual(stored[0]["data"]["text"], header)
        as_user(AGENT, frappe_workspace.hide_page, name)
        self.assertEqual(frappe.db.get_value("Workspace", name, "is_hidden"), 1)
        as_user(AGENT, frappe_workspace.unhide_page, name)
        as_user(
            AGENT, frappe_workspace.update_page, name, "Renamed Page", "", "", "", 0
        )
        renamed = f"Renamed Page-{AGENT}"
        self.assertTrue(frappe.db.exists("Workspace", renamed))
        page = {"name": renamed, "public": 0, "title": "Renamed Page"}
        as_user(AGENT, frappe_workspace.delete_page, json.dumps(page))
        self.assertFalse(frappe.db.exists("Workspace", renamed))

    def test_update_page_is_refused_when_it_would_move_someone_elses_page(self):
        # Frappe's update_page re-saves every private page whose parent_page is
        # the edited page's title, whoever owns it. The guard refuses the whole
        # call rather than let one agent re-parent another's page (AGENTS.md,
        # Known behaviour); the other user's page is left as it was.
        frappe.get_doc(private_page("Child", OTHER, parent_page="Own Page")).insert(
            ignore_permissions=True
        )
        with self.assertRaises(frappe.PermissionError) as refused:
            as_user(
                AGENT,
                frappe_workspace.update_page,
                self.own.name,
                "Own Page",
                "",
                "",
                "",
                0,
            )
        self.assertIn(f"Child-{OTHER}", str(refused.exception))
        self.assertEqual(
            frappe.db.get_value("Workspace", f"Child-{OTHER}", "parent_page"),
            "Own Page",
        )

    def test_the_refusal_names_the_page_as_text(self) -> None:
        # The message is shown as HTML; names can't hold "<" but can hold "&".
        page = private_page("Q & A", OTHER)
        with self.assertRaises(frappe.PermissionError) as refused:
            insert_past_permissions_as(AGENT, page)
        self.assertIn(f"Q &amp; A-{OTHER}", str(refused.exception))

    def test_a_workspace_manager_may_change_any_page(self) -> None:
        save_as(MANAGER, self.others.name, {"content": "[]"})
        save_as(MANAGER, self.public.name, {"is_hidden": 1})
        delete_as(MANAGER, self.others.name)
        self.assertFalse(frappe.db.exists("Workspace", self.others.name))


def shortcut(label="Link"):
    return {"type": "URL", "label": label, "url": "https://example.com"}


def new_row(page, label="Planted"):
    return {
        "doctype": "Workspace Shortcut",
        "parenttype": "Workspace",
        "parent": page,
        "parentfield": "shortcuts",
        **shortcut(label),
    }


def stored_row(doctype, name, **changes):
    return {**frappe.get_doc(doctype, name).as_dict(), **changes}


def row_of(page):
    return frappe.db.get_value(
        "Workspace Shortcut", {"parenttype": "Workspace", "parent": page}, "name"
    )


def client_save_as(user, row):
    return as_user(user, frappe_client.save, row)


def savedocs_as(user, row):
    row = {**row, "__islocal": 1, "name": "new-workspace-shortcut-1"}
    return as_user(user, savedocs, json.dumps(row, default=str), "Save")


def insert_row_past_permissions_as(user, row):
    return as_user(user, lambda: frappe.get_doc(row).insert(ignore_permissions=True))


def delete_row_as(user, name, **kwargs):
    # As DELETE /api/resource/<child doctype>/<name> does: the row on its own.
    return as_user(user, frappe.delete_doc, "Workspace Shortcut", name, **kwargs)


class WorkspaceRowsCase(FrappeTestCase):
    """Pages, each with one shortcut row, for the tests below."""

    def setUp(self) -> None:
        make_agent(AGENT, "Workspace Agent")
        make_agent(OTHER, "Workspace Other")
        make_agent(MANAGER, "Workspace Manager")
        make_agent(SYSTEM_MANAGER, "Workspace System")
        frappe.get_doc("User", MANAGER).add_roles("Workspace Manager")
        frappe.get_doc("User", SYSTEM_MANAGER).add_roles("System Manager")
        frappe.get_doc("User", OTHER).add_roles("Agent")
        rows = {"shortcuts": [shortcut()]}
        self.others = frappe.get_doc(private_page("Others Page", OTHER, **rows))
        self.others.insert(ignore_permissions=True)
        self.public = frappe.get_doc(
            {
                "doctype": "Workspace",
                "title": "Shared Test Page",
                "label": "Shared Test Page",
                "public": 1,
                "content": CONTENT,
                **rows,
            }
        ).insert(ignore_permissions=True)
        self.own = frappe.get_doc(private_page("Own Page", AGENT, **rows))
        self.own.insert(ignore_permissions=True)

    def tearDown(self) -> None:
        frappe.db.rollback()
        frappe.set_user("Administrator")

    def assertRefused(self, message, method, *args, **kwargs):
        """method fails with the refusal whose message matches message."""
        with self.assertRaisesRegex(frappe.PermissionError, message):
            method(*args, **kwargs)

    def assertNotPlanted(self, *pages):
        for page in pages:
            self.assertFalse(
                frappe.db.exists(
                    "Workspace Shortcut", {"parent": page, "label": "Planted"}
                )
            )


class TestWorkspaceRows(WorkspaceRowsCase):
    """A Workspace's child rows written on their own run none of the page's
    hooks; check_workspace_row holds them to the page's rule, and
    check_row_parent keeps any stored row on its parent."""

    def test_agent_can_not_add_a_row_to_a_public_page(self) -> None:
        # Desk User keeps create on Workspace, and Frappe checks a new row
        # against the parent's create right.
        page = self.public.name
        self.assertRefused(PAGE, insert_as, AGENT, new_row(page))
        self.assertRefused(PAGE, client_save_as, AGENT, new_row(page))
        self.assertRefused(PAGE, savedocs_as, AGENT, new_row(page))
        self.assertRefused(PAGE, insert_row_past_permissions_as, AGENT, new_row(page))
        self.assertNotPlanted(page)

    def test_agent_can_not_add_a_row_to_someone_elses_page(self) -> None:
        page = self.others.name
        # Frappe's own check on another user's private page refuses these first.
        for method in (insert_as, client_save_as):
            with self.assertRaises(frappe.PermissionError):
                method(AGENT, new_row(page))
        self.assertRefused(PAGE, insert_row_past_permissions_as, AGENT, new_row(page))
        self.assertNotPlanted(page)

    def test_agent_can_not_change_a_row_of_a_public_page(self) -> None:
        row = row_of(self.public.name)
        changed = stored_row("Workspace Shortcut", row, label="Changed")
        self.assertRefused(PAGE, client_save_as, AGENT, changed)
        self.assertEqual(
            frappe.db.get_value("Workspace Shortcut", row, "label"), "Link"
        )

    def test_agent_can_not_move_a_row_onto_or_off_a_page(self) -> None:
        own_row, public_row = row_of(self.own.name), row_of(self.public.name)
        onto = stored_row("Workspace Shortcut", own_row, parent=self.public.name)
        off = stored_row("Workspace Shortcut", public_row, parent=self.own.name)
        self.assertRefused(ROW_MOVED, client_save_as, AGENT, onto)
        self.assertRefused(ROW_MOVED, client_save_as, AGENT, off)
        self.assertEqual(
            frappe.db.get_value("Workspace Shortcut", own_row, "parent"),
            self.own.name,
        )
        self.assertEqual(
            frappe.db.get_value("Workspace Shortcut", public_row, "parent"),
            self.public.name,
        )

    def test_agent_can_not_move_a_role_row_from_another_parent(self) -> None:
        # Moving a Has Role row off a document strips the restriction it set;
        # Frappe checks write only on the row's new parent.
        row = frappe.db.get_value(
            "Has Role", {"parenttype": "User", "parent": OTHER, "role": "Agent"}
        )
        moved = stored_row(
            "Has Role",
            row,
            parenttype="Workspace",
            parent=self.own.name,
            parentfield="roles",
        )
        self.assertRefused(ROW_MOVED, client_save_as, AGENT, moved)
        self.assertEqual(
            frappe.db.get_value("Has Role", row, ["parenttype", "parent"]),
            ("User", OTHER),
        )

    def test_a_system_manager_may_move_a_row(self) -> None:
        page = frappe.get_doc(private_page("System Page", SYSTEM_MANAGER))
        page.insert(ignore_permissions=True)
        row = frappe.db.get_value(
            "Has Role", {"parenttype": "User", "parent": OTHER, "role": "Agent"}
        )
        moved = stored_row(
            "Has Role",
            row,
            parenttype="Workspace",
            parent=page.name,
            parentfield="roles",
        )
        client_save_as(SYSTEM_MANAGER, moved)
        self.assertEqual(
            frappe.db.get_value("Has Role", row, ["parenttype", "parent"]),
            ("Workspace", page.name),
        )

    def test_agent_can_not_delete_a_row_on_its_own(self) -> None:
        public_row, others_row = row_of(self.public.name), row_of(self.others.name)
        self.assertRefused(PAGE, delete_row_as, AGENT, public_row)
        self.assertRefused(PAGE, delete_doc_as, AGENT, "Workspace Shortcut", public_row)
        self.assertRefused(
            PAGE, delete_row_as, AGENT, others_row, ignore_permissions=True
        )
        self.assertTrue(frappe.db.exists("Workspace Shortcut", public_row))
        self.assertTrue(frappe.db.exists("Workspace Shortcut", others_row))

    def test_a_parenttype_in_another_spelling_is_refused(self) -> None:
        # The database matches these to Workspace, so Frappe checks the row
        # against the real page.
        page = self.public.name
        for parenttype in SPELLINGS:
            row = {**new_row(page), "parenttype": parenttype}
            with self.subTest(parenttype=parenttype):
                self.assertRefused(ROW_TYPE, client_save_as, AGENT, row)
                self.assertRefused(ROW_TYPE, savedocs_as, AGENT, row)
                self.assertRefused(ROW_TYPE, insert_row_past_permissions_as, AGENT, row)
                self.assertRefused(ROW_TYPE, client_save_as, MANAGER, row)
                self.assertRefused(ROW_TYPE, client_save_as, SYSTEM_MANAGER, row)
        self.assertNotPlanted(page)

    def test_the_page_rule_holds_for_any_spelling_on_its_own(self) -> None:
        # Without check_row_parent: the guard called alone, and a delete, which
        # only check_workspace_row sees.
        for parenttype in SPELLINGS:
            row = frappe.get_doc(
                {**new_row(self.public.name), "parenttype": parenttype}
            )
            with self.subTest(parenttype=parenttype):
                self.assertRefused(PAGE, as_user, AGENT, check_workspace_row, row)
        stored = row_of(self.public.name)
        frappe.db.set_value("Workspace Shortcut", stored, "parenttype", "workspace")
        self.assertRefused(PAGE, delete_row_as, AGENT, stored, ignore_permissions=True)
        self.assertTrue(frappe.db.exists("Workspace Shortcut", stored))

    def test_agent_changes_rows_of_their_own_page(self) -> None:
        page = self.own.name
        insert_as(AGENT, new_row(page, "Inserted"))
        saved = client_save_as(AGENT, new_row(page, "Saved"))
        insert_row_past_permissions_as(AGENT, new_row(page, "Direct"))
        client_save_as(
            AGENT, stored_row("Workspace Shortcut", saved["name"], label="Renamed")
        )
        labels = set(
            frappe.get_all("Workspace Shortcut", {"parent": page}, pluck="label")
        )
        self.assertEqual(labels, {"Link", "Inserted", "Renamed", "Direct"})
        delete_row_as(AGENT, saved["name"])
        self.assertFalse(frappe.db.exists("Workspace Shortcut", saved["name"]))

    def test_a_workspace_manager_may_change_any_pages_rows(self) -> None:
        client_save_as(MANAGER, new_row(self.public.name, "Managed"))
        others_row = row_of(self.others.name)
        delete_row_as(MANAGER, others_row)
        self.assertTrue(
            frappe.db.exists(
                "Workspace Shortcut", {"parent": self.public.name, "label": "Managed"}
            )
        )
        self.assertFalse(frappe.db.exists("Workspace Shortcut", others_row))

    def test_sort_pages_sorts_only_the_agents_own_pages(self) -> None:
        mine = json.dumps([{"title": "Own Page", "parent_page": ""}])
        public = json.dumps([{"title": "Shared Test Page", "parent_page": ""}])
        sequence = frappe.db.get_value("Workspace", self.public.name, "sequence_id")
        self.assertTrue(as_user(AGENT, frappe_workspace.sort_pages, "[]", mine))
        self.assertEqual(
            frappe.db.get_value("Workspace", self.own.name, "sequence_id"), 1
        )
        self.assertFalse(as_user(AGENT, frappe_workspace.sort_pages, public, "[]"))
        self.assertEqual(
            frappe.db.get_value("Workspace", self.public.name, "sequence_id"),
            sequence,
        )
        self.assertTrue(as_user(MANAGER, frappe_workspace.sort_pages, public, "[]"))
        self.assertEqual(
            frappe.db.get_value("Workspace", self.public.name, "sequence_id"), 1
        )


class TestRowParent(WorkspaceRowsCase):
    """check_row_parent: a row saved on its own names its parent's DocType
    exactly, and only a System Manager moves a stored row."""

    def test_a_workspace_manager_can_not_move_a_row(self) -> None:
        row = row_of(self.others.name)
        moved = stored_row("Workspace Shortcut", row, parent=self.public.name)
        self.assertRefused(ROW_MOVED, client_save_as, MANAGER, moved)
        role = frappe.db.get_value(
            "Has Role", {"parenttype": "User", "parent": OTHER, "role": "Agent"}
        )
        moved = stored_row(
            "Has Role",
            role,
            parenttype="Workspace",
            parent=self.public.name,
            parentfield="roles",
        )
        self.assertRefused(ROW_MOVED, client_save_as, MANAGER, moved)
        self.assertEqual(
            frappe.db.get_value("Workspace Shortcut", row, "parent"), self.others.name
        )
        self.assertEqual(
            frappe.db.get_value("Has Role", role, ["parenttype", "parent"]),
            ("User", OTHER),
        )

    def test_the_guard_refuses_another_spelling_on_its_own(self) -> None:
        for parenttype in SPELLINGS:
            row = frappe.get_doc({**new_row(self.own.name), "parenttype": parenttype})
            with self.subTest(parenttype=parenttype):
                self.assertRefused(ROW_TYPE, check_row_parent, row)
        # A parenttype that isn't a string never reaches the database lookup.
        row = frappe.get_doc({**new_row(self.own.name), "parenttype": ["Workspace"]})
        self.assertRefused(ROW_TYPE, check_row_parent, row)
        # A parenttype naming no DocType, as DefaultValue's do, is left alone.
        check_row_parent(
            frappe.get_doc({**new_row(self.own.name), "parenttype": "__default"})
        )

    def test_another_doctypes_row_saved_in_place_is_left_alone(self) -> None:
        # The agent may write their own board; neither guard stops a row of it.
        board = insert_as(
            AGENT,
            {
                "doctype": "Kanban Board",
                "kanban_board_name": "Row Parent Board",
                "reference_doctype": "ToDo",
                "field_name": "status",
                "columns": [{"column_name": "Open"}],
            },
        )
        column = board["columns"][0]["name"]
        changed = stored_row("Kanban Board Column", column, indicator="Red")
        client_save_as(AGENT, changed)
        self.assertEqual(
            frappe.db.get_value("Kanban Board Column", column, "indicator"), "Red"
        )

    def test_setting_up_writes_any_page_and_row(self) -> None:
        with frappe_flag("in_migrate"):
            insert_row_past_permissions_as(AGENT, new_row(self.public.name))
            row = row_of(self.others.name)
            client_save_as(
                AGENT, stored_row("Workspace Shortcut", row, parent=self.own.name)
            )
            insert_past_permissions_as(AGENT, private_page("Migrated", AGENT, public=1))
        self.assertTrue(
            frappe.db.exists(
                "Workspace Shortcut", {"parent": self.public.name, "label": "Planted"}
            )
        )
        self.assertEqual(
            frappe.db.get_value("Workspace Shortcut", row, "parent"), self.own.name
        )


def copy_of(title, public=0):
    return json.dumps(
        {
            "title": title,
            "icon": "",
            "indicator_color": "",
            "parent": "",
            "is_public": public,
        }
    )


class TestDuplicatePage(WorkspaceRowsCase):
    """duplicate_page copies only a page the user may read."""

    def test_the_override_is_wired(self) -> None:
        hooks = frappe.get_hooks("override_whitelisted_methods")
        self.assertEqual(
            hooks["frappe.desk.doctype.workspace.workspace.duplicate_page"][-1],
            "helpdesk.overrides.workspace.duplicate_page",
        )

    def test_agent_duplicates_a_public_page_as_their_own(self) -> None:
        copy = as_user(AGENT, duplicate_page, self.public.name, copy_of("Copy"))
        self.assertEqual(
            (copy.name, copy.for_user, copy.public), (f"Copy-{AGENT}", AGENT, 0)
        )
        self.assertTrue(row_of(copy.name))

    def test_agent_can_not_duplicate_someone_elses_page(self) -> None:
        with self.assertRaises(frappe.PermissionError):
            as_user(AGENT, duplicate_page, self.others.name, copy_of("Copy"))
        self.assertFalse(frappe.db.exists("Workspace", f"Copy-{AGENT}"))

    def test_agent_can_not_duplicate_as_a_public_page(self) -> None:
        self.assertIsNone(
            as_user(AGENT, duplicate_page, self.own.name, copy_of("Copy", public=1))
        )
        self.assertFalse(frappe.db.exists("Workspace", "Copy"))
