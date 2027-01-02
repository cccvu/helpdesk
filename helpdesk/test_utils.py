import base64
import io
from contextlib import contextmanager
from datetime import datetime

import frappe
from frappe.core.doctype.communication.test_communication import create_email_account
from frappe.utils import add_to_date, getdate
from PIL import Image

from helpdesk.api.settings.field_dependency import create_update_field_dependency
from helpdesk.consts import DEFAULT_SLA
from helpdesk.integrations.erpnext.utils import create_customer_field
from helpdesk.utils import get_customers, is_frappe_version

if is_frappe_version("16", above=True):
    from frappe.tests.utils import make_test_objects
else:
    from frappe.test_runner import make_test_objects


SLA_PRIORITY_NAME = "SLA Priority"
TEST_HOLIDAY_LIST_NAME = "Test Holiday List"
TEST_HOLIDAY_LIST_FROM = "2000-01-01"
TEST_HOLIDAY_LIST_TO = "2099-12-31"


def before_tests():
    from helpdesk.overrides.document_update import refuse_identity_changes

    # Every test runs with the update guard on, as requests and jobs do (hooks.py).
    refuse_identity_changes()
    frappe.db.set_single_value("HD Settings", "skip_email_workflow", 0)  # nosemgrep
    frappe.db.set_single_value(
        "HD Settings", "enable_email_ticket_feedback", 0
    )  # nosemgrep
    frappe.db.set_single_value("HD Settings", "default_priority", None)
    # frappe.flags.mute_emails = True
    make_holiday_list()
    make_new_sla()
    make_test_objects("Email Domain", reset=True)
    create_email_account()
    create_customer_field()
    complete_erpnext_setup()
    frappe.db.commit()  # nosemgrep


def make_new_sla():
    condition = "doc.priority in ['High', 'Urgent', 'Low']"
    sla_doc = make_sla(SLA_PRIORITY_NAME, condition)
    sla_doc = sla_doc.reload()
    sla_doc.holiday_list = TEST_HOLIDAY_LIST_NAME

    sla_doc.support_and_resolution = []
    for day in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]:
        service_day = frappe.get_doc(
            {
                "doctype": "HD Service Day",
                "workday": day,
                "start_time": "10:00:00",
                "end_time": "18:00:00",
            }
        )
        sla_doc.append("support_and_resolution", service_day)

    low_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 0,
            "priority": "Low",
            "response_time": 60 * 60 * 24,
            "resolution_time": 60 * 60 * 72,
        }
    )

    medium_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 1,
            "priority": "Medium",
            "response_time": 60 * 60 * 8,
            "resolution_time": 60 * 60 * 24,
        }
    )

    high_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 0,
            "priority": "High",
            "response_time": 60 * 60 * 1,
            "resolution_time": 60 * 60 * 4,
        }
    )

    urgent_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 0,
            "priority": "Urgent",
            "response_time": 60 * 30,
            "resolution_time": 60 * 60 * 2,
        }
    )
    sla_doc.priorities = []
    sla_doc.append("priorities", low_priority)
    sla_doc.append("priorities", medium_priority)
    sla_doc.append("priorities", high_priority)
    sla_doc.append("priorities", urgent_priority)

    sla_doc.save()


def make_holiday_list():
    # A fixed range, not one around today: tests add holidays in the current
    # week, which can span New Year, and a reused site keeps an older list.
    if frappe.db.exists("HD Service Holiday List", TEST_HOLIDAY_LIST_NAME):
        frappe.db.set_value(
            "HD Service Holiday List",
            TEST_HOLIDAY_LIST_NAME,
            {"from_date": TEST_HOLIDAY_LIST_FROM, "to_date": TEST_HOLIDAY_LIST_TO},
        )
        return
    frappe.get_doc(
        {
            "doctype": "HD Service Holiday List",
            "holiday_list_name": TEST_HOLIDAY_LIST_NAME,
            "from_date": TEST_HOLIDAY_LIST_FROM,
            "to_date": TEST_HOLIDAY_LIST_TO,
        }
    ).insert()


def make_sla(
    sla_name: str = "Test SLA",
    condition: str = "",
    rank: int = 0,
    priorities: list[str] | None = None,
):
    """Copy the seeded SLA, or update and re-enable an existing `sla_name` (an
    earlier run on the same site leaves it disabled). An update sets only
    enabled, condition, default_sla, rank and the given priorities; other fields
    keep their values. `priorities` replaces the priority rows, the first
    becoming the default priority, each row slower than the one before."""
    doctype = "HD Service Level Agreement"
    exists = frappe.db.exists(doctype, sla_name)
    if exists:
        sla_doc = frappe.get_doc(doctype, sla_name)
    else:
        sla_doc = frappe.copy_doc(frappe.get_doc(doctype, DEFAULT_SLA))
        sla_doc.service_level = sla_name
    sla_doc.enabled = 1
    sla_doc.condition = condition
    sla_doc.default_sla = 0
    sla_doc.rank = rank
    if priorities:
        sla_doc.priorities = []
        for index, priority in enumerate(priorities):
            sla_doc.append(
                "priorities",
                {
                    "priority": priority,
                    "default_priority": index == 0,
                    "response_time": 60 * 60 * (index + 1),
                    "resolution_time": 60 * 60 * 4 * (index + 1),
                },
            )
    if exists:
        sla_doc.save(ignore_permissions=True)
    else:
        sla_doc.insert(ignore_permissions=True)
    return sla_doc


def make_priority(name: str):
    """Create an HD Ticket Priority. It is not added to any SLA."""
    if frappe.db.exists("HD Ticket Priority", name):
        return frappe.get_doc("HD Ticket Priority", name)
    return frappe.get_doc({"doctype": "HD Ticket Priority", "name": name}).insert(
        ignore_permissions=True
    )


def make_form_script(
    name: str, script: str, customer_portal: bool = False, new_page: bool = False
):
    """Insert an enabled HD Ticket form script named `name`, for the customer
    portal or for agents, on the new-ticket page or the ticket page."""
    doc = frappe.get_doc(
        {
            "doctype": "HD Form Script",
            "dt": "HD Ticket",
            "script": script,
            "enabled": 1,
            "apply_to_customer_portal": int(customer_portal),
            "apply_on_new_page": int(new_page),
        }
    )
    doc.name = name
    return doc.insert(ignore_permissions=True)


def make_ticket(
    subject: str = "Test Ticket",
    description: str = "This is a test ticket.",
    save: bool = True,
    **args,
):
    """
    Creates a test HD Ticket with the given subject, description, priority, and ticket type.
    """
    ticket = frappe.get_doc(
        {"doctype": "HD Ticket", "subject": subject, "description": description, **args}
    )
    if save:
        ticket.insert(ignore_if_duplicate=True, ignore_permissions=True)
    return ticket


def create_agent(
    email: str, first_name: str | None = None, last_name: str | None = None
):
    """
    Creates a test agent user with the Agent role.
    """
    if not frappe.db.exists("User", email):
        user = frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": first_name or email.split("@")[0],
                "last_name": last_name or "Agent",
                "send_welcome_email": 0,
            }
        )
        user.insert(ignore_permissions=True)
    else:
        user = frappe.get_doc("User", email)

    if "Agent" not in frappe.get_roles(email):
        user.add_roles("Agent")

    agent_name = f"{user.first_name} {user.last_name or ''}".strip()
    existing_agent = frappe.db.exists("HD Agent", {"user": email})
    if not existing_agent:
        frappe.get_doc(
            {
                "doctype": "HD Agent",
                "user": email,
                "agent_name": agent_name or email,
                "is_active": 1,
            }
        ).insert(ignore_permissions=True)

    return user


def get_current_week_monday(hours: int = 11):
    """
    Returns the current week's Monday date
    """

    current_date = getdate()
    # Get the current week's Monday
    monday = add_to_date(current_date, days=-current_date.weekday(), hours=hours)
    return monday


def get_priority_response_resolution_time(
    sla: str, priority: str, date=None, add_to_time: bool = True
):
    """
    Returns the expected response or resolution time for a given priority.
    """
    sla = frappe.get_doc("HD Service Level Agreement", sla)
    priorities = sla.get_priorities()
    high_priority = priorities[priority]
    first_response = high_priority.response_time
    resolution_time = high_priority.resolution_time
    if not add_to_time:
        return first_response, resolution_time

    date = date or get_current_week_monday()
    expected_response_by = add_to_date(date, seconds=first_response)

    expected_resolution_by = add_to_date(date, seconds=resolution_time)
    return expected_response_by, expected_resolution_by


def add_holiday(holiday_date, description="_Test Holiday"):
    """
    Adds a holiday to the system.
    """

    holiday_list_doc = frappe.get_doc("HD Service Holiday List", "Test Holiday List")
    holiday_list_doc.append(
        "holidays",
        {
            "holiday_date": holiday_date,
            "description": description,
        },
    )
    holiday_list_doc.save()


def remove_holidays():
    """
    Removes a holiday from the system.
    """
    holiday_list = frappe.get_doc("HD Service Holiday List", TEST_HOLIDAY_LIST_NAME)
    holiday_list.holidays = []
    holiday_list.save()


DEFAULT_FIELD_DEPENDENCY_MAPPING = '{"Unspecified":["Urgent","High"],"Question":["Medium","High"],"Bug":["Medium"],"Incident":["Urgent","High","Medium","Low"]}'
DEFAULT_FIELD_DEPENDENCY_CRITERIA = '{"display":{"enabled":true,"value":[{"label":"Any","value":"Any"}]},"mandatory":{"enabled":true,"value":[{"label":"Question","value":"Question"},{"label":"Bug","value":"Bug"}]}}'


def create_field_dependency(
    parent_field: str = "ticket_type",
    child_field: str = "priority",
    mapping: str = DEFAULT_FIELD_DEPENDENCY_MAPPING,
    fields_criteria: str = DEFAULT_FIELD_DEPENDENCY_CRITERIA,
    enabled: int = 1,
):
    """Save a field dependency the way the settings page does.

    `mapping` and `fields_criteria` are JSON strings, as the page sends them.
    The defaults make ticket type drive priority, with display and mandatory
    criteria set, so the field gets a form customization too.
    """
    create_update_field_dependency(
        parent_field, child_field, mapping, enabled, fields_criteria
    )


def make_status(name: str = "Test Status", category: str = "Open"):
    if frappe.db.exists("HD Ticket Status", name):
        return frappe.get_doc("HD Ticket Status", name)

    doc = frappe.get_doc(
        {
            "doctype": "HD Ticket Status",
            "label_agent": name,
            "category": category,
            "is_default": 0,
        }
    )
    return doc.insert(ignore_if_duplicate=True)


def make_agent_status(agent_status: str, category="Away", enable=1, status_order=None):
    return frappe.get_doc(
        {
            "doctype": "HD Agent Status",
            "agent_status": agent_status,
            "category": category,
            "enable": enable,
            "status_order": status_order,
        }
    ).insert()


def make_agent(email: str, first_name: str = "Test Agent"):
    """
    Creates a test user and HD Agent if they don't exist.
    Returns the user email.
    """
    if not frappe.db.exists("User", email):
        frappe.get_doc(
            {"doctype": "User", "first_name": first_name, "email": email}
        ).insert(ignore_permissions=True)

    if not frappe.db.exists("HD Agent", {"user": email}):
        frappe.get_doc(
            {"doctype": "HD Agent", "user": email, "agent_name": first_name}
        ).insert(ignore_permissions=True)

    return email


def set_agent_status_enabled(status: str, enable: bool | int):
    """Toggle an HD Agent Status, bypassing its own at-least-one-Active validation."""
    frappe.db.set_value("HD Agent Status", status, "enable", int(enable))


def set_agent_availability(user: str, availability: str | None):
    """Set an agent's availability through the document lifecycle."""
    agent = frappe.get_doc("HD Agent", {"user": user})
    agent.availability = availability
    agent.save(ignore_permissions=True)
    return agent


def get_latest_ticket_communication(ticket_name: str):
    """
    Returns the latest Communication doc linked to the given HD Ticket.
    """
    name = frappe.get_all(
        "Communication",
        filters={
            "reference_doctype": "HD Ticket",
            "reference_name": ticket_name,
        },
        pluck="name",
        limit=1,
    )
    if not name:
        return None
    return frappe.get_doc("Communication", name[0])


def add_message(
    ticket: str, direction: str, sender: str, subject: str = "Test message"
) -> None:
    """Insert a Communication on a ticket at the current (possibly frozen) time."""
    frappe.get_doc(
        {
            "doctype": "Communication",
            "communication_type": "Communication",
            "communication_medium": "Email",
            "sent_or_received": direction,
            "sender": sender,
            "subject": subject,
            "content": subject,
            "reference_doctype": "HD Ticket",
            "reference_name": ticket,
        }
    ).insert(ignore_permissions=True)


def timeline_node(result: dict, key: str) -> dict | None:
    """The milestone with the given key from a ticket analytics response."""
    return next((n for n in result["timeline"] if n["key"] == key), None)


def add_comment(
    ticket: str,
    content: str = "This is a test comment.",
    commented_by: str | None = None,
    save: bool = True,
):
    """
    Creates a test HD Ticket Comment for a given ticket. A saved comment's
    author is the session user, whatever `commented_by` says: only inserts
    that skip permissions keep it.
    """
    comment = frappe.get_doc(
        {
            "doctype": "HD Ticket Comment",
            "reference_ticket": ticket,
            "content": content,
            "commented_by": commented_by,
        }
    )
    if save:
        return comment.insert()
    return comment


def set_ticket_status_and_communication_date(ticket_name, status, communication_date):
    """Force a ticket's status and the date of all its communications directly in the
    database, bypassing controller side effects. Useful for testing scheduled jobs that
    key off communication_date (auto close, SLA escalation, reminders)."""
    frappe.db.set_value(
        "HD Ticket", ticket_name, "status", status, update_modified=False
    )
    for comm_name in frappe.get_all(
        "Communication",
        filters={"reference_doctype": "HD Ticket", "reference_name": ticket_name},
        pluck="name",
    ):
        frappe.db.set_value(
            "Communication",
            comm_name,
            "communication_date",
            communication_date,
            update_modified=False,
        )


def create_contact(name, email, user=True, role="HD Customer"):
    result = {}

    # Delete any existing contacts with this email so we always start clean
    existing = frappe.db.get_all("Contact", filters={"email_id": email}, pluck="name")
    for c in existing:
        frappe.delete_doc("Contact", c, force=True)

    contact = frappe.get_doc(
        {
            "doctype": "Contact",
            "first_name": name,
            # top-level email_id is what set_contact() queries via
            # frappe.db.get_value("Contact", {"email_id": email_id})
            "email_id": email,
        }
    )
    contact.append("email_ids", {"email_id": email, "is_primary": 1})
    contact.insert()

    result["contact"] = contact.name
    if not user:
        return result

    if frappe.db.exists("User", email):
        # User may have linked docs (tickets) — just strip roles and reuse
        _user = frappe.get_doc("User", email)
        _user.roles = []
        _user.save(ignore_permissions=True)
    else:
        _user = frappe.get_doc({"doctype": "User", "first_name": name, "email": email})
        _user.insert(ignore_permissions=True)

    _user.add_roles(role)

    # link the user to the contact so get_customers(user=email) resolves correctly
    frappe.db.set_value("Contact", contact.name, "user", _user.name)

    result["user"] = _user.name
    return result


def create_customer(name, contacts=[]):
    if frappe.db.exists("HD Customer", name):
        frappe.delete_doc("HD Customer", name, force=True)

    customer = frappe.get_doc({"doctype": "HD Customer", "customer_name": name})

    for c in contacts:
        customer.append("contacts", c)
    return customer.insert()


def create_user(email: str):
    """Create (or fetch) a plain User with no helpdesk roles."""
    if frappe.db.exists("User", email):
        return frappe.get_doc("User", email)
    return frappe.get_doc(
        doctype="User",
        email=email,
        first_name=email.split("@")[0],
        send_welcome_email=0,
    ).insert(ignore_permissions=True)


def delete_agent_user(email: str):
    """Delete a User and every HD Agent named after or linked to them."""
    agents = frappe.get_all(
        "HD Agent", or_filters={"name": email, "user": email}, pluck="name"
    )
    for agent in agents:
        frappe.delete_doc("HD Agent", agent, force=True, ignore_permissions=True)
    if frappe.db.exists("User", email):
        frappe.delete_doc("User", email, force=True, ignore_permissions=True)


def make_agent_manager(email: str, first_name: str = "Test Manager"):
    """Create (or fetch) an agent who also has the Agent Manager role."""
    make_agent(email, first_name=first_name)
    frappe.get_doc("User", email).add_roles("Agent Manager")
    return email


def save_hd_settings_as(user: str, **values):
    """
    Set `values` on HD Settings and save it as `user`, with in_test off so
    frappe.only_for checks run as they do outside tests. Restores Administrator.
    """
    frappe.set_user(user)
    frappe.flags.in_test = False
    try:
        settings = frappe.get_doc("HD Settings")
        settings.update(values)
        settings.save()
    finally:
        frappe.flags.in_test = True
        frappe.set_user("Administrator")


def get_guest_ticket_permissions():
    """Names of the Custom DocPerm rows that let Guests create HD Tickets."""
    return frappe.get_all(
        "Custom DocPerm",
        filters={"parent": "HD Ticket", "role": "Guest", "permlevel": 0},
        pluck="name",
    )


def user_roles(email: str) -> set[str]:
    """The user's roles as stored, bypassing the roles cache."""
    return set(
        frappe.get_all(
            "Has Role", filters={"parent": email, "parenttype": "User"}, pluck="role"
        )
    )


def get_invitation(email: str):
    """Return the helpdesk User Invitation raised for an email, if any."""
    return frappe.db.get_value(
        "User Invitation",
        {"email": email, "app_name": "helpdesk"},
        ["name", "customer", "contact"],
        as_dict=True,
    )


def update_role_in_customer(customer, contact, role="HD Customer", is_primary=False):
    frappe.set_user("Administrator")
    is_manager = True if role == "HD Customer Manager" else False

    for c in customer.get("contacts", []):
        if c.get("contact_name") != contact:
            continue
        c.is_manager = is_manager

    if is_primary:
        customer.primary_contact = contact

    customer.save()


def add_contact_in_customer(customer, contact, is_manager=False, is_primary=False):
    frappe.set_user("Administrator")
    customer.append(
        "contacts",
        {"contact_name": contact, "is_manager": is_manager},
    )
    if is_primary:
        customer.primary_contact = contact

    customer.save()


def cleanup_contact_users(contacts, customers=[]):
    frappe.set_user("Administrator")
    for contact in contacts:
        contact_name = contact.get("contact")
        user_email = contact.get("user")

        # remove from any customer
        linked_customers = get_customers(contact=contact_name)
        for customer in linked_customers:
            customer_doc = frappe.get_doc("HD Customer", customer)
            customer_doc.contacts = [
                c
                for c in customer_doc.contacts
                if c.get("contact_name") != contact_name
            ]
            customer_doc.save()

        if user_email and frappe.db.exists("User", user_email):
            frappe.delete_doc("User", user_email, force=True)

        existing = (
            frappe.db.get_all("Contact", filters={"email_id": user_email}, pluck="name")
            if user_email
            else []
        )
        for c in existing:
            frappe.delete_doc("Contact", c, force=True)

    for c in customers:
        if frappe.db.exists("HD Customer", c):
            frappe.delete_doc("HD Customer", c, force=True)
        if frappe.db.exists("HD Customer", c):
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)


def make_team(team_name, members=[], disabled=False):
    """Create an HD Team with optional members. A default agent is created if no members are provided."""
    if not members:
        members = [make_agent("default_team_agent@example.com")]

    if frappe.db.exists("HD Team", team_name):
        team = frappe.get_doc("HD Team", team_name)
        team.disabled = disabled
        team.users = []
        for member in members:
            team.append("users", {"user": member})
        team.save(ignore_permissions=True)
        return team

    # Create new team - this will trigger after_insert which creates assignment rule
    team = frappe.get_doc(
        {
            "doctype": "HD Team",
            "team_name": team_name,
        }
    )
    for member in members:
        team.append("users", {"user": member})
    team.disabled = disabled
    team.insert(ignore_permissions=True)
    return team


def complete_erpnext_setup():
    """
    Run the ERPNext setup wizard once, so fixtures like Warehouse Type
    exist before test records (e.g. Company) are created.
    """
    if "erpnext" not in frappe.get_installed_apps():
        return
    if frappe.get_all("Company", limit=1):
        return

    from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

    year = datetime.today().year
    setup_complete(
        {
            "currency": "INR",
            "full_name": "Test User",
            "company_name": "_Test Company",
            "timezone": "Asia/Kolkata",
            "company_abbr": "_TC",
            "industry": "Manufacturing",
            "country": "India",
            "fy_start_date": f"{year}-01-01",
            "fy_end_date": f"{year}-12-31",
            "language": "english",
            "company_tagline": "Testing",
            "email": "test@erpnext.com",
            "password": "test",
            "chart_of_accounts": "Standard",
        }
    )


def upload_test_file(file_name: str) -> str:
    """Upload an image from desk/src/assets/images/ as a standalone private File, returning its name."""
    file_path = frappe.get_app_path(
        "helpdesk", "..", "desk", "src", "assets", "images", file_name
    )
    with open(file_path, "rb") as f:
        content = f.read()
    file_doc = frappe.get_doc(
        {
            "doctype": "File",
            "file_name": file_name,
            "is_private": 1,
            "content": content,
        }
    ).insert(ignore_permissions=True)
    return file_doc.name


def make_private_file(
    owner: str, content: bytes | None = None, file_name: str = "note.txt", **fields
):
    """Insert a private File as `owner` and return it.

    The content is random unless given, so Frappe's content-hash dedupe doesn't
    point the new File at another test's file. Extra keyword arguments are set
    on the File (attached_to_doctype, attached_to_name, ...).
    """
    previous = frappe.session.user
    frappe.set_user(owner)
    try:
        return frappe.get_doc(
            {
                "doctype": "File",
                "file_name": file_name,
                "is_private": 1,
                "content": content or frappe.generate_hash().encode(),
                **fields,
            }
        ).insert(ignore_permissions=True)
    finally:
        frappe.set_user(previous)


def make_team_as(user: str, team_name: str, members=()):
    """Insert an HD Team as `user` through frappe.client.insert, which checks
    create permission. Returns the inserted team as a dict and restores the
    previous user."""
    from frappe.client import insert

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return insert(
            {
                "doctype": "HD Team",
                "team_name": team_name,
                "users": [{"user": member} for member in members],
            }
        )
    finally:
        frappe.set_user(previous)


def update_team_as(user: str, team_name: str, **values):
    """Set `values` on an HD Team and save it as `user`, which checks write
    permission. Restores the previous user."""
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        team = frappe.get_doc("HD Team", team_name)
        team.update(values)
        return team.save()
    finally:
        frappe.set_user(previous)


def rename_team_as(user: str, old_name: str, new_name: str):
    """Rename an HD Team as `user` through frappe.client.rename_doc, which
    validates the rename (write permission, allow_rename, name rules).
    Restores the previous user."""
    from frappe.client import rename_doc

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return rename_doc("HD Team", old_name, new_name)
    finally:
        frappe.set_user(previous)


def delete_team_as(user: str, team_name: str):
    """Delete an HD Team as `user` through frappe.client.delete, which checks
    delete permission. Restores the previous user."""
    from frappe.client import delete

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        delete("HD Team", team_name)
    finally:
        frappe.set_user(previous)


def share_team_as(user: str, team_name: str, with_user: str):
    """Share an HD Team with `with_user` (read and write) as `user` through
    frappe.share.add, which checks share permission. Restores the previous
    user."""
    from frappe.share import add

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return add("HD Team", team_name, user=with_user, read=1, write=1)
    finally:
        frappe.set_user(previous)


def get_team_rule_state(team_name: str) -> dict:
    """The routing state of a team's Assignment Rule, read from the database:
    its conditions, their JSON copies, whether it is disabled, its users and
    its priority. Empty when the team has no rule or the rule is missing."""
    rule_name = frappe.db.get_value("HD Team", team_name, "assignment_rule")
    if not rule_name or not frappe.db.exists("Assignment Rule", rule_name):
        return {}
    rule = frappe.get_doc("Assignment Rule", rule_name)
    return {
        "name": rule.name,
        "assign_condition": rule.assign_condition,
        "assign_condition_json": rule.assign_condition_json,
        "unassign_condition": rule.unassign_condition,
        "unassign_condition_json": rule.unassign_condition_json,
        "disabled": rule.disabled,
        "users": sorted(row.user for row in rule.users),
        "priority": rule.priority,
    }


def get_html_links(html: str) -> list[tuple[list[tuple[str, str | None]], str]]:
    """Every <a> element in `html`, as (its attributes, its text), parsed the
    way a browser would read them: attribute values and text are unescaped."""
    from html.parser import HTMLParser

    links = []

    class LinkParser(HTMLParser):
        depth = 0

        def handle_starttag(self, tag, attrs):
            if tag == "a":
                links.append((attrs, ""))
                self.depth += 1

        def handle_endtag(self, tag):
            if tag == "a" and self.depth:
                self.depth -= 1

        def handle_data(self, data):
            if self.depth:
                attrs, text = links[-1]
                links[-1] = (attrs, text + data)

    parser = LinkParser()
    parser.feed(html)
    parser.close()
    return links


def delete_doc_as(user: str, doctype: str, name: str):
    """Delete a document as `user` through frappe.client.delete, which checks
    delete permission. Restores the previous user."""
    from frappe.client import delete

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        delete(doctype, name)
    finally:
        frappe.set_user(previous)


def delete_items_as(user: str, doctype: str, names: list[str]) -> list[str]:
    """Delete documents as `user` through the list view's bulk delete
    (frappe.desk.reportview.delete_items). Returns the names it could not
    delete. delete_bulk commits after each delete and rolls back a failed one;
    both are patched out here so the test's transaction stays intact. Restores
    the previous user and form_dict."""
    import json
    from unittest.mock import patch

    from frappe.desk.reportview import delete_items

    previous_user = frappe.session.user
    previous_form = frappe.local.form_dict
    frappe.set_user(user)
    frappe.local.form_dict = frappe._dict(doctype=doctype, items=json.dumps(names))
    try:
        with patch.object(frappe.db, "commit"), patch.object(frappe.db, "rollback"):
            return delete_items()
    finally:
        frappe.local.form_dict = previous_form
        frappe.set_user(previous_user)


@contextmanager
def custom_docperm(doctype: str, role: str, **rights):
    """Within the block, `doctype` uses Custom DocPerms (copied from its
    DocPerms if it has none, as an HD Settings save or Role Permission Manager
    does) with `rights` set on `role`'s level-0 row. Restores the rows and
    clears the permission cache afterwards."""
    from frappe.permissions import setup_custom_perms

    created = setup_custom_perms(doctype)
    row = frappe.db.get_value(
        "Custom DocPerm",
        {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0},
        ["name", *rights],
        as_dict=True,
    )
    frappe.db.set_value("Custom DocPerm", row.name, dict(rights))
    frappe.clear_cache(doctype=doctype)
    try:
        yield
    finally:
        if created:
            frappe.db.delete("Custom DocPerm", {"parent": doctype})
        else:
            frappe.db.set_value(
                "Custom DocPerm", row.name, {right: row[right] for right in rights}
            )
        frappe.clear_cache(doctype=doctype)


def set_value_as(user: str, doctype: str, name: str, values: dict):
    """Set `values` on a document as `user` through frappe.client.set_value
    with a dict, which saves the document and checks write permission.
    Restores the previous user."""
    from frappe.client import set_value

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return set_value(doctype, name, values)
    finally:
        frappe.set_user(previous)


def insert_as(user: str, doc: dict):
    """Insert `doc` as `user` through frappe.client.insert, which checks create
    permission (or, for a child row, write on its parent). Returns the inserted
    document (the parent, for a child row) as a dict and restores the previous
    user."""
    from frappe.client import insert

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return insert(doc)
    finally:
        frappe.set_user(previous)


def share_doc_as(user: str, doctype: str, name: str, with_user: str, **rights):
    """Share a document with `with_user` (read, plus `rights`) as `user`
    through frappe.share.add, which checks share permission. Restores the
    previous user."""
    from frappe.share import add

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return add(doctype, name, user=with_user, read=1, **rights)
    finally:
        frappe.set_user(previous)


def insert_as_data_import(doc: dict):
    """Insert `doc` as the session user the way Data Import's insert mode
    does: a plain insert with frappe.flags.in_import set. Returns the inserted
    document."""
    frappe.flags.in_import = True
    try:
        new_doc = frappe.new_doc(doc["doctype"])
        new_doc.update(doc)
        return new_doc.insert()
    finally:
        frappe.flags.in_import = False


def make_mention_html(agent: str | None, label: str = "Agent") -> str:
    """A mention of `agent` as the agent UI's comment editor writes it: a span
    whose data-id is the HD Agent's name. With no agent, a span without
    data-id."""
    data_id = f' data-id="{agent}"' if agent else ""
    return (
        f'<span class="mention" data-type="mention"{data_id} '
        f'data-label="{label}">@{label}</span>'
    )


def make_data_uri_image_html(length: int) -> str:
    """HTML of exactly `length` characters holding one 1x1 PNG as a data-URI
    image, padded with text after it."""
    png = io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(png, format="PNG")
    uri = "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()
    head = f'<p><img src="{uri}"></p><p>'
    tail = "</p>"
    return head + "a" * (length - len(head) - len(tail)) + tail


def rename_doc_as(user: str, doctype: str, old_name: str, new_name: str):
    """Rename a document as `user` through frappe.client.rename_doc, which
    validates the rename (write permission, allow_rename, name rules).
    Restores the previous user."""
    from frappe.client import rename_doc

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return rename_doc(doctype, old_name, new_name)
    finally:
        frappe.set_user(previous)


@contextmanager
def web_form_published(name: str, published: bool | int):
    """Within the block, the Web Form `name` is published or not. Restores it
    afterwards."""
    previous = frappe.db.get_value("Web Form", name, "published")
    frappe.db.set_value("Web Form", name, "published", int(published))
    try:
        yield
    finally:
        frappe.db.set_value("Web Form", name, "published", previous)


@contextmanager
def role_checks_as(user: str):
    """Within the block, the session user is `user` and frappe.only_for checks
    run as they do outside tests. Restores the previous user and in_test."""
    previous_user, previous_in_test = frappe.session.user, frappe.flags.in_test
    frappe.set_user(user)
    frappe.flags.in_test = False
    try:
        yield
    finally:
        frappe.flags.in_test = previous_in_test
        frappe.set_user(previous_user)


@contextmanager
def ticket_reader_role(role: str, users=(), rights=("read",), listed: bool = True):
    """Within the block, `role` exists (with desk access), each of `users`
    holds it, its level-0 row on HD Ticket (a Custom DocPerm) has `rights`,
    and HD Settings lists it as a ticket reader role unless `listed` is off.
    Restores the DocPerms and the setting afterwards; the users keep it."""
    from frappe.permissions import setup_custom_perms

    if not frappe.db.exists("Role", role):
        frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
            ignore_permissions=True
        )
    for email in users:
        create_user(email).add_roles(role)
    created = setup_custom_perms("HD Ticket")
    row = frappe.get_doc(
        {
            "doctype": "Custom DocPerm",
            "parent": "HD Ticket",
            "parenttype": "DocType",
            "parentfield": "permissions",
            "role": role,
            "permlevel": 0,
            **{right: 1 for right in rights},
        }
    ).insert(ignore_permissions=True)
    previous = frappe.db.get_single_value("HD Settings", "ticket_reader_roles")
    frappe.db.set_single_value(
        "HD Settings", "ticket_reader_roles", role if listed else None
    )
    frappe.clear_cache(doctype="HD Ticket")
    try:
        yield role
    finally:
        frappe.db.set_single_value("HD Settings", "ticket_reader_roles", previous)
        if created:
            frappe.db.delete("Custom DocPerm", {"parent": "HD Ticket"})
        else:
            frappe.db.delete("Custom DocPerm", {"name": row.name})
        frappe.clear_cache(doctype="HD Ticket")


def add_received_message_as(user: str, ticket: str, content: str = "A reply"):
    """Insert a received Communication on `ticket` as `user`, the way a mail
    account or an integration adds a reply, skipping Communication's own
    permission check. Returns its name and restores the previous user."""
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return (
            frappe.get_doc(
                {
                    "doctype": "Communication",
                    "communication_type": "Communication",
                    "communication_medium": "Email",
                    "sent_or_received": "Received",
                    "sender": user,
                    "subject": "Re: reply",
                    "content": content,
                    "reference_doctype": "HD Ticket",
                    "reference_name": ticket,
                }
            )
            .insert(ignore_permissions=True)
            .name
        )
    finally:
        frappe.set_user(previous)


def get_list_as(user: str, doctype: str, **kwargs) -> list:
    """frappe.get_list as `user`, which applies role permissions and the
    doctype's permission query. Restores the previous user."""
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return frappe.get_list(doctype, **kwargs)
    finally:
        frappe.set_user(previous)


def assign_as(user: str, doctype: str, name: str, assignees: list[str]):
    """Assign a document to `assignees` as `user` through
    frappe.desk.form.assign_to.add, as the desk's assign dialog does. Restores
    the previous user."""
    from frappe.desk.form.assign_to import add

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return add({"doctype": doctype, "name": name, "assign_to": assignees})
    finally:
        frappe.set_user(previous)


def unassign_as(user: str, doctype: str, name: str, assignee: str):
    """Remove `assignee`'s assignment of a document as `user` through
    frappe.desk.form.assign_to.remove. Restores the previous user."""
    from frappe.desk.form.assign_to import remove

    previous = frappe.session.user
    frappe.set_user(user)
    try:
        return remove(doctype, name, assignee)
    finally:
        frappe.set_user(previous)


@contextmanager
def deactivated_agent(agent: str):
    """Within the block, `agent`'s HD Agent record is inactive."""
    frappe.db.set_value("HD Agent", agent, "is_active", 0)
    try:
        yield agent
    finally:
        frappe.db.set_value("HD Agent", agent, "is_active", 1)


def get_ticket_series_current() -> int:
    """The last number the HD Ticket series handed out."""
    from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import get_ticket_series_prefix

    result = frappe.db.sql(
        "SELECT `current` FROM `tabSeries` WHERE `name` = %s",
        (get_ticket_series_prefix(),),
    )
    return result[0][0] if result else 0


def set_ticket_series_current(current: int):
    """Set the last number the HD Ticket series handed out."""
    from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import get_ticket_series_prefix

    frappe.db.sql(
        "UPDATE `tabSeries` SET `current` = %s WHERE `name` = %s",
        (current, get_ticket_series_prefix()),
    )


def add_ticket_todo_and_comment(ticket: str) -> tuple[str, str]:
    """Store a ToDo and a Comment that name `ticket` (which need not exist),
    without their hooks, and return their names."""
    todo = frappe.get_doc(
        {
            "doctype": "ToDo",
            "description": "Ticket reference test",
            "reference_type": "HD Ticket",
            "reference_name": ticket,
        }
    )
    todo.db_insert()
    comment = frappe.get_doc(
        {
            "doctype": "Comment",
            "comment_type": "Comment",
            "reference_doctype": "HD Ticket",
            "reference_name": ticket,
            "content": "Ticket reference test",
        }
    )
    comment.db_insert()
    return todo.name, comment.name


def get_local_rule_map() -> dict:
    """This request's copy of the shared Assignment Rule map, by field."""
    from frappe.cache_manager import get_doctype_map_key

    key = frappe.cache.make_key(get_doctype_map_key("Assignment Rule"))
    return frappe.local.cache.get(key, {})


def set_shared_rule_map(field: str, rule_names: list[str], drop_local: bool = True):
    """Store a rule list for `field` straight into the shared Assignment Rule map
    in Redis, as a concurrent request would. With `drop_local`, this request
    forgets its own copy, so its next read comes from Redis."""
    import pickle

    import redis
    from frappe.cache_manager import get_doctype_map_key

    key = frappe.cache.make_key(get_doctype_map_key("Assignment Rule"))
    rows = [frappe._dict(name=name) for name in rule_names]
    redis.Redis.hset(frappe.cache, key, field, pickle.dumps(rows))
    if drop_local:
        get_local_rule_map().pop(field, None)


def clear_ticket_rule_maps():
    """Clear the HD Ticket rule lists from the shared map and this request."""
    from frappe.cache_manager import clear_doctype_map

    clear_doctype_map("Assignment Rule", "HD Ticket")
    clear_doctype_map("Assignment Rule", "due_date_rules_for_HD Ticket")


@contextmanager
def frappe_flag(name: str):
    """Set frappe.flags.<name> (in_migrate, in_import, ...) for the block, and
    restore its previous value after it."""
    previous = frappe.flags.get(name)
    frappe.flags[name] = True
    try:
        yield
    finally:
        frappe.flags[name] = previous
