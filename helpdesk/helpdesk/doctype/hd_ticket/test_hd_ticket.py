# Copyright (c) 2023, Frappe Technologies and Contributors
# See license.txt

import hashlib
from contextlib import contextmanager
from datetime import timedelta
from email import message_from_string
from html import escape, unescape
from unittest.mock import patch

import frappe
from frappe.cache_manager import clear_doctype_map
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.email.email_body import EMBED_PATTERN
from frappe.model.delete_doc import delete_dynamic_links
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, get_datetime, getdate, now_datetime

from helpdesk.api.ticket import bulk_reply
from helpdesk.consts import DEFAULT_SLA
from helpdesk.helpdesk.doctype.hd_settings.helpers import (
    default_banner_msg,
    get_rendered_banner_msg,
)
from helpdesk.helpdesk.doctype.hd_ticket.api import (
    get_ticket_activities,
    merge_ticket,
    new,
    show_outside_hours_banner,
    split_ticket,
)
from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import (
    FEEDBACK_WEB_FORM,
    HDTicket,
    close_tickets_after_n_days,
    has_permission,
    permission_query,
)
from helpdesk.test_utils import (
    SLA_PRIORITY_NAME,
    add_comment,
    add_contact_in_customer,
    add_holiday,
    add_message,
    add_received_message_as,
    add_ticket_todo_and_comment,
    create_contact,
    create_customer,
    create_user,
    custom_docperm,
    delete_doc_as,
    delete_items_as,
    get_current_week_monday,
    get_latest_ticket_communication,
    get_priority_response_resolution_time,
    get_ticket_series_current,
    insert_as,
    make_agent,
    make_agent_manager,
    make_priority,
    make_private_file,
    make_sla,
    make_status,
    make_team,
    make_ticket,
    remove_holidays,
    set_ticket_series_current,
    set_ticket_status_and_communication_date,
    set_value_as,
    ticket_reader_role,
    update_role_in_customer,
    upload_test_file,
    web_form_published,
)
from helpdesk.ticket_reader import is_ticket_reader, ticket_reader_file_permission
from helpdesk.utils import is_agent

ERROR_MSG_RESPONSE = "Response time differs by more than 1 second"
ERROR_MSG_RESOLUTION = "Resolution time differs by more than 1 second"

SLA_DOCTYPE = "HD Service Level Agreement"
UNINCLUDED_PRIORITY = "Critical"  # deliberately absent from every SLA's priorities


def set_default_sla(name: str, value: int):
    """Tick or untick a policy as the Default SLA, through the controller."""
    sla = frappe.get_doc(SLA_DOCTYPE, name)
    sla.default_sla = value
    sla.save()


def get_ticket_obj():
    return {
        "doctype": "HD Ticket",
        "subject": "Test Ticket",
        "description": "Test Ticket Description",
    }


def sent_replies(ticket_name: str):
    """Agent replies saved on a ticket, oldest first."""
    return frappe.get_all(
        "Communication",
        filters={
            "reference_doctype": "HD Ticket",
            "reference_name": ticket_name,
            "sent_or_received": "Sent",
        },
        fields=["name", "message_id", "in_reply_to"],
        order_by="creation asc",
    )


REPLY_ACCOUNT_EMAIL = "reply-to-test@example.com"


def send_reply_with_template(ticket, template: str | None, message: str = "Reply"):
    """Email an agent reply `message` on `ticket` with `template` as HD
    Settings' reply_to_template, and return the kwargs frappe.sendmail was
    called with."""
    email_account = frappe.get_doc(
        {
            "doctype": "Email Account",
            "email_account_name": "Reply-To Test",
            "email_id": REPLY_ACCOUNT_EMAIL,
            "enable_outgoing": 1,
            "smtp_server": "smtp.example.com",
        }
    ).insert(ignore_if_duplicate=True)

    previous = frappe.db.get_value(
        "HD Settings",
        "HD Settings",
        ["enable_reply_email_via_agent", "reply_to_template"],
        as_dict=True,
    )
    frappe.db.set_single_value("HD Settings", "enable_reply_email_via_agent", 1)
    frappe.db.set_single_value("HD Settings", "reply_to_template", template)
    try:
        with patch("frappe.sendmail") as sendmail:
            ticket.reply_via_agent(
                message=message,
                to="customer@test.com",
                from_email={
                    "email_account": email_account.name,
                    "email_id": REPLY_ACCOUNT_EMAIL,
                },
            )
    finally:
        # rollback is per test class, so restore or later tests inherit this
        frappe.db.set_single_value("HD Settings", previous)

    assert sendmail.called, "reply should have been emailed"
    return sendmail.call_args.kwargs


ACK_HEADER = "hd-acknowledgement"
ACK_FAILED = "Acknowledgement email could not be queued"


def is_acknowledgement(kwargs: dict) -> bool:
    return (kwargs.get("email_headers") or {}).get("X-Auto-Generated") == ACK_HEADER


def acknowledgements(sendmail) -> list[dict]:
    """The kwargs of each acknowledgement a patched frappe.sendmail was called with."""
    return [c.kwargs for c in sendmail.call_args_list if is_acknowledgement(c.kwargs)]


def new_error_logs(before: set[str]) -> list[dict]:
    """Error Logs added since `before`, a set of Error Log names. Error Log is a
    MyISAM table, so its rows outlive the test's rollback while ticket names are
    rolled back and reused: a count of logs against a ticket name can include
    logs from earlier runs."""
    return [
        log
        for log in frappe.get_all(
            "Error Log",
            fields=["name", "method", "reference_doctype", "reference_name"],
        )
        if log.name not in before
    ]


def delete_files_added_since(before: set[str]) -> None:
    """Delete the Files added since `before`, a set of File names, by name: on a
    reused site earlier runs' Files stay, and ticket names are reused."""
    for name in frappe.get_all("File", pluck="name"):
        if name not in before:
            frappe.delete_doc("File", name, ignore_permissions=True)


@contextmanager
def acknowledgement_on(template: str | None = None):
    """Turn on HD Settings' acknowledgement email with `template` as its
    reply_to_template, and restore the settings after."""
    previous = frappe.db.get_value(
        "HD Settings",
        "HD Settings",
        ["send_acknowledgement_email", "reply_to_template"],
        as_dict=True,
    )
    frappe.db.set_single_value("HD Settings", "send_acknowledgement_email", 1)
    frappe.db.set_single_value("HD Settings", "reply_to_template", template)
    try:
        yield
    finally:
        # rollback is per test class, so restore or later tests inherit this
        frappe.db.set_single_value("HD Settings", previous)


@contextmanager
def hd_settings(**values):
    """Set HD Settings `values`, and restore them after."""
    previous = frappe.db.get_value(
        "HD Settings", "HD Settings", list(values), as_dict=True
    )
    frappe.db.set_single_value("HD Settings", values)
    try:
        yield
    finally:
        # rollback is per test class, so restore or later tests inherit this
        frappe.db.set_single_value("HD Settings", previous)


FEEDBACK_HEADER = "hd-email-feedback"
FEEDBACK_FAILED = "Feedback email could not be queued"


def feedback_mails(sendmail) -> list[dict]:
    """The kwargs of each feedback email a patched frappe.sendmail was called with."""
    return [
        c.kwargs
        for c in sendmail.call_args_list
        if (c.kwargs.get("email_headers") or {}).get("X-Auto-Generated")
        == FEEDBACK_HEADER
    ]


@contextmanager
def feedback_on(published: bool = True, **values):
    """Send the feedback email when a ticket is closed, with HD Settings
    `values` and the feedback web form `published` or not; restore both after."""
    with (
        hd_settings(
            enable_email_ticket_feedback=1, send_email_feedback_on_status="", **values
        ),
        web_form_published(FEEDBACK_WEB_FORM, published),
    ):
        yield


def close_ticket(ticket) -> None:
    ticket.reload()
    ticket.status = "Closed"
    ticket.save()


TEMPLATE_FAILED = "Email template could not be rendered"
HOSTILE_CONTENT = (
    '{{ frappe.get_doc({"doctype": "ToDo", "description": "x"}).insert() }}'
    '{{ frappe.db.get_value("User", "Administrator", "email") }}'
)


def acknowledge_new_ticket(template: str | None):
    """Create a ticket with the acknowledgement on and `template` as
    reply_to_template; return it and the kwargs its acknowledgement was sent with."""
    with acknowledgement_on(template), patch("frappe.sendmail") as sendmail:
        ticket = make_ticket()
    sent = acknowledgements(sendmail)
    assert len(sent) == 1, f"expected one acknowledgement, got {len(sent)}"
    return ticket, sent[0]


non_agent = "non_agent@test.com"
agent = "agent@test.com"
agent2 = "agent2@test.com"


CONTACTS = [
    "testc1@example.com",
    "testc2@example.com",
    "testc3@example.com",
    "testc4@example.com",
]
CUSTOMERS = ["Test Org 1", "Test Org 2"]


class TestHDTicket(FrappeTestCase):
    def setUp(self):
        frappe.db.delete("HD Ticket")
        frappe.get_doc(
            {"doctype": "User", "first_name": "Non Agent", "email": non_agent}
        ).insert(ignore_if_duplicate=True)

        frappe.get_doc(
            {"doctype": "User", "first_name": "Agent", "email": agent}
        ).insert(ignore_if_duplicate=True)

        frappe.get_doc(
            {"doctype": "HD Agent", "user": agent, "agent_name": "agent"}
        ).insert(ignore_if_duplicate=True)

        frappe.get_doc(
            {"doctype": "User", "first_name": "Agent2", "email": agent2}
        ).insert(ignore_if_duplicate=True)
        frappe.get_doc(
            {"doctype": "HD Agent", "user": agent2, "agent_name": "agent2"}
        ).insert(ignore_if_duplicate=True)
        frappe.set_value("HD Settings", "HD Settings", "enable_outside_hours_banner", 1)

    def test_ticket_creation(self):
        ticket = frappe.get_doc(get_ticket_obj())
        ticket.insert()
        self.assertTrue(ticket.name)

    def test_update_perms_skipped_without_a_previous_version(self):
        # a before_insert hook that persists the ticket clears __islocal, so is_new()
        # can be False on create while there is still no previous version to check
        frappe.set_user(non_agent)
        ticket = frappe.get_doc({**get_ticket_obj(), "via_customer_portal": 1})
        ticket.set("__islocal", False)
        ticket.check_update_perms()
        frappe.set_user("Administrator")

    def test_parse_content_strips_html_comments(self):
        ticket = frappe.get_doc(get_ticket_obj())
        ticket.insert()
        content = (
            "<blockquote><!--[if !mso]><!--><!--<![endif]-->"
            "<!--[if gte mso 9]><xml><o:shapedefaults/></xml><![endif]-->"
            "<p>Dear Admin,</p></blockquote>"
        )
        parsed = ticket.parse_content(content)
        self.assertNotIn("<!--", parsed)
        self.assertIn("<p>Dear Admin,</p>", parsed)

    def test_agent_flow(self):
        ticket = frappe.get_doc(get_ticket_obj())
        ticket.insert()

        ticket.assign_agent(agent)
        ticket.assign_agent(agent2)
        notification = frappe.get_all(
            "HD Notification",
            filters={
                "reference_ticket": ticket.name,
                "notification_type": "Assignment",
                "user_to": ["in", [agent, agent2]],
                "user_from": "Administrator",
            },
        )
        self.assertEqual(len(notification), 2)
        ticket = frappe.get_doc("HD Ticket", ticket.name)
        ticket.status = "Replied"
        ticket.save()

        ticket.status = "Open"
        ticket.save()
        self.assertTrue(ticket)

        notification = frappe.get_all(
            "HD Notification",
            filters={
                "reference_ticket": ticket.name,
                "notification_type": "Reaction",
                "user_to": ["in", [agent, agent2]],
                "user_from": "Administrator",
            },
        )
        self.assertEqual(len(notification), 2)

        ticket.status = "Resolved"
        ticket.save()
        self.assertTrue(ticket)

        ticket.status = "Closed"
        ticket.save()
        self.assertTrue(ticket)

    def test_non_agent_flow(self):
        ticket = frappe.get_doc(get_ticket_obj())
        ticket.insert()

        # Tickets are assigned to agents only.
        self.assertRaises(frappe.ValidationError, ticket.assign_agent, non_agent)
        notification = frappe.get_all(
            "HD Notification",
            filters={
                "reference_ticket": ticket.name,
                "notification_type": "Assignment",
                "user_to": non_agent,
                "user_from": "Administrator",
            },
        )
        self.assertEqual(len(notification), 0)

        ticket = frappe.get_doc("HD Ticket", ticket.name)
        ticket.status = "Replied"
        ticket.save()
        self.assertTrue(ticket)

        ticket.status = "Open"
        ticket.save()
        self.assertTrue(ticket)

        ticket.status = "Resolved"
        ticket.save()
        self.assertTrue(ticket)

        ticket.status = "Closed"
        ticket.save()
        self.assertTrue(ticket)

    # Working hours default to 10:00 to 18:00 from Monday to Friday
    # And priorities default to
    # Low: 24 hour response, 72 hours resolution
    # Medium: 8 hour response, 24 hours resolution
    # High: 1 hour response, 4 hours resolution
    # Urgent: 30 minutes response, 2 hours resolution

    def test_response_resolution_working_day(self):
        ticket_creation = get_current_week_monday()
        ticket = make_ticket(
            priority="High", service_level_agreement_creation=ticket_creation
        )

        expected_response_by = add_to_date(ticket_creation, hours=1)  # 1 hour later
        expected_resolution_by = add_to_date(ticket_creation, hours=4)  # 4 hours later

        self.assertAlmostEqual(
            expected_response_by.timestamp(),
            ticket.response_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESPONSE,
        )
        self.assertAlmostEqual(
            expected_resolution_by.timestamp(),
            ticket.resolution_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESOLUTION,
        )

    def test_response_resolution_before_working_hours(self):
        day_start_time_hours = 10
        hours_before_working = 2
        ticket_creation = getdate(get_current_week_monday())
        ticket_creation = add_to_date(
            ticket_creation, hours=day_start_time_hours - hours_before_working
        )  # Monday 8:00 AM

        ticket = make_ticket(
            priority="High", service_level_agreement_creation=ticket_creation
        )

        # high priority has 1 hour response time and 4 hours resolution time
        first_response, resolution = get_priority_response_resolution_time(
            DEFAULT_SLA, "High", ticket_creation, add_to_time=False
        )
        # start time = 10:00 AM
        # response time = 11:00 AM
        # resolution time = 14:00 PM
        first_response_hours = day_start_time_hours + (
            first_response / 3600
        )  # 1 hour later
        resolution_hours = day_start_time_hours + (resolution / 3600)  # 4 hours later
        expected_first_response = add_to_date(
            getdate(ticket_creation), hours=first_response_hours
        )  # 11:00 AM
        expected_resolution = add_to_date(
            getdate(ticket_creation), hours=resolution_hours
        )  # 4 hours from 10:00 AM

        self.assertAlmostEqual(
            expected_first_response.timestamp(),
            ticket.response_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESPONSE,
        )
        self.assertAlmostEqual(
            expected_resolution.timestamp(),
            ticket.resolution_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESOLUTION,
        )

    def test_response_resolution_after_working_hours(self):
        ticket_creation = get_current_week_monday(hours=20)  # Monday 8:00 PM
        ticket = make_ticket(
            priority="Urgent", service_level_agreement_creation=ticket_creation
        )  # 30 minutes response time, 2 hours resolution time
        expected_response_by = add_to_date(
            getdate(ticket_creation), days=1, hours=10, minutes=30
        )  # Tuesday 10:30 AM
        expected_resolution_by = add_to_date(
            getdate(ticket_creation), days=1, hours=12
        )  # Tuesday 12:00 PM

        self.assertAlmostEqual(
            expected_response_by.timestamp(),
            ticket.response_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESPONSE,
        )
        self.assertAlmostEqual(
            expected_resolution_by.timestamp(),
            ticket.resolution_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESOLUTION,
        )

    def test_response_resolution_non_working_day(self):
        ticket_creation = add_to_date(
            get_current_week_monday(hours=0), days=5, hours=15
        )  # Saturday 3:00 PM
        ticket = make_ticket(
            priority="Low", service_level_agreement_creation=ticket_creation
        )
        response_time, resolution_time = get_priority_response_resolution_time(
            ticket.sla, ticket.priority, add_to_time=False
        )

        expected_response_by = add_to_date(
            getdate(ticket_creation), days=4, hours=18
        )  # Next week wednesday at 6:00 PM
        expected_resolution_by = add_to_date(
            getdate(ticket_creation), days=12, hours=18
        )  # 12 Days after ticket creation at 6:00 PM

        self.assertAlmostEqual(
            expected_response_by.timestamp(),
            ticket.response_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESPONSE,
        )
        self.assertAlmostEqual(
            expected_resolution_by.timestamp(),
            ticket.resolution_by.timestamp(),
            delta=1,
            msg=ERROR_MSG_RESOLUTION,
        )

    def test_response_resolution_friday_in_working_hours(self):
        mock_date = add_to_date(
            get_current_week_monday(hours=0), days=4, hours=17
        )  # Friday 5:00 PM
        ticket = make_ticket(
            priority="Urgent", service_level_agreement_creation=mock_date
        )
        expected_response_by = add_to_date(mock_date, minutes=30)  # 30 minutes later
        expected_resolution_by = add_to_date(
            getdate(mock_date), days=3, hours=11
        )  # Monday 11:00 AM, 1 hour from friday and 1 hour from monday

        self.assertEqual(expected_response_by, ticket.response_by)
        self.assertEqual(expected_resolution_by, ticket.resolution_by)

    def test_response_resolution_friday_after_working_hours(self):
        mock_date = add_to_date(
            get_current_week_monday(hours=0), days=4, hours=19
        )  # Friday 7:00 PM

        ticket = make_ticket(
            priority="High", service_level_agreement_creation=mock_date
        )

        expected_response_by = add_to_date(
            getdate(mock_date), days=3, hours=11
        )  # Monday 11:00 AM
        expected_resolution_by = add_to_date(
            getdate(mock_date), days=3, hours=14
        )  # Monday 2:00 PM

        self.assertEqual(expected_response_by, ticket.response_by)
        self.assertEqual(expected_resolution_by, ticket.resolution_by)

    def test_response_resolution_holiday(self):
        self._check_thursday_friday_holidays()

    def test_response_resolution_holiday_new_year_week(self):
        # Weeks that span New Year, years from today, so a holiday list range
        # built around today's date fails this test.
        for now in ("2020-12-31 12:00", "2030-01-01 12:00"):
            with self.subTest(now=now), self.freeze_time(now):
                self._check_thursday_friday_holidays()
            # tearDown runs once per test, not per case: clear each case's holidays.
            remove_holidays()

    def _check_thursday_friday_holidays(self):
        mock_date = add_to_date(
            get_current_week_monday(hours=0), days=3, hours=15
        )  # Thursday 3:00 PM
        holiday_date = getdate(mock_date)

        add_holiday(holiday_date, "Test Holiday")  # Thursday is set as a holiday
        add_holiday(
            add_to_date(holiday_date, days=1), "Test Holiday"
        )  # Friday is set as a holiday
        # Saturday and Sunday are already non-working days

        ticket = make_ticket(
            priority="Urgent", service_level_agreement_creation=mock_date
        )

        expected_response_by = add_to_date(
            getdate(mock_date), days=4, hours=10, minutes=30
        )  # Next week Monday at 10:30 AM
        expected_resolution_by = add_to_date(getdate(mock_date), days=4, hours=12)

        self.assertEqual(expected_response_by, ticket.response_by)
        self.assertEqual(expected_resolution_by, ticket.resolution_by)

    def test_response_resolution_with_holdtime(self):
        mock_date = add_to_date(get_current_week_monday(hours=0), days=3, hours=15)

        ticket = make_ticket(
            priority="Urgent", service_level_agreement_creation=mock_date
        )

        expected_response_by = add_to_date(mock_date, minutes=30)  # 30 minutes later
        expected_resolution_by = add_to_date(mock_date, hours=2)  # 2 hours later

        self.assertEqual(expected_response_by, ticket.response_by)
        self.assertEqual(expected_resolution_by, ticket.resolution_by)

        ticket.reload()
        ticket.status = "Replied"
        ticket.save()

        ticket.reload()
        ticket.total_hold_time = 3600  # 1 hour hold time
        ticket.save()

        ticket = ticket.reload()
        new_expected_resolution_by = add_to_date(expected_resolution_by, hours=1)

        self.assertEqual(new_expected_resolution_by, ticket.resolution_by)

        ticket.total_hold_time = 3601  # 1 hour + 1 second, hold time
        ticket.save()
        ticket = ticket.reload()

        new_expected_resolution_by = add_to_date(
            getdate(expected_resolution_by), days=1, hours=10, seconds=1
        )
        self.assertEqual(new_expected_resolution_by, ticket.resolution_by)

    def test_sla_status(self):
        ticket = make_ticket(
            priority="Urgent",
        )
        self.assertEqual(ticket.agreement_status, "First Response Due")

        ticket.reload()
        ticket.status = "Replied"
        ticket.save()
        self.assertEqual(ticket.agreement_status, "Paused")
        # First response fulfilled
        self.assertTrue(ticket.first_responded_on < ticket.response_by)

        ticket.reload()
        ticket.status = "Open"
        ticket.save()
        self.assertEqual(ticket.agreement_status, "Resolution Due")

        ticket.reload()
        ticket.status = "Resolved"
        ticket.save()
        self.assertEqual(ticket.agreement_status, "Fulfilled")

    def test_hold_time_resolution_time(self):
        # Keep the ticket in paused state for 30 minutes to test hold time, resolution_by should increase by 30 minutes
        ticket = None
        date = get_current_week_monday(hours=12)
        with self.freeze_time(date):
            ticket = make_ticket(priority="High")
            self.assertEqual(ticket.agreement_status, "First Response Due")
            self.assertEqual(ticket.response_by, add_to_date(date, hours=1))
            self.assertEqual(ticket.resolution_by, add_to_date(date, hours=4))

        ticket.reload()
        with self.freeze_time(add_to_date(date, minutes=30)):
            ticket.status = "Replied"
            ticket.save()
            self.assertEqual(ticket.first_responded_on, get_datetime())
            self.assertEqual(ticket.agreement_status, "Paused")

        ticket.reload()
        with self.freeze_time(add_to_date(date, hours=1)):
            ticket.status = "Open"
            ticket.save()
            ticket.reload()

            self.assertEqual(ticket.agreement_status, "Resolution Due")
            self.assertEqual(
                ticket.resolution_by, add_to_date(date, hours=4, minutes=30)
            )

        ticket.reload()
        with self.freeze_time(add_to_date(date, hours=1, minutes=30)):
            ticket.status = "Resolved"
            ticket.save()
            ticket = ticket.reload()

            self.assertEqual(ticket.agreement_status, "Fulfilled")
            # Resolution time should be 1 hour more than the original resolution time
            self.assertEqual(ticket.resolution_time, 60 * 60)

    def test_hold_time_resolution_time_with_holiday(self):
        # create friday as holiday
        # create ticket on thursday 5:30 PM with high priority
        # change status to replied on 5:50 PM
        # change status to open on 12:30 PM on Monday
        # total_hold_time should be 1 hour 40 minutes
        # change status to resolved on 13:00 PM on Monday
        # resolution time should be 3 hours 30 minutes
        monday = get_current_week_monday(hours=0)
        add_holiday(getdate(add_to_date(monday, days=4)), "Test Holiday")
        ticket = None
        date = add_to_date(monday, days=3, hours=17, minutes=30)
        with self.freeze_time(date):
            ticket = make_ticket(priority="High")
            ticket.reload()

        with self.freeze_time(add_to_date(date, minutes=20)):
            ticket.status = "Replied"
            ticket.save()
            self.assertEqual(ticket.first_responded_on, get_datetime())
            self.assertEqual(ticket.agreement_status, "Paused")

        ticket.reload()
        next_monday_date = add_to_date(monday, days=7, hours=12, minutes=30)
        with self.freeze_time(next_monday_date):
            ticket.status = "Open"
            ticket.save()
            ticket = ticket.reload()

            self.assertEqual(ticket.agreement_status, "Resolution Due")
            # total hold time should be 10 minutes from 5:50 PM to 6:00 PM on Thursday
            #  + 10 to 12:30 pm on monday
            expected_hold_time = 10 * 60 + 150 * 60
            self.assertEqual(ticket.total_hold_time, expected_hold_time)

        ticket.reload()
        with self.freeze_time(add_to_date(next_monday_date, minutes=30)):
            ticket.status = "Resolved"
            ticket.save()
            ticket = ticket.reload()

            self.assertEqual(ticket.agreement_status, "Fulfilled")
            # Resolution time should be 1 hour more than the original resolution time
            expected_total_time_to_resolve = (60 * 60 * 3) + 30 * 60
            expected_resolution_time = (
                expected_total_time_to_resolve - ticket.total_hold_time
            )
            self.assertEqual(
                ticket.resolution_time, expected_resolution_time
            )  # 3 hours 30 minutes

    def test_default_status(self):
        # create a new status
        # go to hd settings and set it as default
        # create a new ticket, it should have the new status as default
        ticket = make_ticket()
        self.assertNotEqual(ticket.status, "New")

        status = make_status(name="New")
        frappe.db.set_single_value("HD Settings", "default_ticket_status", status.name)
        ticket2 = make_ticket()
        self.assertEqual(ticket2.status, status.name)

        ticket2.reload()
        ticket2.status = "Replied"
        ticket2.save()
        self.assertEqual(ticket2.status, "Replied")

        ticket2.reload()

        ticket2.create_communication_via_contact("Testing reply")
        ticket2.reload()
        # reopen the ticket

        # status remains default one unless agent replies
        self.assertEqual(ticket2.status, "New")

    def test_hold_time_resolution_time_with_holiday_with_custom_status(self):
        """
        same test case as test_hold_time_resolution_time_with_holiday
        but with custom statuses

        """
        monday = get_current_week_monday(hours=0)
        add_holiday(getdate(add_to_date(monday, days=4)), "Test Holiday")
        paused_status = make_status(name="On Hold", category="Paused")
        resolved_status = make_status(name="Completed", category="Resolved")
        ticket = None
        date = add_to_date(monday, days=3, hours=17, minutes=30)
        with self.freeze_time(date):
            ticket = make_ticket(priority="High")
            ticket.reload()

        with self.freeze_time(add_to_date(date, minutes=20)):
            ticket.status = paused_status.name
            ticket.save()
            self.assertEqual(ticket.first_responded_on, get_datetime())
            self.assertEqual(ticket.agreement_status, "Paused")

        ticket.reload()

        next_monday_date = add_to_date(monday, days=7, hours=12, minutes=30)
        with self.freeze_time(next_monday_date):
            ticket.status = "Open"
            ticket.save()
            ticket = ticket.reload()

            self.assertEqual(ticket.agreement_status, "Resolution Due")
            # total hold time should be 10 minutes from 5:50 PM to 6:00 PM on Thursday
            #  + 10 to 12:30 pm on monday
            expected_hold_time = 10 * 60 + 150 * 60
            self.assertEqual(ticket.total_hold_time, expected_hold_time)

        ticket.reload()

        with self.freeze_time(add_to_date(next_monday_date, minutes=30)):
            ticket.status = resolved_status.name
            ticket.save()
            ticket = ticket.reload()

            self.assertEqual(ticket.agreement_status, "Fulfilled")
            # Resolution time should be 1 hour more than the original resolution time
            expected_total_time_to_resolve = (60 * 60 * 3) + 30 * 60
            expected_resolution_time = (
                expected_total_time_to_resolve - ticket.total_hold_time
            )
            self.assertEqual(ticket.resolution_time, expected_resolution_time)

    def test_resolve_closed_resolution_time(self):
        """
        Ticket resolution time should not change if ticket goes from resolved to closed
        """
        date = get_current_week_monday(hours=12)
        with self.freeze_time(date):
            ticket = make_ticket(priority="High")

        ticket.reload()
        with self.freeze_time(add_to_date(date, minutes=30)):
            ticket.status = "Resolved"
            ticket.save()
            self.assertEqual(ticket.resolution_time, 30 * 60)

        ticket.reload()
        with self.freeze_time(add_to_date(date, days=1)):
            ticket.status = "Closed"
            ticket.save()
            self.assertEqual(ticket.resolution_time, 30 * 60)

    def test_ticket_merge(self):
        ticket1 = make_ticket(description="Test Desc 1")
        add_comment(ticket1.name, "First comment on ticket 1")

        ticket2 = make_ticket(description="Test Desc 2")
        add_comment(ticket2.name, "First comment on ticket 2")

        merge_ticket(source=ticket1.name, target=ticket2.name)
        ticket1.reload()
        self.assertEqual(ticket1.status, "Closed")
        self.assertTrue(ticket1.is_merged)
        self.assertEqual(ticket1.merged_with, ticket2.name)
        # The merge notice has no recipient: it is stored, never queued as mail
        # (frappe.sendmail refuses a Communication without one).
        notices = frappe.get_all(
            "Communication",
            filters={"reference_doctype": "HD Ticket", "reference_name": ticket1.name},
            pluck="name",
        )
        self.assertTrue(notices)
        self.assertFalse(
            frappe.get_all("Email Queue", filters={"communication": ["in", notices]})
        )

        ticket2.reload()
        comments = frappe.get_all(
            "HD Ticket Comment",
            filters={
                "reference_ticket": ticket2.name,
            },
            fields=["content", "name"],
        )
        self.assertEqual(
            len(comments), 3
        )  # 2 original comments + 1 merge comment (Ticket 1 merged into Ticket 2)

    def merge_footprint(self, *tickets) -> dict:
        """The notes and emails on each ticket, which a merge would add to."""
        return {
            ticket: (
                frappe.db.count("HD Ticket Comment", {"reference_ticket": ticket}),
                frappe.db.count(
                    "Communication",
                    {"reference_doctype": "HD Ticket", "reference_name": ticket},
                ),
            )
            for ticket in tickets
        }

    def test_merge_refuses_a_merged_target(self):
        source = make_ticket(description="Merge source")
        add_comment(source.name, "Note on the source")
        merged = make_ticket(description="Already merged")
        final = make_ticket(description="Final target")
        merge_ticket(source=merged.name, target=final.name)
        before = self.merge_footprint(source.name, merged.name)

        with self.assertRaises(frappe.ValidationError):
            merge_ticket(source=source.name, target=merged.name)

        self.assertEqual(self.merge_footprint(source.name, merged.name), before)
        source.reload()
        self.assertFalse(source.is_merged)
        self.assertNotEqual(source.status, "Closed")

    def test_merge_refuses_a_merged_source(self):
        source = make_ticket(description="Merge source")
        add_comment(source.name, "Note on the source")
        first = make_ticket(description="First target")
        second = make_ticket(description="Second target")
        merge_ticket(source=source.name, target=first.name)
        before = self.merge_footprint(source.name, second.name)

        with self.assertRaises(frappe.ValidationError):
            merge_ticket(source=source.name, target=second.name)

        self.assertEqual(self.merge_footprint(source.name, second.name), before)
        source.reload()
        self.assertEqual(source.merged_with, first.name)

    def test_reply_to_merged_ticket_redirects_to_target(self):
        source = make_ticket(description="Merged source")
        target = make_ticket(description="Merge target")

        merge_ticket(source=source.name, target=target.name)
        source.reload()
        self.assertTrue(source.is_merged)
        self.assertEqual(source.status, "Closed")

        # An incoming reply lands on the merged source ticket.
        communication = frappe.get_doc(
            {
                "doctype": "Communication",
                "communication_type": "Communication",
                "communication_medium": "Email",
                "sent_or_received": "Received",
                "subject": f"Re: {source.subject}",
                "content": "Customer reply to merged ticket",
                "reference_doctype": "HD Ticket",
                "reference_name": source.name,
            }
        ).insert(ignore_permissions=True)

        # The merged source must stay closed and merged.
        source.reload()
        self.assertEqual(source.status, "Closed")
        self.assertTrue(source.is_merged)

        # The communication is redirected to the target ticket.
        self.assertEqual(
            frappe.db.get_value("Communication", communication.name, "reference_name"),
            target.name,
        )

    def test_merge_cycle_does_not_resolve_target(self):
        # A corrupt cycle (A merged into B, B merged back into A) must not redirect a reply
        # onto another merged ticket, which would recurse until the request fails.
        ticket_a = make_ticket(description="Cycle A")
        ticket_b = make_ticket(description="Cycle B")

        merge_ticket(source=ticket_a.name, target=ticket_b.name)
        ticket_b.reload()
        ticket_b.db_set("is_merged", 1)
        ticket_b.db_set("merged_with", ticket_a.name)

        ticket_a.reload()
        self.assertIsNone(ticket_a.get_merge_target())

    def test_reply_on_unresolvable_merge_is_not_dropped(self):
        # No safe merge target (corrupt cycle): the reply must be handled here, not dropped.
        ticket_a = make_ticket(description="Cycle A")
        ticket_b = make_ticket(description="Cycle B")

        merge_ticket(source=ticket_a.name, target=ticket_b.name)
        ticket_b.reload()
        ticket_b.db_set("is_merged", 1)
        ticket_b.db_set("merged_with", ticket_a.name)

        communication = frappe.get_doc(
            {
                "doctype": "Communication",
                "communication_type": "Communication",
                "communication_medium": "Email",
                "sent_or_received": "Received",
                "subject": f"Re: {ticket_a.subject}",
                "content": "Customer reply on cyclic merge",
                "reference_doctype": "HD Ticket",
                "reference_name": ticket_a.name,
            }
        ).insert(ignore_permissions=True)

        # The reply stays on this ticket (not redirected) and is handled here.
        self.assertEqual(
            frappe.db.get_value("Communication", communication.name, "reference_name"),
            ticket_a.name,
        )
        ticket_a.reload()
        self.assertIsNotNone(ticket_a.last_customer_response)

    def test_a_reply_updates_its_ticket_without_write_permission(self):
        """Whoever may add a communication, such as an integration's user,
        updates its ticket, though it may not write tickets."""
        ticket = make_ticket(raised_by="reply_requester@example.com")
        integration = create_user("reply_integration@example.com").name
        self.assertFalse(
            frappe.has_permission(
                "HD Ticket", "write", doc=ticket.name, user=integration
            )
        )

        add_received_message_as(integration, ticket.name)

        ticket.reload()
        self.assertIsNotNone(ticket.last_customer_response)

    def test_a_reply_reopens_a_closed_portal_ticket_without_write_permission(self):
        """A non-agent may not edit a closed portal ticket, but a reply it may add
        still reopens it, as a reply by email does."""
        ticket = make_ticket(
            raised_by="reply_requester@example.com", via_customer_portal=1
        )
        ticket.reload()
        ticket.status = "Closed"
        ticket.save()
        integration = create_user("reply_integration@example.com").name

        add_received_message_as(integration, ticket.name)

        ticket.reload()
        self.assertNotEqual(ticket.status, "Closed")
        self.assertIsNotNone(ticket.last_customer_response)

        # The portal user's own edit of a closed ticket is still refused.
        ticket.status = "Closed"
        ticket.save()
        frappe.set_user(integration)
        try:
            ticket.load_doc_before_save()
            ticket.flags.ignore_permissions = False  # make_ticket inserts with it on
            self.assertRaises(frappe.PermissionError, ticket.check_update_perms)
            ticket.flags.ignore_permissions = True
            ticket.check_update_perms()
        finally:
            frappe.set_user("Administrator")

    def test_a_reply_to_a_merged_ticket_updates_the_target_without_write(self):
        source = make_ticket(raised_by="reply_requester@example.com")
        target = make_ticket(raised_by="reply_requester@example.com")
        merge_ticket(source=source.name, target=target.name)
        integration = create_user("reply_integration@example.com").name

        reply = add_received_message_as(integration, source.name)

        self.assertEqual(
            frappe.db.get_value("Communication", reply, "reference_name"), target.name
        )
        target.reload()
        self.assertIsNotNone(target.last_customer_response)

    def test_ticket_split(self):
        ticket1 = make_ticket(description="Test Desc for split")

        ticket1.reply_via_agent(message="Test reply to split")
        communcation_name = frappe.get_all(
            "Communication",
            filters={
                "reference_doctype": "HD Ticket",
                "reference_name": ticket1.name,
            },
            pluck="name",
        )[0]
        self.assertTrue(communcation_name)

        ticket2: str = split_ticket(
            subject="Split Ticket", communication_id=communcation_name
        )
        ticket2_doc = frappe.get_doc("HD Ticket", ticket2)
        self.assertTrue(ticket2_doc)
        self.assertEqual(ticket2_doc.subject, "Split Ticket")
        self.assertTrue(
            frappe.get_value("Communication", communcation_name, "reference_name"),
            ticket2_doc.name,
        )

    def test_parse_content_embeds_site_files_only(self):
        """
        Site file images must swap src for embed (so the framework inlines them
        as cid attachments), while external and data URIs keep their src.
        """
        ticket = make_ticket()
        shot = make_private_file(agent, file_name="shot.png")
        frappe.set_user(agent)

        parsed = ticket.parse_content(f'<img src="{shot.file_url}">')
        self.assertIn(f'embed="{shot.file_url}"', parsed)
        self.assertNotIn("src=", parsed)

        parsed = ticket.parse_content('<img src="/files/public.png">')
        self.assertIn('embed="/files/public.png"', parsed)
        self.assertNotIn("src=", parsed)

        external = '<img src="https://example.com/logo.png"/>'
        self.assertEqual(ticket.parse_content(external), external)

        data_uri = '<img src="data:image/png;base64,AAA"/>'
        self.assertEqual(ticket.parse_content(data_uri), data_uri)

        self.assertEqual(ticket.parse_content(""), "")

    def test_parse_content_embeds_only_private_files_the_sender_can_read(self):
        """The mail is built from the file on disk without a permission check,
        so a private image the sender can't read keeps its src."""
        ticket = make_ticket()
        foreign = make_private_file(non_agent, file_name="foreign.png")
        frappe.set_user(agent)

        for src in (foreign.file_url, "/private/files/missing.png"):
            with self.subTest(src):
                content = f'<img src="{src}"/>'
                self.assertEqual(ticket.parse_content(content), content)

    def test_parse_content_disarms_embeds_it_did_not_set(self):
        """Frappe's mail builder reads every embed="..." in the HTML from disk,
        wherever it appears; only the ones parse_content set may stay."""
        ticket = make_ticket()
        own = make_private_file(agent, file_name="own.png")
        foreign = make_private_file(non_agent, file_name="foreign.png")
        frappe.set_user(agent)
        url = foreign.file_url

        for content in (
            f'<p embed="{url}">on another tag</p>',
            f'<img src="https://example.com/a.png" data-embed="{url}"/>',
            f'<p>plain text embed="{url}"</p>',
            f"<p>escaped text embed=&quot;{url}&quot;</p>",
            f"<p title=\"embed='{url}'\">in an attribute value</p>",
        ):
            with self.subTest(content):
                self.assertIsNone(EMBED_PATTERN.search(ticket.parse_content(content)))

        parsed = ticket.parse_content(f'<p>embed="{url}"</p><img src="{own.file_url}">')
        self.assertEqual(EMBED_PATTERN.findall(parsed), [own.file_url])

    def test_parse_content_does_not_unescape_an_approved_name_twice(self):
        """An approved file name that looks like an entity keeps only itself,
        not the file its decoded form names."""
        foreign = make_private_file(non_agent, file_name="lowbar_b.png")
        own_name = foreign.file_url.rsplit("/", 1)[1].replace("_", "&lowbar;")
        own = make_private_file(agent, file_name=own_name)
        self.assertEqual(unescape(own.file_url), foreign.file_url)
        ticket = make_ticket()
        frappe.set_user(agent)

        parsed = ticket.parse_content(
            f'<p>embed="{foreign.file_url}"</p><img src="{escape(own.file_url)}">'
        )
        embeds = [unescape(path) for path in EMBED_PATTERN.findall(parsed)]
        self.assertEqual(embeds, [own.file_url])

    def test_portal_reply_mail_keeps_the_agents_inline_image(self):
        """The embed parse_content approved survives the portal reply template,
        including a file name that is escaped in HTML."""
        image = make_private_file("Administrator", file_name="Q&A.png")
        ticket = make_ticket(via_customer_portal=1)
        kwargs = send_reply_with_template(
            ticket, None, message=f'<p>See</p><img src="{escape(image.file_url)}">'
        )
        embeds = [unescape(path) for path in EMBED_PATTERN.findall(kwargs["message"])]
        self.assertEqual(embeds, [image.file_url])

    def test_ticket_inside_working_hours(self):
        inside_working_hour = get_current_week_monday(hours=14)
        with self.freeze_time(inside_working_hour):
            ticket = make_ticket(priority="High")
            self.assertFalse(ticket.raised_outside_working_hours)

    def test_ticket_inside_working_hours_currently_outside(self):
        monday = get_current_week_monday(hours=0)
        with self.freeze_time(add_to_date(monday, hours=14)):
            # Ticket created inside working hours
            ticket = make_ticket(priority="High")
            self.assertFalse(ticket.raised_outside_working_hours)
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertFalse(banner_shown)

        ticket.reload()
        with self.freeze_time(add_to_date(monday, hours=20)):
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertFalse(banner_shown)

    def test_ticket_outside_working_hours(self):
        outside_working_hour = get_current_week_monday(hours=8)
        with self.freeze_time(outside_working_hour):
            ticket = make_ticket(priority="High")
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertTrue(ticket.raised_outside_working_hours)
            self.assertTrue(banner_shown)

    def test_ticket_outside_working_hours_currently_in_working_hour(self):
        monday = get_current_week_monday(hours=0)
        with self.freeze_time(add_to_date(monday, hours=8)):
            ticket = make_ticket(priority="High")
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertTrue(ticket.raised_outside_working_hours)
            self.assertTrue(banner_shown)

        ticket.reload()
        newtime = add_to_date(monday, days=1, hours=14)
        with self.freeze_time(newtime):
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertFalse(banner_shown)
            self.assertTrue(ticket.raised_outside_working_hours)

    def test_ticket_outside_working_hours_weekend(self):
        weekend = add_to_date(get_current_week_monday(), days=5, hours=14)
        with self.freeze_time(weekend):
            ticket = make_ticket(priority="High")
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertTrue(ticket.raised_outside_working_hours)
            self.assertTrue(banner_shown)

    def test_ticket_outside_working_hours_agent_replied(self):
        outside_working_hour = get_current_week_monday(hours=8)
        with self.freeze_time(outside_working_hour):
            ticket = make_ticket(priority="High")
            ticket.reply_via_agent(message="Test reply to split")
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertTrue(ticket.raised_outside_working_hours)
            self.assertFalse(banner_shown)

    def test_if_banner_not_shown_after_next_working_day(self):
        monday = get_current_week_monday(hours=0)
        with self.freeze_time(add_to_date(monday, hours=20)):
            ticket = make_ticket(priority="low")

        ticket.reload()
        next_working_day = add_to_date(monday, days=1, hours=20)
        with self.freeze_time(next_working_day):
            banner_shown = show_outside_hours_banner(ticket.name)["show"]
            self.assertFalse(banner_shown)

    def test_ticket_outside_working_hours_next_day_holiday(self):
        monday = get_current_week_monday(hours=0)
        add_holiday(getdate(add_to_date(monday, days=1)), "Test Holiday")
        self.addCleanup(remove_holidays)

        with self.freeze_time(add_to_date(monday, hours=20)):
            ticket = make_ticket(priority="High")
            self.assertTrue(ticket.raised_outside_working_hours)

        ticket.reload()
        with self.freeze_time(add_to_date(monday, days=1, hours=14)):
            # Tuesday is a holiday, so the banner stays up
            self.assertTrue(show_outside_hours_banner(ticket.name)["show"])

        with self.freeze_time(add_to_date(monday, days=2, hours=14)):
            # Wednesday is the next working day
            self.assertFalse(show_outside_hours_banner(ticket.name)["show"])

    def test_ticket_raised_on_holiday(self):
        tuesday_afternoon = add_to_date(get_current_week_monday(hours=14), days=1)
        add_holiday(getdate(tuesday_afternoon), "Test Holiday")
        self.addCleanup(remove_holidays)

        with self.freeze_time(tuesday_afternoon):
            ticket = make_ticket(priority="High")
            self.assertTrue(ticket.raised_outside_working_hours)
            self.assertTrue(show_outside_hours_banner(ticket.name)["show"])

    def test_banner_needs_read_permission_on_the_ticket(self):
        with self.freeze_time(get_current_week_monday(hours=8)):
            ticket = make_ticket(priority="High")
            try:
                frappe.set_user(agent)
                self.assertTrue(show_outside_hours_banner(ticket.name)["show"])

                frappe.set_user(non_agent)
                with self.assertRaises(frappe.PermissionError):
                    show_outside_hours_banner(ticket.name)
            finally:
                frappe.set_user("Administrator")

    def test_banner_renders_without_a_response_deadline(self):
        ticket = make_ticket()
        ticket.db_set("response_by", None)
        with hd_settings(outside_working_hours_message=""):
            banner = get_rendered_banner_msg(ticket.name)["banner_msg"]
        self.assertEqual(
            banner,
            frappe.render_template(default_banner_msg, {"next_working_day": None}),
        )

    def test_banner_message_renders_with_data_only(self):
        ticket = make_ticket()
        with hd_settings(outside_working_hours_message="{{ frappe.session.user }}"):
            banner = get_rendered_banner_msg(ticket.name)["banner_msg"]
        with hd_settings(outside_working_hours_message=""):
            default = get_rendered_banner_msg(ticket.name)["banner_msg"]
        self.assertEqual(banner, default)
        self.assertTrue(banner.startswith("Thanks for reaching out"))

    def test_contact_ticket_visibility(self):
        """
        Test case to validate that contact can only see the tickets raised by them only.
        If part of any org still should only see the tickets raised by them and not the tickets raised by other contacts of the same org. It should also set the customer of the ticket as the org to which contact belongs to.
        """
        user_contact = create_contact("Test C1", CONTACTS[0])
        user = user_contact.get("user", "")
        frappe.set_user(user)
        tickets = frappe.get_list("HD Ticket", filters={"owner": user}, pluck="name")
        self.assertEqual(len(tickets), 0)

        make_ticket()
        tickets = frappe.get_list("HD Ticket", filters={"owner": user}, pluck="name")
        self.assertEqual(len(tickets), 1)

    def test_ticket_visibility_within_customer(self):
        """
        Test case to validate ticket visibility for contacts linked with same customer
        Checks:
            - Contact linked with same customer should be able to raise ticket for that customer
            - Contact should only see the tickets raised by them if they are not HD Customer Manager
            - If contact is made manager, they should see all the tickets of the customer
        """
        user_contact1 = create_contact("Test C1", CONTACTS[0])
        user_contact2 = create_contact("Test C2", CONTACTS[1])
        contacts = [
            {"contact_name": user_contact1.get("contact")},
            {"contact_name": user_contact2.get("contact")},
        ]
        customer = create_customer(CUSTOMERS[0], contacts)

        frappe.set_user(user_contact1.get("user"))
        ticket1 = make_ticket()

        frappe.set_user(user_contact2.get("user"))
        ticket2 = make_ticket()

        frappe.set_user(user_contact1.get("user"))
        ticket3 = make_ticket()
        user1_tickets = frappe.get_list("HD Ticket", fields=["name", "customer"])

        self.assertEqual(
            set([ticket["name"] for ticket in user1_tickets]),
            set([ticket1.name, ticket3.name]),
        )
        for ticket in user1_tickets:
            self.assertEqual(
                ticket["customer"],
                customer.name,
                "Customer should be set as {0}, but got {1}".format(
                    customer.name, ticket["customer"]
                ),
            )

        frappe.set_user(user_contact2.get("user", ""))
        user2_tickets = frappe.get_list("HD Ticket", pluck="name")
        self.assertEqual(
            set(user2_tickets),
            set([ticket2.name]),
            "User should only see the tickets raised by them if they are not HD Customer Manager",
        )

        frappe.set_user("Administrator")
        customer.reload()
        update_role_in_customer(
            customer, user_contact2.get("contact"), "HD Customer Manager", True
        )

        frappe.set_user(user_contact2.get("user", ""))
        user2_manager_tickets = frappe.get_list("HD Ticket", pluck="name")
        self.assertEqual(
            set(user2_manager_tickets),
            set([ticket1.name, ticket2.name, ticket3.name]),
            "Manager should see all the tickets of the customer",
        )

    def test_contact_ticket_visibility_in_multiple_org(self):
        """
        Test case to validate ticket visibility for contacts linked with multiple customers
        Checks:
            - Contact linked with multiple customers should be able to raise ticket for both customers
            - Contact should only see the tickets raised by them even if they are linked with multiple customers
            - If contact is made manager in one org, they should only see the tickets of that org where they are manager and the tickets raised by them in other org, but not the tickets of other org where they are not manager
            - Customer of the ticket should be set as the org for which ticket is raised, even if contact is linked with multiple orgs
        """
        user_contact1 = create_contact("Test C1", CONTACTS[0])
        user_contact2 = create_contact("Test C2", CONTACTS[1])
        user_contact3 = create_contact("Test C3", CONTACTS[2])
        contacts_org1 = [
            {"contact_name": user_contact1.get("contact")},
            {"contact_name": user_contact2.get("contact")},
        ]
        contacts_org2 = [
            {"contact_name": user_contact2.get("contact")},
            {"contact_name": user_contact3.get("contact")},
        ]
        customer1 = create_customer(CUSTOMERS[0], contacts_org1)
        customer2 = create_customer(CUSTOMERS[1], contacts_org2)

        frappe.set_user(user_contact1.get("user"))
        contact1_ticket1 = make_ticket()
        self.assertEqual(contact1_ticket1.customer, customer1.name)

        frappe.set_user(user_contact2.get("user"))
        contact2_ticket1 = make_ticket(save=False, via_customer_portal=True)
        self.assertRaises(frappe.ValidationError, contact2_ticket1.save)  # throws error
        # adds customer explicitly and saves
        contact2_ticket1.customer = customer1.name
        contact2_ticket1.save()
        self.assertEqual(contact2_ticket1.customer, customer1.name)

        contact2_ticket2 = make_ticket(customer=customer2.name)
        self.assertEqual(contact2_ticket2.customer, customer2.name)

        user2_tickets = frappe.get_list("HD Ticket", fields=["name", "customer"])
        self.assertEqual(
            set([ticket["name"] for ticket in user2_tickets]),
            set([contact2_ticket1.name, contact2_ticket2.name]),
            "User should only see the tickets raised by them",
        )

        frappe.set_user(user_contact1.get("user", ""))
        user1_tickets = frappe.get_list("HD Ticket", fields=["name", "customer"])
        self.assertEqual(
            set([ticket["name"] for ticket in user1_tickets]),
            set([contact1_ticket1.name]),
            "User should only see the tickets raised by them",
        )
        for ticket in user1_tickets:
            self.assertEqual(
                ticket["customer"],
                customer1.name,
                "Customer should be set as {0}, but got {1}".format(
                    customer1.name, ticket["customer"]
                ),
            )

        frappe.set_user(user_contact3.get("user", ""))
        contact3_ticket1 = make_ticket()
        self.assertEqual(contact3_ticket1.customer, customer2.name)
        contact3_tickets = frappe.get_list("HD Ticket", fields=["name", "customer"])
        self.assertEqual(
            set([ticket["name"] for ticket in contact3_tickets]),
            set([contact3_ticket1.name]),
            "User should only see the tickets raised by them",
        )

        update_role_in_customer(
            customer1, user_contact1.get("contact"), "HD Customer Manager", True
        )
        frappe.set_user(user_contact1.get("user", ""))
        user1_manager_tickets = frappe.get_list("HD Ticket", pluck="name")
        self.assertEqual(
            set(user1_manager_tickets),
            set([contact1_ticket1.name, contact2_ticket1.name]),
            "Manager should see all the tickets of the customer",
        )
        frappe.set_user(user_contact2.get("user", ""))
        user2_tickets = frappe.get_list("HD Ticket", pluck="name")
        self.assertEqual(
            set(user2_tickets),
            set(
                [
                    contact2_ticket1.name,
                    contact2_ticket2.name,
                ]
            ),
            "User should only see the tickets raised by them",
        )

        update_role_in_customer(
            customer2, user_contact2.get("contact"), "HD Customer Manager", True
        )

        frappe.set_user(user_contact2.get("user", ""))
        user2_manager_tickets = frappe.get_list("HD Ticket", pluck="name")
        self.assertEqual(
            set(user2_manager_tickets),
            set(
                [
                    contact2_ticket1.name,
                    contact2_ticket2.name,
                    contact3_ticket1.name,
                ]
            ),
            "Manager should see all the tickets of the customer where they are manager and also the tickets raised by them",
        )

        frappe.set_user(user_contact1.get("user", ""))
        user1_manager_tickets = frappe.get_list("HD Ticket", pluck="name")
        self.assertEqual(
            set(user1_manager_tickets),
            set([contact1_ticket1.name, contact2_ticket1.name]),
            "Manager should see all the tickets of the customer where they are manager and also the tickets raised by them",
        )

        frappe.set_user("Administrator")
        user_contact4 = create_contact("Test C4", CONTACTS[3])
        add_contact_in_customer(customer1, user_contact4.get("contact"), True, True)
        update_role_in_customer(
            customer1, user_contact1.get("contact"), "HD Customer", False
        )

        frappe.set_user(user_contact1.get("user", ""))
        user1_tickets = frappe.get_list("HD Ticket", fields=["name", "customer"])
        self.assertEqual(
            set([ticket["name"] for ticket in user1_tickets]),
            set([contact1_ticket1.name]),
            "User should only see the tickets raised by them",
        )
        for ticket in user1_tickets:
            self.assertEqual(
                ticket["customer"],
                customer1.name,
                "Customer should be set as {0}, but got {1}".format(
                    customer1.name, ticket["customer"]
                ),
            )

        frappe.set_user(user_contact4.get("user", ""))
        user4_tickets = frappe.get_list("HD Ticket", fields=["name", "customer"])
        self.assertEqual(
            set([ticket["name"] for ticket in user4_tickets]),
            set([contact1_ticket1.name, contact2_ticket1.name]),
            "User should see all the tickets of the customer where they are added as contact",
        )
        for ticket in user4_tickets:
            self.assertEqual(
                ticket["customer"],
                customer1.name,
                "Customer should be set as {0}, but got {1}".format(
                    customer1.name, ticket["customer"]
                ),
            )

    def test_contact_invalid_customer_ticket(self):
        # a contact should not be able to raise ticket for a customer they are not part of
        user_contact1 = create_contact("Test C1", CONTACTS[0])
        customer1 = create_customer(
            CUSTOMERS[0], [{"contact_name": user_contact1.get("contact")}]
        )
        customer2 = create_customer(CUSTOMERS[1], [])
        frappe.set_user(user_contact1.get("user"))
        contact1_ticket1 = make_ticket(customer=customer1.name)
        self.assertEqual(contact1_ticket1.customer, customer1.name)
        contact1_ticket2 = make_ticket(customer=customer2.name, save=False)
        self.assertRaises(frappe.ValidationError, contact1_ticket2.save)

    def test_reply_via_agent_with_only_cc(self):
        """
        reply_via_agent should succeed when only cc is provided and to is empty/None
        """
        ticket = make_ticket()
        cc_recipient = "cc_only@test.com"
        ticket.reply_via_agent(message="Test reply", cc=cc_recipient)
        communication_doc = get_latest_ticket_communication(ticket.name)
        if hasattr(communication_doc, "to") and communication_doc.to:
            self.assertFalse(communication_doc.to)
        if hasattr(communication_doc, "cc") and communication_doc.cc:
            self.assertEqual(communication_doc.cc, cc_recipient)
        if hasattr(communication_doc, "bcc") and communication_doc.bcc:
            self.assertFalse(communication_doc.bcc)

    def test_reply_via_agent_with_only_bcc(self):
        """
        reply_via_agent should succeed when only bcc is provided and to is empty/None
        """
        ticket = make_ticket()
        bcc_recipient = "bcc_only@test.com"
        ticket.reply_via_agent(message="Test reply", bcc=bcc_recipient)
        communication_doc = get_latest_ticket_communication(ticket.name)
        if hasattr(communication_doc, "to") and communication_doc.to:
            self.assertFalse(communication_doc.to)
        if hasattr(communication_doc, "cc") and communication_doc.cc:
            self.assertFalse(communication_doc.cc)
        if hasattr(communication_doc, "bcc") and communication_doc.bcc:
            self.assertEqual(communication_doc.bcc, bcc_recipient)

    def test_reply_via_agent_with_cc_and_bcc_no_to(self):
        """
        reply_via_agent should succeed when both cc and bcc are provided but to is empty
        """
        ticket = make_ticket()
        cc_recipient = "cc_combo@test.com"
        bcc_recipient = "bcc_combo@test.com"
        ticket.reply_via_agent(message="Test reply", cc=cc_recipient, bcc=bcc_recipient)
        comm = get_latest_ticket_communication(ticket.name)
        communication_doc = get_latest_ticket_communication(ticket.name)
        if hasattr(communication_doc, "to") and communication_doc.to:
            self.assertFalse(communication_doc.to)
        if hasattr(communication_doc, "cc") and communication_doc.cc:
            self.assertEqual(communication_doc.cc, cc_recipient)
        if hasattr(communication_doc, "bcc") and communication_doc.bcc:
            self.assertEqual(communication_doc.bcc, bcc_recipient)

    def test_agent_reply_stores_unique_message_id_and_threads_onto_previous(self):
        """Without this, every agent reply arrives as a new thread."""
        ticket = make_ticket()

        ticket.reply_via_agent(message="First reply", to="customer@test.com")
        first = get_latest_ticket_communication(ticket.name)

        ticket.reload()
        ticket.reply_via_agent(message="Second reply", to="customer@test.com")
        second = get_latest_ticket_communication(ticket.name)

        self.assertTrue(first.message_id, "reply must store its own id")
        self.assertTrue(second.message_id, "reply must store its own id")
        self.assertNotEqual(
            first.message_id, second.message_id, "ids must not be reused"
        )
        self.assertEqual(
            second.in_reply_to, first.name, "second reply follows the first"
        )

    def test_agent_reply_sends_the_message_id_it_stored(self):
        """If we store an id but send a different one, the customer never has the id
        the next reply points at."""
        email_account = frappe.get_doc(
            {
                "doctype": "Email Account",
                "email_account_name": "Threading Test",
                "email_id": "threading-test@example.com",
                "enable_outgoing": 1,
                "smtp_server": "smtp.example.com",
            }
        ).insert(ignore_if_duplicate=True)

        reply_email_enabled = frappe.db.get_single_value(
            "HD Settings", "enable_reply_email_via_agent"
        )
        frappe.db.set_single_value("HD Settings", "enable_reply_email_via_agent", 1)
        try:
            ticket = make_ticket()
            with patch("frappe.sendmail") as sendmail:
                ticket.reply_via_agent(
                    message="Reply",
                    to="customer@test.com",
                    from_email={
                        "email_account": email_account.name,
                        "email_id": email_account.email_id,
                    },
                )
        finally:
            # rollback is per test class, so restore or later tests inherit this
            frappe.db.set_single_value(
                "HD Settings", "enable_reply_email_via_agent", reply_email_enabled
            )

        communication = get_latest_ticket_communication(ticket.name)
        self.assertTrue(sendmail.called, "reply should have been emailed")
        self.assertEqual(
            sendmail.call_args.kwargs.get("message_id"),
            communication.message_id,
            "wire Message-Id must match the one stored on the Communication",
        )

    def test_reply_to_uses_the_rendered_template(self):
        ticket = make_ticket()
        sent = send_reply_with_template(ticket, "support+{{ doc.name }}@example.com")
        self.assertEqual(sent["reply_to"], f"support+{ticket.name}@example.com")
        self.assertEqual(sent["sender"], REPLY_ACCOUNT_EMAIL, "sender is unchanged")

    def test_reply_uses_the_email_content_on_every_ticket_when_set(self):
        ticket = make_ticket()
        self.assertFalse(ticket.via_customer_portal)
        with hd_settings(
            reply_via_agent_email_content="<p>Ticket #{{ doc.name }}</p>{{ message }}",
            reply_via_agent_template_for_all_tickets=1,
        ):
            sent = send_reply_with_template(ticket, None, message="Hello there")

        self.assertIn(f"<p>Ticket #{ticket.name}</p>", sent["message"])
        self.assertIn("Hello there", sent["message"])

    def test_reply_is_sent_as_written_on_other_tickets_by_default(self):
        ticket = make_ticket()
        with hd_settings(
            reply_via_agent_email_content="<p>Ticket #{{ doc.name }}</p>{{ message }}",
            reply_via_agent_template_for_all_tickets=0,
        ):
            sent = send_reply_with_template(ticket, None, message="Hello there")

        self.assertNotIn("Ticket #", sent["message"])
        self.assertIn("Hello there", sent["message"])

    def test_reply_to_is_the_account_address_without_a_template(self):
        ticket = make_ticket()
        for template in (None, "", "  \n"):
            sent = send_reply_with_template(ticket, template)
            self.assertEqual(sent["reply_to"], REPLY_ACCOUNT_EMAIL, repr(template))
            ticket.reload()

    def test_reply_to_falls_back_and_logs_when_the_template_fails(self):
        """A broken template must not block the reply, nor show an error to the agent."""
        ticket = make_ticket()
        error_logs = {"reference_doctype": "HD Ticket", "reference_name": ticket.name}
        logged_before = frappe.db.count("Error Log", error_logs)
        messages_before = len(frappe.get_message_log())

        sent = send_reply_with_template(ticket, "support+{{ doc.name @example.com")

        self.assertEqual(sent["reply_to"], REPLY_ACCOUNT_EMAIL)
        self.assertEqual(len(frappe.get_message_log()), messages_before)
        self.assertEqual(
            frappe.db.count("Error Log", error_logs),
            logged_before + 1,
            "the failure is logged against the ticket",
        )

    def test_reply_to_falls_back_on_an_invalid_address(self):
        ticket = make_ticket()
        for template in ("not an address {{ doc.name }}", "{% if false %}x{% endif %}"):
            sent = send_reply_with_template(ticket, template)
            self.assertEqual(sent["reply_to"], REPLY_ACCOUNT_EMAIL, template)
            ticket.reload()

    def test_reply_to_template_can_sign_the_ticket_key(self):
        """Jinja's sha256_hash is the same as Python's hashlib, so a service can
        recompute the address from the ticket's key to check a reply is genuine."""
        template = (
            "{% if doc.key %}support+r1-{{ doc.name }}-"
            '{{ frappe.utils.sha256_hash("salt:" ~ doc.key)[:26] }}'
            "@example.com{% endif %}"
        )
        ticket = make_ticket()
        self.assertTrue(ticket.key)
        mac = hashlib.sha256(f"salt:{ticket.key}".encode()).hexdigest()[:26]

        sent = send_reply_with_template(ticket, template)

        self.assertEqual(
            sent["reply_to"], f"support+r1-{ticket.name}-{mac}@example.com"
        )

    def test_acknowledgement_reply_to_uses_the_rendered_template(self):
        ticket, sent = acknowledge_new_ticket("support+{{ doc.name }}@example.com")
        self.assertEqual(sent["reply_to"], f"support+{ticket.name}@example.com")
        self.assertEqual(sent["recipients"], [ticket.raised_by])

    def test_acknowledgement_reply_to_can_sign_the_ticket_key(self):
        """The acknowledgement is sent after insert, so it signs the stored key."""
        template = (
            "{% if doc.key %}support+r1-{{ doc.name }}-"
            '{{ frappe.utils.sha256_hash("salt:" ~ doc.key)[:26] }}'
            "@example.com{% endif %}"
        )
        ticket, sent = acknowledge_new_ticket(template)

        key = frappe.db.get_value("HD Ticket", ticket.name, "key")
        self.assertTrue(key)
        mac = hashlib.sha256(f"salt:{key}".encode()).hexdigest()[:26]
        self.assertEqual(
            sent["reply_to"], f"support+r1-{ticket.name}-{mac}@example.com"
        )

    def test_acknowledgement_has_no_reply_to_without_a_template(self):
        """Frappe then uses the sender, as it did before the template existed."""
        for template in (None, "", "  \n"):
            _, sent = acknowledge_new_ticket(template)
            self.assertIsNone(sent["reply_to"], repr(template))

    def test_acknowledgement_reply_to_falls_back_and_logs_when_the_template_fails(
        self,
    ):
        before = set(frappe.get_all("Error Log", pluck="name"))
        ticket, sent = acknowledge_new_ticket("support+{{ doc.name @example.com")

        self.assertIsNone(sent["reply_to"])
        self.assertEqual(
            [
                (log.method, log.reference_doctype, log.reference_name)
                for log in new_error_logs(before)
            ],
            [("Reply-To template could not be rendered", "HD Ticket", ticket.name)],
            "the template failure is logged once against the ticket",
        )

    def test_acknowledgement_failure_does_not_block_the_ticket(self):
        """A mail error is logged against the ticket, and the ticket is still created."""

        def sendmail(**kwargs):
            if is_acknowledgement(kwargs):
                raise Exception("mail server refused the message")

        before = set(frappe.get_all("Error Log", pluck="name"))
        with acknowledgement_on(), patch("frappe.sendmail", side_effect=sendmail):
            ticket = make_ticket()

        self.assertTrue(frappe.db.exists("HD Ticket", ticket.name))
        self.assertEqual(
            [
                (log.method, log.reference_doctype, log.reference_name)
                for log in new_error_logs(before)
            ],
            [(ACK_FAILED, "HD Ticket", ticket.name)],
        )

    def test_acknowledgement_deadlock_or_timeout_fails_the_ticket(self):
        """The transaction is lost, so the caller must retry it: not a log."""
        for error in (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
            with self.subTest(error=error.__name__):

                def sendmail(**kwargs):
                    if is_acknowledgement(kwargs):
                        raise error

                before = set(frappe.get_all("Error Log", pluck="name"))
                with (
                    acknowledgement_on(),
                    patch("frappe.sendmail", side_effect=sendmail),
                    self.assertRaises(error),
                ):
                    make_ticket()
                self.assertEqual(new_error_logs(before), [])

    def test_mail_failure_logs_hold_no_ticket_secrets(self):
        """A failed acknowledgement or feedback email logs its traceback without
        frame variables, which would copy the ticket's key and requester."""

        def sendmail(**kwargs):
            raise Exception("mail server refused the message")

        requester = create_user("log_secrets_requester@example.com").name
        before = set(frappe.get_all("Error Log", pluck="name"))
        # Frappe only adds frame variables to tracebacks in developer mode.
        with (
            patch.dict(frappe.conf, {"developer_mode": 1}),
            patch("frappe.sendmail", side_effect=sendmail),
        ):
            with acknowledgement_on():
                ticket = make_ticket(raised_by=requester)
            with feedback_on():
                close_ticket(ticket)

        key = frappe.db.get_value("HD Ticket", ticket.name, "key")
        self.assertTrue(key)
        logs = frappe.get_all(
            "Error Log",
            filters={"name": ["in", [log.name for log in new_error_logs(before)]]},
            fields=["method", "error"],
        )
        self.assertEqual(
            sorted(log.method for log in logs), sorted([ACK_FAILED, FEEDBACK_FAILED])
        )
        for log in logs:
            with self.subTest(method=log.method):
                self.assertIn("mail server refused the message", log.error)
                self.assertNotIn(key, log.error)
                self.assertNotIn(requester, log.error)

    def test_broken_acknowledgement_content_shows_no_message(self):
        """A template error is logged against the ticket, not shown to whoever
        created it, and the default content is sent instead."""
        frappe.local.message_log = []
        before = set(frappe.get_all("Error Log", pluck="name"))
        with (
            acknowledgement_on(),
            hd_settings(acknowledgement_email_content="<p>{{ doc.name </p>"),
            patch("frappe.sendmail") as sendmail,
        ):
            ticket = make_ticket()

        self.assertTrue(frappe.db.exists("HD Ticket", ticket.name))
        self.assertEqual(frappe.get_message_log(), [])
        [sent] = acknowledgements(sendmail)
        self.assertIn(f"<strong>Ticket ID:</strong> {ticket.name}", sent["message"])
        self.assertEqual(
            [
                (log.method, log.reference_doctype, log.reference_name)
                for log in new_error_logs(before)
            ],
            [(TEMPLATE_FAILED, "HD Ticket", ticket.name)],
        )

    def test_template_failure_log_holds_no_ticket_secrets(self):
        """The template's context holds the ticket, so its error log must not
        list frame variables."""
        requester = create_user("log_secrets_requester@example.com").name
        before = set(frappe.get_all("Error Log", pluck="name"))
        # Frappe only adds frame variables to tracebacks in developer mode.
        with (
            patch.dict(frappe.conf, {"developer_mode": 1}),
            acknowledgement_on(),
            hd_settings(acknowledgement_email_content="<p>{{ doc.name </p>"),
            patch("frappe.sendmail"),
        ):
            ticket = make_ticket(raised_by=requester)

        key = frappe.db.get_value("HD Ticket", ticket.name, "key")
        self.assertTrue(key)
        [log] = frappe.get_all(
            "Error Log",
            filters={"name": ["in", [log.name for log in new_error_logs(before)]]},
            fields=["method", "error"],
        )
        self.assertEqual(log.method, TEMPLATE_FAILED)
        self.assertNotIn(key, log.error)
        self.assertNotIn(requester, log.error)

    def test_acknowledgement_content_renders_with_data_only(self):
        """Content that reaches for anything but the ticket's data is logged
        against the ticket, and the default content is sent instead."""
        todos = frappe.db.count("ToDo")
        before = set(frappe.get_all("Error Log", pluck="name"))
        with (
            acknowledgement_on(),
            hd_settings(acknowledgement_email_content=HOSTILE_CONTENT),
            patch("frappe.sendmail") as sendmail,
        ):
            ticket = make_ticket()

        [sent] = acknowledgements(sendmail)
        self.assertIn("created a support ticket", sent["message"])
        self.assertIn(f"<strong>Ticket ID:</strong> {ticket.name}", sent["message"])
        self.assertNotIn("frappe.", sent["message"])
        self.assertEqual(frappe.db.count("ToDo"), todos)
        self.assertEqual(
            [
                (log.method, log.reference_doctype, log.reference_name)
                for log in new_error_logs(before)
            ],
            [(TEMPLATE_FAILED, "HD Ticket", ticket.name)],
        )

    def test_acknowledgement_content_still_renders_ticket_fields(self):
        content = "<p>{{ doc.name }}: {{ doc.subject }}</p>"
        with (
            acknowledgement_on(),
            hd_settings(acknowledgement_email_content=content),
            patch("frappe.sendmail") as sendmail,
        ):
            ticket = make_ticket(subject="Printer & scanner")

        [sent] = acknowledgements(sendmail)
        self.assertEqual(sent["message"], f"<p>{ticket.name}: Printer & scanner</p>")

    def test_feedback_content_renders_with_data_only(self):
        ticket = make_ticket()
        ticket.reload()
        todos = frappe.db.count("ToDo")
        with (
            feedback_on(feedback_email_content=HOSTILE_CONTENT),
            patch("frappe.sendmail") as sendmail,
        ):
            ticket.status = "Closed"
            ticket.save()

        self.assertTrue(sendmail.called, "feedback should have been emailed")
        message = sendmail.call_args.kwargs["message"]
        self.assertIn("We’d love your feedback", message)
        self.assertIn(f"/ticket-feedback/new?key={ticket.key}", message)
        self.assertEqual(frappe.db.count("ToDo"), todos)

    def test_feedback_email_is_threaded_with_the_reply_to_template(self):
        """Like the acknowledgement: the Reply-To template applies, and the mail
        replies to the newest communication that has a Message-ID."""
        ticket = make_ticket()
        add_message(ticket.name, "Sent", agent, subject="Agent reply")
        threadable = frappe.db.get_value(
            "Communication",
            {"reference_name": ticket.name, "subject": "Agent reply"},
            "name",
        )
        frappe.db.set_value(
            "Communication", threadable, "message_id", "reply-1@example.com"
        )
        add_message(ticket.name, "Received", ticket.raised_by, subject="No id")
        with (
            feedback_on(reply_to_template="support+{{ doc.name }}@example.com"),
            patch("frappe.sendmail") as sendmail,
        ):
            close_ticket(ticket)

        [sent] = feedback_mails(sendmail)
        self.assertEqual(sent["recipients"], [ticket.raised_by])
        self.assertEqual(sent["reply_to"], f"support+{ticket.name}@example.com")
        self.assertEqual(sent["in_reply_to"], threadable)
        self.assertFalse(sent.get("now"), "the feedback email is queued")

    def test_feedback_email_is_queued_with_the_status_change(self):
        ticket = make_ticket()
        with (
            feedback_on(reply_to_template="support+{{ doc.name }}@example.com"),
            patch("frappe.are_emails_muted", return_value=False),
            patch.object(frappe.db, "commit") as commit,
        ):
            close_ticket(ticket)

        commit.assert_not_called()
        queued = [
            row
            for row in frappe.get_all(
                "Email Queue",
                filters={
                    "reference_doctype": "HD Ticket",
                    "reference_name": ticket.name,
                },
                fields=["status", "message"],
            )
            if FEEDBACK_HEADER in (row.message or "")
        ]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].status, "Not Sent")
        self.assertEqual(
            message_from_string(queued[0].message)["Reply-To"],
            f"support+{ticket.name}@example.com",
        )

    def test_feedback_email_has_no_link_while_its_form_is_unpublished(self):
        """The link carries the ticket's key, and leads nowhere without the form."""
        ticket = make_ticket()
        with (
            feedback_on(
                published=False, feedback_email_content="<p>Rate us: {{ url }}</p>"
            ),
            patch("frappe.sendmail") as sendmail,
        ):
            close_ticket(ticket)

        [sent] = feedback_mails(sendmail)
        self.assertNotIn(ticket.key, sent["message"])
        self.assertNotIn("/ticket-feedback/", sent["message"])

    def test_feedback_failure_is_logged_and_does_not_block_the_save(self):
        def sendmail(**kwargs):
            if (kwargs.get("email_headers") or {}).get(
                "X-Auto-Generated"
            ) == FEEDBACK_HEADER:
                raise Exception("mail server refused the message")

        ticket = make_ticket()
        before = set(frappe.get_all("Error Log", pluck="name"))
        with feedback_on(), patch("frappe.sendmail", side_effect=sendmail):
            close_ticket(ticket)

        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "status"), "Closed"
        )
        self.assertEqual(
            [
                (log.method, log.reference_doctype, log.reference_name)
                for log in new_error_logs(before)
            ],
            [(FEEDBACK_FAILED, "HD Ticket", ticket.name)],
        )

    def test_feedback_deadlock_or_timeout_fails_the_save(self):
        """A deadlock loses the transaction, so the caller must retry it."""
        for error in (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
            with self.subTest(error=error.__name__):
                ticket = make_ticket()
                before = set(frappe.get_all("Error Log", pluck="name"))
                with (
                    feedback_on(),
                    patch("frappe.sendmail", side_effect=error),
                    self.assertRaises(error),
                ):
                    close_ticket(ticket)
                self.assertEqual(new_error_logs(before), [])

    def test_no_feedback_email_for_a_merged_ticket(self):
        source = make_ticket(subject="Source")
        target = make_ticket(subject="Target")
        with feedback_on(), patch("frappe.sendmail") as sendmail:
            merge_ticket(source=source.name, target=target.name)

        self.assertTrue(frappe.db.get_value("HD Ticket", source.name, "is_merged"))
        self.assertEqual(feedback_mails(sendmail), [])

    def test_no_feedback_email_during_an_import_or_patch(self):
        for flag in ("in_import", "in_patch"):
            ticket = make_ticket()
            with feedback_on(), patch("frappe.sendmail") as sendmail:
                setattr(frappe.flags, flag, True)
                try:
                    close_ticket(ticket)
                finally:
                    setattr(frappe.flags, flag, False)
            self.assertEqual(feedback_mails(sendmail), [], flag)

    def test_reply_to_template_renders_with_data_only(self):
        ticket = make_ticket()
        for template in (
            '{{ frappe.db.get_value("User", "Administrator", "name") }}@example.com',
            "{{ frappe.session.user }}@example.com",
        ):
            sent = send_reply_with_template(ticket, template)
            self.assertEqual(sent["reply_to"], REPLY_ACCOUNT_EMAIL, template)
            ticket.reload()

    def test_no_acknowledgement_for_a_ticket_created_in_the_portal(self):
        with acknowledgement_on(), patch("frappe.sendmail") as sendmail:
            make_ticket(via_customer_portal=1)
        self.assertEqual(acknowledgements(sendmail), [])

    def test_no_acknowledgement_for_a_split_ticket(self):
        """A split is not a newly received request."""
        with acknowledgement_on(), patch("frappe.sendmail") as sendmail:
            ticket = make_ticket(description="Test Desc for split")
            communication = frappe.get_all(
                "Communication",
                filters={
                    "reference_doctype": "HD Ticket",
                    "reference_name": ticket.name,
                },
                pluck="name",
            )[0]
            split = split_ticket(subject="Split Ticket", communication_id=communication)

        self.assertTrue(frappe.db.get_value("HD Ticket", split, "ticket_split_from"))
        self.assertEqual(
            [ack["reference_name"] for ack in acknowledgements(sendmail)],
            [ticket.name],
            "only the original ticket is acknowledged",
        )

    def test_acknowledgement_is_queued_with_the_ticket(self):
        """The acknowledgement goes through the email queue and never commits the
        ticket's transaction half way through its creation."""
        with (
            acknowledgement_on("support+{{ doc.name }}@example.com"),
            patch("frappe.are_emails_muted", return_value=False),
            patch.object(frappe.db, "commit") as commit,
        ):
            ticket = make_ticket()

        commit.assert_not_called()
        queued = [
            row
            for row in frappe.get_all(
                "Email Queue",
                filters={
                    "reference_doctype": "HD Ticket",
                    "reference_name": ticket.name,
                },
                fields=["status", "message"],
            )
            if ACK_HEADER in (row.message or "")
        ]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].status, "Not Sent")
        self.assertEqual(
            message_from_string(queued[0].message)["Reply-To"],
            f"support+{ticket.name}@example.com",
        )

    def test_portal_reply_saves_the_stored_ticket_not_the_callers_copy(self):
        """run_doc_method builds the document from the request; the reply must not save it."""
        ticket = make_ticket()
        copy = frappe.get_doc(ticket.as_dict())
        copy.subject = "Changed by the caller"
        copy.create_communication_via_contact(message="Customer portal reply")
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, "subject"), ticket.subject
        )

    def test_portal_reply_refuses_an_unsaved_copy(self):
        """An unsaved copy skips the modified check; reloading it would insert a duplicate."""
        ticket = make_ticket()
        before = frappe.db.count("HD Ticket")
        copy = frappe.get_doc(ticket.as_dict())
        copy.set("__islocal", 1)
        with self.assertRaises(frappe.PermissionError):
            copy.create_communication_via_contact(message="Customer portal reply")
        self.assertEqual(frappe.db.count("HD Ticket"), before)

    def test_portal_reply_checks_permission_on_the_stored_ticket(self):
        """A copy naming the caller as raiser doesn't grant access to someone else's ticket."""
        owner = create_contact("Test C1", CONTACTS[0]).get("user")
        other = create_contact("Test C2", CONTACTS[1]).get("user")
        frappe.set_user(owner)
        ticket = make_ticket()
        frappe.set_user(other)
        try:
            copy = frappe.get_doc(ticket.as_dict())
            copy.raised_by = copy.owner = other
            copy.contact = None
            with self.assertRaises(frappe.PermissionError):
                copy.create_communication_via_contact(message="Not mine")
        finally:
            frappe.set_user("Administrator")

    def test_portal_reply_takes_no_new_ticket_argument(self):
        """new_ticket (no reopen, no reload) is for after_insert only, not callers."""
        ticket = make_ticket()
        with self.assertRaises(TypeError):
            ticket.create_communication_via_contact(message="x", new_ticket=True)

    def test_portal_reply_does_not_break_agent_reply_threading(self):
        """A portal reply sent no email, so replies after it must skip past it."""
        ticket = make_ticket()

        ticket.reply_via_agent(message="First reply", to="customer@test.com")
        first = get_latest_ticket_communication(ticket.name)

        # each of these is its own request in production; replying updates the ticket row
        ticket.reload()
        ticket.create_communication_via_contact(message="Customer portal reply")
        portal = get_latest_ticket_communication(ticket.name)
        self.assertFalse(portal.message_id, "portal replies store no id")

        ticket.reload()
        ticket.reply_via_agent(message="Second reply", to="customer@test.com")
        second = get_latest_ticket_communication(ticket.name)

        self.assertEqual(
            second.in_reply_to, first.name, "follows the last emailed reply"
        )

    def test_agent_replies_thread_on_a_ticket_created_by_email(self):
        """A ticket raised by email: the first reply answers the customer's mail,
        and later replies follow the reply before them."""
        ticket = make_ticket()
        customer_email = frappe.get_doc(
            {
                "doctype": "Communication",
                "communication_type": "Communication",
                "communication_medium": "Email",
                "sent_or_received": "Received",
                "reference_doctype": "HD Ticket",
                "reference_name": ticket.name,
                "subject": f"Re: {ticket.subject}",
                # frappe stores incoming ids without the angle brackets
                "message_id": "customer-mail-1@example.com",
                "content": "my printer is broken",
            }
        ).insert(ignore_permissions=True)

        ticket.reload()
        ticket.reply_via_agent(message="First reply", to="customer@test.com")
        first = get_latest_ticket_communication(ticket.name)

        ticket.reload()
        ticket.reply_via_agent(message="Second reply", to="customer@test.com")
        second = get_latest_ticket_communication(ticket.name)

        self.assertEqual(
            first.in_reply_to, customer_email.name, "first reply answers the customer"
        )
        self.assertEqual(
            second.in_reply_to, first.name, "second reply follows the first"
        )
        self.assertNotEqual(
            first.message_id, second.message_id, "ids must not be reused"
        )

    def test_reply_that_fails_to_send_stores_no_message_id(self):
        """The reply stays visible, but with no id it can never be replied to."""
        ticket = make_ticket()

        with patch("frappe.sendmail", side_effect=Exception("smtp is down")):
            with self.assertRaises(Exception):
                ticket.reply_via_agent(message="Never sent", to="customer@test.com")

        replies = sent_replies(ticket.name)
        self.assertEqual(len(replies), 1, "the attempt stays on the ticket")
        self.assertFalse(replies[0].message_id, "a reply nobody got has no id")

    def test_reply_stores_no_message_id_when_nothing_was_queued(self):
        """sendmail returns nothing when it queued nothing, which is not a send."""
        ticket = make_ticket()

        with patch("frappe.sendmail", return_value=None):
            ticket.reply_via_agent(message="Queued nothing", to="customer@test.com")

        self.assertFalse(get_latest_ticket_communication(ticket.name).message_id)

    def test_next_reply_threads_onto_the_last_one_that_sent(self):
        """The bug this guards: a reply that failed to send must not be answered,
        or the customer gets a reply pointing at an email they never received."""
        ticket = make_ticket()
        real_sendmail = frappe.sendmail

        ticket.reply_via_agent(message="First reply", to="customer@test.com")
        first = get_latest_ticket_communication(ticket.name)

        ticket.reload()
        with patch("frappe.sendmail", side_effect=Exception("smtp is down")):
            with self.assertRaises(Exception):
                ticket.reply_via_agent(
                    message="Second reply, never sent", to="customer@test.com"
                )

        ticket.reload()
        with patch("frappe.sendmail", side_effect=real_sendmail):
            ticket.reply_via_agent(message="Third reply", to="customer@test.com")
        third = get_latest_ticket_communication(ticket.name)

        self.assertTrue(first.message_id, "the first reply did send")
        self.assertEqual(
            third.in_reply_to, first.name, "skips the reply that never went out"
        )

    def test_reply_stores_no_message_id_when_email_is_off(self):
        """No email was sent, so there is no id the customer could ever reply to."""
        previous = frappe.db.get_single_value(
            "HD Settings", "enable_reply_email_via_agent"
        )
        frappe.db.set_single_value("HD Settings", "enable_reply_email_via_agent", 0)
        try:
            ticket = make_ticket()
            ticket.reply_via_agent(message="Not emailed")
            self.assertFalse(get_latest_ticket_communication(ticket.name).message_id)
        finally:
            # rollback is per test class, so restore or later tests inherit this
            frappe.db.set_single_value(
                "HD Settings", "enable_reply_email_via_agent", previous
            )

    def test_security_unauthorized_reply_via_agent(self):
        ticket = make_ticket()
        frappe.set_user(non_agent)

        with self.assertRaises(frappe.PermissionError):
            ticket.reply_via_agent(message="Test unauthorized reply")

        frappe.set_user("Administrator")

    def test_security_unauthorized_assign_agent(self):
        ticket = make_ticket()
        frappe.set_user(non_agent)

        with self.assertRaises(frappe.PermissionError):
            ticket.assign_agent(agent)

        frappe.set_user("Administrator")

    def test_security_info_disclosure_similar_tickets(self):
        from helpdesk.helpdesk.doctype.hd_ticket.api import get_recent_similar_tickets

        ticket = make_ticket()

        frappe.set_user(non_agent)

        with self.assertRaises(frappe.PermissionError):
            get_recent_similar_tickets(ticket.name)

        frappe.set_user("Administrator")
        # clean up any HD Customers left by customer-visibility tests
        for customer in CUSTOMERS:
            frappe.delete_doc("HD Customer", customer, force=True)
        # clean up contacts created by visibility tests
        for email in CONTACTS:
            for c in frappe.db.get_all(
                "Contact", filters={"email_id": email}, pluck="name"
            ):
                frappe.delete_doc("Contact", c, force=True)
            if frappe.db.exists("User", email):
                frappe.delete_doc("User", email, force=True)

    def test_ticket_priority(self):
        # if priority is set, ticket will have the applied priority
        ticket1 = make_ticket(priority="High")
        self.assertEqual(ticket1.priority, "High")

        # if ticket type is set, and ticket type has a priority, the ticket's priority will be the same as type's priority
        ticket_type = frappe.get_doc("HD Ticket Type", "Bug")
        ticket_type.priority = "High"
        ticket_type.save()
        ticket2 = make_ticket(ticket_type="Bug")
        self.assertEqual(ticket2.priority, "High")

        # if ticket type and priority is set, applied priority is given preference
        ticket3 = make_ticket(priority="Low", ticket_type="Bug")
        self.assertEqual(ticket3.priority, "Low")

        # if ticket type is set, and ticket type does not has a priority, the ticket's priority will be the same as applied sla's default priority
        sla_doc = frappe.get_doc("HD Service Level Agreement", DEFAULT_SLA)
        for p in sla_doc.priorities:
            if p.priority == "Low":
                p.default_priority = 1
            else:
                p.default_priority = 0
        sla_doc.save()

        ticket4 = make_ticket(ticket_type="Incident")  # type with no priority
        self.assertEqual(
            ticket4.priority, "Low"
        )  # applied SLA's default priority is assigned

        # ticket created without any type or priority should pick up priority from applied SLA's default
        ticket5 = make_ticket()
        self.assertEqual(ticket5.priority, "Low")

    # Test cases for agreement_status field which is computed based on response_by, resolution_by, first_responded_on, on_hold_since and resolution_date fields
    # In total there are 7 scenarios for agreement_status which are covered in the below test cases:
    def test_agreement_status_first_response_failed(self):
        # Case 1: No reply before response_by (T+30min) → Failed
        # At T+1h, response_by (T+30min) < now (T+1h) → first response failed
        # resolution_by (T+2h) > now (T+1h) → resolution not yet failed
        # is_failed = True → "Failed"
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, hours=1)):
            ticket.reload()
            ticket.save()
            self.assertEqual(ticket.agreement_status, "Failed")

    def test_agreement_status_resolution_failed(self):
        # Case 2: First response in time, resolution misses deadline → Failed
        #
        # Timeline (Urgent: response_by=T+30min, resolution_by=T+2h):
        #   T+10min  → Replied (Paused): first_responded_on set, on_hold_since=T+10min
        #   T+20min  → Open: off hold, hold_time=10min(600s),
        #              new resolution_by = T + 2h + 10min = T+2h10min
        #   T+2h15min → save: resolution_by (T+2h10min) < now (T+2h15min) → Failed
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, minutes=10)):
            ticket.reload()
            ticket.status = "Replied"
            ticket.save()

        with self.freeze_time(add_to_date(date, minutes=20)):
            ticket.reload()
            ticket.status = "Open"
            ticket.save()
            self.assertEqual(ticket.agreement_status, "Resolution Due")

        # Re-save past the extended resolution_by (T+2h10min) without changing status
        with self.freeze_time(add_to_date(date, hours=2, minutes=15)):
            ticket.reload()
            ticket.save()
            self.assertEqual(ticket.agreement_status, "Failed")

    def test_agreement_status_both_failed(self):
        # Case 3: No reply given, past both response_by (T+30min) and resolution_by (T+2h)
        # At T+3h: response_by < now AND resolution_by < now → is_failed = True → "Failed"
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, hours=3)):
            ticket.reload()
            ticket.save()
            self.assertEqual(ticket.agreement_status, "Failed")

    def test_agreement_status_resolution_due_on_hold(self):
        # Case 4: First response given, resolution due, ticket on hold → Paused
        # "Replied" is a Paused-category status — sets first_responded_on AND on_hold_since
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, minutes=10)):
            ticket.reload()
            ticket.status = "Replied"
            ticket.save()
            self.assertTrue(ticket.first_responded_on)
            self.assertTrue(ticket.on_hold_since)
            self.assertIsNone(ticket.resolution_date)
            self.assertEqual(ticket.agreement_status, "Paused")

    def test_agreement_status_first_response_due(self):
        # Case 5: Fresh ticket — no reply, not on hold → First Response Due
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")
            self.assertIsNone(ticket.first_responded_on)
            self.assertIsNone(ticket.on_hold_since)
            self.assertEqual(ticket.agreement_status, "First Response Due")

    def test_agreement_status_resolution_due(self):
        # Case 6: First response given, came off hold, resolution still pending → Resolution Due
        #
        # Timeline:
        #   T+10min → Replied (Paused): first_responded_on set, on_hold_since set
        #   T+20min → Open: off hold, hold_time=10min, resolution_by extended to T+2h10min
        #   At T+20min: first_responded_on set, on_hold_since=None,
        #               resolution_date=None, now < resolution_by → Resolution Due
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, minutes=10)):
            ticket.reload()
            ticket.status = "Replied"
            ticket.save()

        with self.freeze_time(add_to_date(date, minutes=20)):
            ticket.reload()
            ticket.status = "Open"
            ticket.save()
            self.assertTrue(ticket.first_responded_on)
            self.assertIsNone(ticket.on_hold_since)
            self.assertIsNone(ticket.resolution_date)
            self.assertEqual(ticket.agreement_status, "Resolution Due")

    def test_agreement_status_fulfilled(self):
        # Case 7: Resolved within both deadlines → Fulfilled
        # Resolved at T+10min: first_responded_on=T+10min < response_by=T+30min ✓
        # resolution_date=T+10min < resolution_by=T+2h ✓ → Fulfilled
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, minutes=10)):
            ticket.reload()
            ticket.status = "Resolved"
            ticket.save()
            self.assertEqual(ticket.agreement_status, "Fulfilled")

    def test_failed_by_response(self):
        # Urgent priority: response_by = T+30min
        # Agent replies at T+39min → 9 minutes late in business hours
        monday = get_current_week_monday(hours=0)
        date = add_to_date(monday, hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, minutes=39)):
            frappe.set_user(agent)
            ticket.reply_via_agent(message="Test reply after response by")
            ticket.reload()

            ticket.status = "Replied"
            ticket.save()
            ticket.reload()

            self.assertEqual(ticket.agreement_status, "Failed")

            # first_response_failed_by should be 9 minutes (in business hours seconds)
            self.assertEqual(ticket.first_response_failed_by, 9 * 60)

        # now check failed by just 2 minutes after the end time
        # what is the end time of monday?
        # end_time = 6 PM on Monday
        date2 = add_to_date(monday, hours=17)
        with self.freeze_time(add_to_date(date2, minutes=55)):
            ticket2 = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date2, hours=1, minutes=5)):
            frappe.set_user(agent)
            ticket2.reply_via_agent(message="Test reply after response by")
            ticket2.reload()

            ticket2.status = "Replied"
            ticket2.save()
            ticket2.reload()

            self.assertIsNone(ticket2.first_response_failed_by)

    def test_resolution_failed_by(self):
        # Urgent priority: resolution_by = T+2h
        # Ticket resolved at T+2h15min → 15 minutes late in business hours
        date = get_current_week_monday(hours=10)
        with self.freeze_time(date):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(date, minutes=135)):
            ticket.reload()
            ticket.status = "Resolved"
            ticket.save()
            ticket.reload()
            self.assertEqual(ticket.agreement_status, "Failed")
            # resolution_failed_by should be 15 minutes (in business hours seconds)
            self.assertEqual(ticket.resolution_failed_by, 15 * 60)

    def test_reply_via_agent_default_sender(self):
        """Without `from_email`, sender on the Communication is the session user."""
        ticket = make_ticket()

        frappe.set_user(agent)
        try:
            ticket.reply_via_agent(message="Reply with default sender")
        finally:
            frappe.set_user("Administrator")

        comm = frappe.get_last_doc(
            "Communication",
            filters={"reference_doctype": "HD Ticket", "reference_name": ticket.name},
        )
        self.assertEqual(comm.sender, agent)

    def test_reply_via_agent_with_from_email(self):
        """When `from_email` is passed, the Communication uses it as sender/email_account."""
        email_account = frappe.get_doc(
            {
                "doctype": "Email Account",
                "email_account_name": "Helpdesk From Email Test",
                "email_id": "from-mail@test.com",
                "domain": "example.com",
                "smtp_server": "smtp.example.com",
                "enable_outgoing": 1,
                "password": "password",
            }
        ).insert(ignore_if_duplicate=True, ignore_permissions=True)

        ticket = make_ticket()
        frappe.set_user(agent)
        try:
            ticket.reply_via_agent(
                message="Reply with switched from email",
                from_email={
                    "email_id": email_account.email_id,
                    "email_account": email_account.name,
                },
            )
        finally:
            frappe.set_user("Administrator")

        comm = frappe.get_last_doc(
            "Communication",
            filters={"reference_doctype": "HD Ticket", "reference_name": ticket.name},
        )
        self.assertEqual(comm.sender, email_account.email_id)
        self.assertEqual(comm.email_account, email_account.name)

    def test_reply_via_agent_with_invalid_from_email_account(self):
        """If `from_email.email_account` does not exist, reply_via_agent should throw."""
        ticket = make_ticket()

        frappe.set_user(agent)
        try:
            with self.assertRaises(frappe.ValidationError):
                ticket.reply_via_agent(
                    message="Reply with bad email account",
                    from_email={
                        "email_id": "invalid@test.com",
                        "email_account": "Invalid Email Account",
                    },
                )
        finally:
            frappe.set_user("Administrator")

    def test_bulk_reply(self):
        """
        bulk_reply on two tickets with two uploaded files should send a reply per
        ticket and attach the files to both the resulting communications and the
        tickets.
        """
        self.addCleanup(
            delete_files_added_since, set(frappe.get_all("File", pluck="name"))
        )
        frappe.set_user(agent)

        file1 = upload_test_file("outlook.png")
        file2 = upload_test_file("sendgrid.png")

        ticket1 = make_ticket(raised_by="customer1@test.com")
        ticket2 = make_ticket(raised_by="customer2@test.com")
        ticket_ids = [ticket1.name, ticket2.name]

        bulk_reply(
            ticket_ids=ticket_ids,
            message="Test Message",
            attachments=[file1, file2],
        )

        communications = frappe.get_all(
            "Communication",
            filters={
                "reference_doctype": "HD Ticket",
                "reference_name": ["in", ticket_ids],
                "sent_or_received": "Sent",
            },
            pluck="name",
        )
        self.assertEqual(len(communications), 2)  # one agent reply per ticket

        communication_attachments = frappe.db.count(
            "File",
            {
                "attached_to_doctype": "Communication",
                "attached_to_name": ["in", communications],
            },
        )
        ticket_attachments = frappe.db.count(
            "File",
            {
                "attached_to_doctype": "HD Ticket",
                "attached_to_name": ["in", ticket_ids],
            },
        )

        # Each ticket's communication carries both files, and each ticket carries
        # both files: 2 communications x 2 files and 2 tickets x 2 files.
        self.assertEqual(communication_attachments, 4)
        self.assertEqual(ticket_attachments, 4)

    def test_bulk_reply_writes_nothing_if_one_ticket_is_off_limits(self):
        """Everything is checked before anything is written, so a ticket the agent
        cannot reply to stops the batch instead of half completing it."""
        frappe.set_user(agent)
        allowed = make_ticket(raised_by="customer1@test.com")
        forbidden = make_ticket(raised_by="customer2@test.com")

        def deny_forbidden(*args, **kwargs):
            if kwargs.get("doc") == forbidden.name:
                raise frappe.PermissionError
            return True

        with patch("frappe.has_permission", side_effect=deny_forbidden):
            with self.assertRaises(frappe.PermissionError):
                bulk_reply(
                    ticket_ids=[allowed.name, forbidden.name], message="Test Message"
                )

        self.assertFalse(
            sent_replies(allowed.name), "no ticket may be replied to before all pass"
        )

    def test_bulk_reply_replies_once_per_duplicated_ticket(self):
        """Ids are deduped before anything is written, so a ticket listed twice gets
        one reply and one copy of each file."""
        frappe.set_user(agent)
        file1 = upload_test_file("outlook.png")
        ticket = make_ticket(raised_by="customer1@test.com")

        bulk_reply(
            ticket_ids=[ticket.name, ticket.name],
            message="Test Message",
            attachments=[file1],
        )

        self.assertEqual(len(sent_replies(ticket.name)), 1, "one reply, not two")
        self.assertEqual(
            frappe.db.count(
                "File",
                {"attached_to_doctype": "HD Ticket", "attached_to_name": ticket.name},
            ),
            1,
            "one copy of the file, not two",
        )

    def test_auto_close_respects_inactivity_cutoff_boundary(self):
        """`close_tickets_after_n_days` closes a ticket whose last communication is
        older than the inactivity cutoff and keeps one whose last communication
        falls within it. The cutoff is computed in the system timezone, so the
        boundary holds regardless of the database server's timezone."""
        days_threshold = 5
        eligible_status = "Replied"

        settings_fields = [
            "auto_close_tickets",
            "auto_close_status",
            "auto_close_after_days",
        ]
        previous_settings = {
            field: frappe.db.get_single_value("HD Settings", field)
            for field in settings_fields
        }
        frappe.db.set_single_value(
            "HD Settings",
            {
                "auto_close_tickets": 1,
                "auto_close_status": eligible_status,
                "auto_close_after_days": days_threshold,
            },
        )

        cutoff = add_to_date(now_datetime(), days=-days_threshold)
        just_past_cutoff = cutoff - timedelta(minutes=5)  # inactive -> should close
        within_cutoff = cutoff + timedelta(minutes=5)  # still active -> should stay

        stale_ticket = make_ticket()
        fresh_ticket = make_ticket()
        set_ticket_status_and_communication_date(
            stale_ticket.name, eligible_status, just_past_cutoff
        )
        set_ticket_status_and_communication_date(
            fresh_ticket.name, eligible_status, within_cutoff
        )

        try:
            close_tickets_after_n_days()

            self.assertEqual(
                frappe.db.get_value("HD Ticket", stale_ticket.name, "status"),
                "Closed",
                "Ticket inactive past the cutoff should be auto closed",
            )
            self.assertEqual(
                frappe.db.get_value("HD Ticket", fresh_ticket.name, "status"),
                eligible_status,
                "Ticket active within the cutoff should not be closed",
            )
        finally:
            frappe.db.set_single_value("HD Settings", previous_settings)

    def make_test_sla(self, name, condition, rank=0, priorities=None):
        """Create a conditional SLA and disable it once the test ends."""
        sla = make_sla(name, condition, rank=rank, priorities=priorities)
        self.addCleanup(frappe.db.set_value, SLA_DOCTYPE, sla.name, "enabled", 0)
        return sla

    def demote_default_sla(self):
        """Leave the site with no Default SLA, restored once the test ends."""
        self.addCleanup(set_default_sla, DEFAULT_SLA, 1)
        set_default_sla(DEFAULT_SLA, 0)

    def test_ticket_without_sla(self):
        """A priority that no SLA includes leaves every SLA field blank."""
        make_priority(UNINCLUDED_PRIORITY)

        ticket = make_ticket(priority=UNINCLUDED_PRIORITY)

        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.agreement_status)
        self.assertFalse(ticket.response_by)
        self.assertFalse(ticket.resolution_by)
        self.assertFalse(ticket.service_level_agreement_creation)

    def test_make_sla_updates_and_enables_an_existing_sla(self):
        """A rerun on the same site finds the SLA an earlier run left disabled:
        make_sla applies the requested fields to it and enables it again."""
        make_priority(UNINCLUDED_PRIORITY)
        condition = f"doc.priority == '{UNINCLUDED_PRIORITY}'"
        sla = self.make_test_sla(
            "Rerun SLA", "doc.priority == 'Low'", rank=10, priorities=["Low"]
        )
        frappe.db.set_value(SLA_DOCTYPE, sla.name, "enabled", 0)

        self.make_test_sla(
            "Rerun SLA", condition, rank=20, priorities=[UNINCLUDED_PRIORITY]
        )

        self.assertEqual(
            frappe.db.get_value(
                SLA_DOCTYPE,
                sla.name,
                ["enabled", "condition", "rank", "default_sla"],
                as_dict=True,
            ),
            {"enabled": 1, "condition": condition, "rank": 20, "default_sla": 0},
        )
        self.assertEqual(
            frappe.get_all(
                "HD Service Level Priority",
                filters={"parent": sla.name, "parenttype": SLA_DOCTYPE},
                pluck="priority",
            ),
            [UNINCLUDED_PRIORITY],
        )
        self.assertEqual(make_ticket(priority=UNINCLUDED_PRIORITY).sla, sla.name)

    def test_ticket_without_default_sla(self):
        """With no Default SLA on the site, an unmatched ticket gets no SLA."""
        self.demote_default_sla()

        # Medium is included everywhere but matched by no condition
        ticket = make_ticket(priority="Medium")

        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.response_by)

    def test_sla_skipped_when_it_does_not_include_priority(self):
        """A matching policy that lacks the priority is passed over, not the end of the walk."""
        condition = "doc.priority == 'High'"
        self.make_test_sla("Skipped SLA", condition, rank=10, priorities=["Low"])
        applied = self.make_test_sla(
            "Applied SLA", condition, rank=20, priorities=["High"]
        )

        ticket = make_ticket(priority="High")

        self.assertEqual(ticket.sla, applied.name)

    def test_sla_applied_when_condition_matches_later(self):
        """A blank ticket picks up a policy on the save that makes it match."""
        make_priority(UNINCLUDED_PRIORITY)
        ticket = make_ticket(priority=UNINCLUDED_PRIORITY)
        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.service_level_agreement_creation)

        sla = self.make_test_sla(
            "Late Match SLA",
            f"doc.priority == '{UNINCLUDED_PRIORITY}'",
            priorities=[UNINCLUDED_PRIORITY],
        )
        ticket.reload()
        ticket.save()

        self.assertEqual(ticket.sla, sla.name)
        self.assertTrue(ticket.response_by)
        self.assertTrue(ticket.service_level_agreement_creation)
        self.assertEqual(ticket.agreement_status, "First Response Due")

    def test_sla_clock_starts_at_attach_not_creation(self):
        """A late attach counts from the attach, not from when the ticket was raised."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=12)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority=UNINCLUDED_PRIORITY)

        sla = self.make_test_sla(
            "Attach Clock SLA",
            f"doc.priority == '{UNINCLUDED_PRIORITY}'",
            priorities=[UNINCLUDED_PRIORITY],
        )
        attached_at = add_to_date(raised_at, hours=2)
        with self.freeze_time(attached_at):
            ticket.reload()
            ticket.save()

        self.assertEqual(ticket.sla, sla.name)
        self.assertEqual(
            get_datetime(ticket.service_level_agreement_creation), attached_at
        )
        response_time, _ = get_priority_response_resolution_time(
            sla.name, UNINCLUDED_PRIORITY, add_to_time=False
        )
        self.assertEqual(
            ticket.response_by, add_to_date(attached_at, seconds=response_time)
        )

    def test_sla_targets_stable_across_repeated_saves(self):
        """Once attached, targets are anchored and must not slide on later saves."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=12)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority=UNINCLUDED_PRIORITY)

        self.make_test_sla(
            "Stable Clock SLA",
            f"doc.priority == '{UNINCLUDED_PRIORITY}'",
            priorities=[UNINCLUDED_PRIORITY],
        )
        with self.freeze_time(add_to_date(raised_at, hours=1)):
            ticket.reload()
            ticket.save()
        response_by, resolution_by = ticket.response_by, ticket.resolution_by

        with self.freeze_time(add_to_date(raised_at, hours=2)):
            ticket.reload()
            ticket.subject = "Saved again"
            ticket.save()

        self.assertEqual(ticket.response_by, response_by)
        self.assertEqual(ticket.resolution_by, resolution_by)

    def test_sla_removed_when_condition_stops_matching(self):
        """A ticket that stops matching every policy loses its SLA and its targets."""
        make_priority(UNINCLUDED_PRIORITY)
        ticket = make_ticket(priority="High")
        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)
        anchor = ticket.service_level_agreement_creation

        ticket.reload()
        ticket.priority = UNINCLUDED_PRIORITY  # matched by nothing
        ticket.save()

        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.response_by)
        self.assertFalse(ticket.resolution_by)
        self.assertFalse(ticket.agreement_status)
        # the clock keeps running, so flapping the condition buys no time
        self.assertEqual(ticket.service_level_agreement_creation, anchor)

    def test_no_detach_while_default_sla_enabled(self):
        """With a Default SLA on the site a ticket falls back to it rather than detaching."""
        ticket = make_ticket(priority="High")
        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)

        ticket.reload()
        ticket.priority = (
            "Medium"  # no condition matches, but the Default SLA includes it
        )
        ticket.save()

        self.assertEqual(ticket.sla, DEFAULT_SLA)
        self.assertTrue(ticket.response_by)

    def test_detach_keeps_breach_facts(self):
        """Detaching drops the promises a policy made, not the record of missing them."""
        # Urgent: response_by = T+30min, and the agent replies 9 minutes late
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=10)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="Urgent")

        with self.freeze_time(add_to_date(raised_at, minutes=39)):
            frappe.set_user(agent)
            ticket.reply_via_agent(message="Late reply")
            ticket.reload()
            ticket.status = "Replied"
            ticket.save()
        self.assertEqual(ticket.agreement_status, "Failed")

        ticket.reload()
        ticket.priority = UNINCLUDED_PRIORITY
        ticket.save()

        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.response_by)
        self.assertEqual(ticket.agreement_status, "Failed")
        self.assertEqual(ticket.first_response_failed_by, 9 * 60)
        self.assertTrue(ticket.first_response_time)

    def test_anchor_survives_detach_and_reattach(self):
        """A policy picked up again recomputes from the original clock start."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=12)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="High")
        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)

        with self.freeze_time(add_to_date(raised_at, hours=1)):
            ticket.reload()
            ticket.priority = UNINCLUDED_PRIORITY
            ticket.save()
        self.assertFalse(ticket.sla)

        with self.freeze_time(add_to_date(raised_at, hours=2)):
            ticket.reload()
            ticket.priority = "High"
            ticket.save()

        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)
        self.assertEqual(
            get_datetime(ticket.service_level_agreement_creation), raised_at
        )
        response_time, _ = get_priority_response_resolution_time(
            SLA_PRIORITY_NAME, "High", add_to_time=False
        )
        self.assertEqual(
            ticket.response_by, add_to_date(raised_at, seconds=response_time)
        )

    def test_sla_swap_keeps_original_clock_start(self):
        """Swapping policies recomputes targets from the original clock start."""
        raised_at = get_current_week_monday(hours=12)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="High")
        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)

        # Medium is matched by no other condition, so the swap target is unambiguous
        swapped_to = self.make_test_sla(
            "Swap Target SLA", "doc.priority == 'Medium'", priorities=["Medium"]
        )
        with self.freeze_time(add_to_date(raised_at, hours=1)):
            ticket.reload()
            ticket.priority = "Medium"
            ticket.save()

        self.assertEqual(ticket.sla, swapped_to.name)
        self.assertEqual(
            get_datetime(ticket.service_level_agreement_creation), raised_at
        )
        response_time, _ = get_priority_response_resolution_time(
            swapped_to.name, "Medium", add_to_time=False
        )
        self.assertEqual(
            ticket.response_by, add_to_date(raised_at, seconds=response_time)
        )

    def test_lower_rank_sla_wins(self):
        """Between two matching policies, the lower rank is applied."""
        condition = "doc.priority == 'Medium'"
        # created first, so winning on creation order would hide the rank
        self.make_test_sla("Rank Five SLA", condition, rank=5, priorities=["Medium"])
        winner = self.make_test_sla(
            "Rank One SLA", condition, rank=1, priorities=["Medium"]
        )

        ticket = make_ticket(priority="Medium")

        self.assertEqual(ticket.sla, winner.name)

    def test_unranked_sla_applied_after_ranked(self):
        """Rank 0 means unranked, so it loses even to a high rank number."""
        condition = "doc.priority == 'Medium'"
        self.make_test_sla("Unranked SLA", condition, rank=0, priorities=["Medium"])
        ranked = self.make_test_sla(
            "Ranked Last SLA", condition, rank=5, priorities=["Medium"]
        )

        ticket = make_ticket(priority="Medium")

        self.assertEqual(ticket.sla, ranked.name)

    def test_default_sla_applied_only_when_no_condition_matches(self):
        """The Default SLA is considered last, even when it carries the best rank."""
        frappe.db.set_value(SLA_DOCTYPE, DEFAULT_SLA, "rank", 1)
        self.addCleanup(frappe.db.set_value, SLA_DOCTYPE, DEFAULT_SLA, "rank", 0)
        matched = self.make_test_sla(
            "Worst Rank SLA", "doc.priority == 'Medium'", rank=99, priorities=["Medium"]
        )

        self.assertEqual(make_ticket(priority="Medium").sla, matched.name)

        frappe.db.set_value(SLA_DOCTYPE, matched.name, "enabled", 0)
        unmatched = make_ticket(subject="Nothing matches", priority="Medium")
        self.assertEqual(unmatched.sla, DEFAULT_SLA)

    def test_ticket_without_sla_uses_settings_default_status(self):
        """A blank ticket takes its status from HD Settings, not an arbitrary policy."""
        make_priority(UNINCLUDED_PRIORITY)
        # rollback is per test class, so a leftover Open status would break
        # the "last status in its category" guard in the status tests
        sla_only_status = make_status(name="SLA Only Status")
        self.addCleanup(
            frappe.delete_doc, "HD Ticket Status", sla_only_status.name, force=True
        )
        status_field = "default_ticket_status"
        frappe.db.set_value(
            SLA_DOCTYPE, SLA_PRIORITY_NAME, status_field, sla_only_status.name
        )
        self.addCleanup(
            frappe.db.set_value, SLA_DOCTYPE, SLA_PRIORITY_NAME, status_field, None
        )

        ticket = make_ticket(priority=UNINCLUDED_PRIORITY)

        self.assertFalse(ticket.sla)
        self.assertEqual(
            ticket.status,
            frappe.db.get_single_value("HD Settings", "default_ticket_status"),
        )

    def test_resolution_date_set_without_sla(self):
        """Resolving a blank ticket stamps resolution_date; the durations stay blank."""
        make_priority(UNINCLUDED_PRIORITY)
        ticket = make_ticket(priority=UNINCLUDED_PRIORITY)
        self.assertFalse(ticket.sla)

        ticket.reload()
        ticket.status = "Resolved"
        ticket.save()

        self.assertTrue(ticket.resolution_date)
        self.assertFalse(ticket.resolution_time)

    def test_reopening_a_detached_ticket_clears_resolution_time(self):
        """Reopening must not leave a resolution duration behind with no resolution date."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=12)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="High")

        with self.freeze_time(add_to_date(raised_at, hours=1)):
            ticket.reload()
            ticket.status = "Resolved"
            ticket.save()
        self.assertTrue(ticket.resolution_time)

        ticket.reload()
        ticket.priority = UNINCLUDED_PRIORITY  # detaches, so no SLA runs on the reopen
        ticket.status = "Open"
        ticket.save()

        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.resolution_date)
        self.assertFalse(ticket.resolution_time)

    def test_detached_time_is_not_billed_as_hold_time(self):
        """Detaching while paused must not credit the detached window as hold."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=10)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="High")

        with self.freeze_time(add_to_date(raised_at, minutes=10)):
            ticket.reload()
            ticket.status = "Replied"  # pauses the clock
            ticket.save()
        self.assertTrue(ticket.on_hold_since)

        # un-pause and detach on the same save, so set_hold_time never runs
        with self.freeze_time(add_to_date(raised_at, minutes=20)):
            ticket.reload()
            ticket.priority = UNINCLUDED_PRIORITY
            ticket.status = "Open"
            ticket.save()
        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.on_hold_since)

        # an hour later it matches again; the detached hour must not count as hold
        with self.freeze_time(add_to_date(raised_at, minutes=80)):
            ticket.reload()
            ticket.priority = "High"
            ticket.status = "Replied"
            ticket.save()

        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)
        self.assertFalse(ticket.total_hold_time)

    def test_detaching_while_paused_keeps_the_pause_anchor(self):
        """A ticket that stays paused across a detach must keep its hold credit."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=10)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="High")
        resolution_by = ticket.resolution_by

        with self.freeze_time(add_to_date(raised_at, minutes=10)):
            ticket.reload()
            ticket.status = "Replied"  # pauses the clock
            ticket.save()

        # detach without touching status, so the ticket is still paused
        with self.freeze_time(add_to_date(raised_at, minutes=20)):
            ticket.reload()
            ticket.priority = UNINCLUDED_PRIORITY
            ticket.save()
        self.assertFalse(ticket.sla)
        self.assertTrue(ticket.on_hold_since)

        with self.freeze_time(add_to_date(raised_at, minutes=30)):
            ticket.reload()
            ticket.priority = "High"
            ticket.save()
        self.assertEqual(ticket.agreement_status, "Paused")

        # un-pausing bills the whole pause, so the deadline moves out by it
        with self.freeze_time(add_to_date(raised_at, minutes=40)):
            ticket.reload()
            ticket.status = "Open"
            ticket.save()

        self.assertEqual(ticket.total_hold_time, 30 * 60)
        self.assertEqual(
            get_datetime(ticket.resolution_by),
            add_to_date(get_datetime(resolution_by), minutes=30),
        )

    def test_unpausing_while_detached_drops_the_pause_anchor(self):
        """A detached ticket has no SLA to finalise its hold, so leaving Paused
        must drop the anchor rather than bank the gap as hold time."""
        make_priority(UNINCLUDED_PRIORITY)
        raised_at = get_current_week_monday(hours=10)
        with self.freeze_time(raised_at):
            ticket = make_ticket(priority="High")

        with self.freeze_time(add_to_date(raised_at, minutes=10)):
            ticket.reload()
            ticket.status = "Replied"  # pauses the clock
            ticket.save()

        # detach while still paused, so the anchor is deliberately kept
        with self.freeze_time(add_to_date(raised_at, minutes=20)):
            ticket.reload()
            ticket.priority = UNINCLUDED_PRIORITY
            ticket.save()
        self.assertTrue(ticket.on_hold_since)

        # un-pause with no SLA attached: nothing can finalise the hold
        with self.freeze_time(add_to_date(raised_at, minutes=30)):
            ticket.reload()
            ticket.status = "Open"
            ticket.save()
        self.assertFalse(ticket.sla)
        self.assertFalse(ticket.on_hold_since)

        # re-attaching must not treat the open, detached window as hold
        with self.freeze_time(add_to_date(raised_at, minutes=90)):
            ticket.reload()
            ticket.priority = "High"
            ticket.status = "Replied"
            ticket.save()

        self.assertEqual(ticket.sla, SLA_PRIORITY_NAME)
        self.assertFalse(ticket.total_hold_time)

    def test_permission_check_answers_for_passed_user_not_session(self):
        """A check made on behalf of another user must use that user's teams.

        Session is an agent on the ticket's team, the checked user is not, so a
        session-bound lookup would wrongly grant access.
        """
        make_team("Team A", members=[agent])
        make_team("Team B", members=[agent2])
        frappe.db.set_single_value("HD Settings", "restrict_tickets_by_agent_group", 1)
        self.addCleanup(
            frappe.db.set_single_value,
            "HD Settings",
            "restrict_tickets_by_agent_group",
            0,
        )

        ticket = make_ticket(agent_group="Team B", raised_by=non_agent)

        frappe.set_user(agent2)
        self.assertTrue(has_permission(ticket, user=agent2))
        self.assertFalse(has_permission(ticket, user=agent))
        self.assertNotIn("Team B", permission_query(agent))

    def test_agent_checks_answer_for_passed_user_under_administrator(self):
        """Run in an Administrator session, the checks answer for the user
        passed in, not for Administrator."""
        frappe.set_user("Administrator")
        ticket = make_ticket(raised_by=agent)

        self.assertFalse(is_agent(non_agent))
        self.assertTrue(is_agent(agent2))
        self.assertFalse(has_permission(ticket, user=non_agent))
        self.assertTrue(has_permission(ticket, user=agent2))
        self.assertIn(frappe.db.escape(non_agent), permission_query(non_agent))

    def test_only_managers_can_delete_a_ticket(self):
        manager = make_agent("ticket_manager@test.com", first_name="Ticket Manager")
        frappe.get_doc("User", manager).add_roles("Agent Manager")
        ticket = make_ticket(raised_by=non_agent)

        frappe.set_user(agent)
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc("HD Ticket", ticket.name)

        frappe.set_user(manager)
        frappe.delete_doc("HD Ticket", ticket.name)
        self.assertFalse(frappe.db.exists("HD Ticket", ticket.name))
        frappe.set_user("Administrator")

    def test_agent_creates_ticket_for_requester(self):
        frappe.set_user(agent)
        ticket = new(
            {
                "subject": "For someone else",
                "description": "x",
                "raised_by": "requester@example.com",
            }
        )
        frappe.set_user("Administrator")
        self.assertEqual(ticket.raised_by, "requester@example.com")
        self.assertEqual(ticket.owner, agent)

    def test_agent_creates_ticket_without_requester(self):
        frappe.set_user(agent)
        ticket = new({"subject": "For myself", "description": "x", "raised_by": ""})
        frappe.set_user("Administrator")
        self.assertEqual(ticket.raised_by, agent)

    def test_non_agent_cannot_raise_ticket_for_someone_else(self):
        user_contact = create_contact("Test C1", CONTACTS[0])
        frappe.set_user(user_contact.get("user"))
        ticket = new(
            {
                "subject": "Spoof",
                "description": "x",
                "raised_by": "requester@example.com",
            }
        )
        frappe.set_user("Administrator")
        self.assertEqual(ticket.raised_by, user_contact.get("user"))

    def test_agent_set_requester_with_contact_becomes_ticket_contact(self):
        email = "agent_set_requester@example.com"
        contact = create_contact("Agent Set Requester", email, user=False)["contact"]
        frappe.set_user(agent)
        ticket = new(
            {"subject": "For a contact", "description": "x", "raised_by": email}
        )
        frappe.set_user("Administrator")
        self.assertEqual(ticket.contact, contact)

    def test_agent_set_requester_is_stored_as_one_bare_address(self):
        email = "requester@example.com"
        typed_to_stored = {
            email: email,
            "  requester@example.com  ": email,
            "Requester.Mixed@Example.COM": "Requester.Mixed@Example.COM",
            "Jane Requester <requester@example.com>": email,
            '"Requester, Jane" <requester@example.com>': email,
        }
        frappe.set_user(agent)
        for typed, stored in typed_to_stored.items():
            with self.subTest(typed=typed):
                ticket = new(
                    {"subject": "Shape", "description": "x", "raised_by": typed}
                )
                self.assertEqual(ticket.raised_by, stored)

    def test_agent_set_requester_keeps_case_and_still_finds_contact(self):
        contact = create_contact(
            "Mixed Case Requester", "mixed_case_requester@example.com", user=False
        )["contact"]
        frappe.set_user(agent)
        ticket = new(
            {
                "subject": "Mixed case",
                "description": "x",
                "raised_by": "Mixed <Mixed_Case_Requester@Example.com>",
            }
        )
        frappe.set_user("Administrator")
        self.assertEqual(ticket.raised_by, "Mixed_Case_Requester@Example.com")
        self.assertEqual(ticket.contact, contact)

    def test_agent_set_requester_refuses_lists_and_invalid_addresses(self):
        refused = (
            "a@example.com, b@example.com",
            "a@example.com; b@example.com",
            "a@example.com b@example.com",
            "a@example.com <b@example.com>",
            ["a@example.com"],
            "not-an-address",
            "Jane <>",
            "x" * 700 + "@example.com",
        )
        frappe.set_user(agent)
        for typed in refused:
            with self.subTest(typed=typed):
                with self.assertRaises(frappe.ValidationError):
                    new({"subject": "Refused", "description": "x", "raised_by": typed})

    def tearDown(self):
        frappe.set_user("Administrator")
        remove_holidays()
        frappe.db.set_single_value("HD Settings", "default_ticket_status", "Open")
        frappe.delete_doc("HD Ticket Status", "New", force=True)


def attached_to(file_name: str) -> tuple:
    """The (doctype, name) a File is attached to, as stored."""
    return tuple(
        frappe.db.get_value(
            "File", file_name, ["attached_to_doctype", "attached_to_name"]
        )
    )


class TestTicketFileAccess(FrappeTestCase):
    """Ticket flows that take a File name or URL from the caller."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make_agent(agent, first_name="Agent")
        cls.customer = create_contact("Test C1", CONTACTS[0]).get("user")

    def tearDown(self):
        frappe.set_user("Administrator")

    def has_copy(self, file_url: str, doctype: str, name: str) -> bool:
        return bool(
            frappe.db.exists(
                "File",
                {
                    "file_url": file_url,
                    "attached_to_doctype": doctype,
                    "attached_to_name": name,
                },
            )
        )

    def test_portal_reply_moves_own_upload(self):
        frappe.set_user(self.customer)
        ticket = make_ticket()
        upload = make_private_file(self.customer)

        ticket.create_communication_via_contact(
            message="With a file", attachments=[{"name": upload.name}]
        )

        reply = get_latest_ticket_communication(ticket.name)
        self.assertEqual(attached_to(upload.name), ("Communication", reply.name))
        self.assertTrue(self.has_copy(upload.file_url, "HD Ticket", ticket.name))

    def test_portal_reply_refuses_files_it_cannot_move(self):
        """Only the caller's own Files, unattached or on this ticket, can move."""
        frappe.set_user(self.customer)
        ticket = make_ticket()
        other_ticket = make_ticket()
        foreign = make_private_file(agent)
        elsewhere = make_private_file(
            self.customer,
            attached_to_doctype="HD Ticket",
            attached_to_name=other_ticket.name,
        )
        replies = frappe.db.count(
            "Communication",
            {"reference_doctype": "HD Ticket", "reference_name": ticket.name},
        )

        for file in (foreign, elsewhere):
            with self.subTest(file.owner):
                before = attached_to(file.name)
                with self.assertRaises(frappe.PermissionError):
                    ticket.create_communication_via_contact(
                        message="Not mine", attachments=[{"name": file.name}]
                    )
                self.assertEqual(attached_to(file.name), before)

        self.assertEqual(
            frappe.db.count(
                "Communication",
                {"reference_doctype": "HD Ticket", "reference_name": ticket.name},
            ),
            replies,
            "nothing is written before the check",
        )

    def test_portal_reply_refuses_malformed_attachments(self):
        frappe.set_user(self.customer)
        ticket = make_ticket()
        replies = frappe.db.count(
            "Communication",
            {"reference_doctype": "HD Ticket", "reference_name": ticket.name},
        )

        for attachments in (["a-file-name"], [{"file_url": "/files/x.png"}], [None]):
            with self.subTest(attachments), self.assertRaises(frappe.PermissionError):
                ticket.create_communication_via_contact(
                    message="Malformed", attachments=attachments
                )

        self.assertEqual(
            frappe.db.count(
                "Communication",
                {"reference_doctype": "HD Ticket", "reference_name": ticket.name},
            ),
            replies,
            "nothing is written before the check",
        )

    def test_file_move_check_refuses_anything_but_a_name(self):
        """frappe.db.get_value reads a dict as filters, which would match a File."""
        frappe.set_user(self.customer)
        ticket = make_ticket()
        make_private_file(self.customer)
        for name in ({"owner": self.customer}, None, 1):
            with self.subTest(name), self.assertRaises(frappe.PermissionError):
                ticket.check_files_can_move_here([name])

    def test_reply_mail_to_agents_embeds_nothing(self):
        """The portal reply goes into the agents' mail as written."""
        foreign = make_private_file(agent)
        ticket = make_ticket()
        ticket.assign_agent(agent)
        with patch("frappe.sendmail") as sendmail:
            ticket.send_reply_email_to_agent(f'<p>embed="{foreign.file_url}"</p>')
        self.assertIsNone(EMBED_PATTERN.search(sendmail.call_args.kwargs["message"]))

    def test_new_ticket_moves_own_uploads(self):
        frappe.set_user(self.customer)
        upload = make_private_file(self.customer)
        inline = make_private_file(self.customer, file_name="inline.png")

        ticket = new(
            {
                "subject": "With files",
                "description": f'<p>See</p><img src="{inline.file_url}">',
            },
            attachments=[{"name": upload.name}],
        )

        message = get_latest_ticket_communication(ticket.name)
        self.assertEqual(attached_to(upload.name), ("Communication", message.name))
        self.assertTrue(self.has_copy(upload.file_url, "HD Ticket", ticket.name))
        self.assertEqual(attached_to(inline.name), ("HD Ticket", ticket.name))

    def test_new_ticket_refuses_someone_elses_upload(self):
        foreign = make_private_file(agent)
        frappe.set_user(self.customer)
        with self.assertRaises(frappe.PermissionError):
            new(
                {"subject": "Not mine", "description": "x"},
                attachments=[{"name": foreign.name}],
            )
        self.assertEqual(attached_to(foreign.name), (None, None))

    def test_agent_reply_and_comment_attach_own_uploads(self):
        ticket = make_ticket()
        frappe.set_user(agent)
        # the reply and comment editors upload against the ticket
        on_ticket = {
            "attached_to_doctype": "HD Ticket",
            "attached_to_name": ticket.name,
        }
        for_reply = make_private_file(agent, **on_ticket)
        for_comment = make_private_file(agent, **on_ticket)

        ticket.reply_via_agent(message="See attached", attachments=[for_reply.name])
        reply = get_latest_ticket_communication(ticket.name)
        self.assertTrue(self.has_copy(for_reply.file_url, "Communication", reply.name))

        ticket.new_comment(
            content="Internal", attachments=[{"file_url": for_comment.file_url}]
        )
        comment = frappe.get_all(
            "HD Ticket Comment", {"reference_ticket": ticket.name}, pluck="name"
        )[0]
        self.assertTrue(
            self.has_copy(for_comment.file_url, "HD Ticket Comment", comment)
        )

    def test_merge_copies_a_customers_attachments(self):
        frappe.set_user(self.customer)
        source = make_ticket(description="Source")
        upload = make_private_file(self.customer)
        source.create_communication_via_contact(
            message="With a file", attachments=[{"name": upload.name}]
        )
        frappe.set_user("Administrator")
        target = make_ticket(description="Target")

        frappe.set_user(agent)
        merge_ticket(source=source.name, target=target.name)

        self.assertTrue(self.has_copy(upload.file_url, "HD Ticket", target.name))


MERGE_FLAG = "test_merge_flag"


class TestMergeKeepsCustomFlags(FrappeTestCase):
    """A custom Check field set on a merged ticket stays set on its target."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Adding a column is DDL, which commits: do it once for the class.
        create_custom_field(
            "HD Ticket",
            {"fieldname": MERGE_FLAG, "label": "Test Merge Flag", "fieldtype": "Check"},
        )

    @classmethod
    def tearDownClass(cls):
        frappe.db.rollback()
        frappe.delete_doc("Custom Field", f"HD Ticket-{MERGE_FLAG}", force=True)
        frappe.db.commit()
        super().tearDownClass()

    def test_merge_sets_flag_from_source(self):
        source = make_ticket(description="Flagged source", **{MERGE_FLAG: 1})
        target = make_ticket(description="Unflagged target")

        merge_ticket(source=source.name, target=target.name)

        self.assertEqual(frappe.db.get_value("HD Ticket", target.name, MERGE_FLAG), 1)

    def test_merge_never_clears_flag_on_target(self):
        source = make_ticket(description="Unflagged source")
        target = make_ticket(description="Flagged target", **{MERGE_FLAG: 1})

        merge_ticket(source=source.name, target=target.name)

        self.assertEqual(frappe.db.get_value("HD Ticket", target.name, MERGE_FLAG), 1)

    def test_a_refused_merge_sets_no_flag(self):
        source = make_ticket(description="Flagged source", **{MERGE_FLAG: 1})
        merged = make_ticket(description="Merged target")
        merge_ticket(source=merged.name, target=make_ticket().name)

        with self.assertRaises(frappe.ValidationError):
            merge_ticket(source=source.name, target=merged.name)

        self.assertFalse(frappe.db.get_value("HD Ticket", merged.name, MERGE_FLAG))


class TestMergeAndSplitNeedWriteOnTheTickets(FrappeTestCase):
    """With tickets restricted to teams, an agent merges and splits only
    tickets they may change."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # an earlier class's rolled-back teams can leave their rules cached
        clear_doctype_map("Assignment Rule", "HD Ticket")

    def setUp(self):
        frappe.set_user("Administrator")
        self.member = make_agent("merge_rights_member@example.com")
        self.outsider = make_agent("merge_rights_outsider@example.com")
        make_team("Merge Rights In", members=[self.member])
        make_team("Merge Rights Out", members=[self.outsider])
        frappe.db.set_single_value("HD Settings", "restrict_tickets_by_agent_group", 1)
        self.addCleanup(
            frappe.db.set_single_value,
            "HD Settings",
            "restrict_tickets_by_agent_group",
            0,
        )
        requester = create_user("merge_rights_requester@example.com").name
        self.theirs = make_ticket(agent_group="Merge Rights In", raised_by=requester)
        self.other = make_ticket(agent_group="Merge Rights In", raised_by=requester)
        self.own = make_ticket(agent_group="Merge Rights Out", raised_by=requester)
        self.theirs, self.other, self.own = (
            t.name for t in (self.theirs, self.other, self.own)
        )

    @classmethod
    def tearDownClass(cls):
        # sending the merge or split notice commits, so a rollback alone would leave this on
        frappe.db.rollback()
        frappe.db.set_single_value("HD Settings", "restrict_tickets_by_agent_group", 0)
        frappe.db.commit()
        super().tearDownClass()

    def tearDown(self):
        frappe.set_user("Administrator")

    def first_communication(self, ticket: str) -> str:
        return frappe.get_all(
            "Communication",
            filters={"reference_doctype": "HD Ticket", "reference_name": ticket},
            pluck="name",
        )[0]

    def test_outsider_cannot_merge_from_or_into_a_ticket(self):
        frappe.set_user(self.outsider)
        for source, target in ((self.theirs, self.own), (self.own, self.theirs)):
            with self.subTest(source=source, target=target):
                with self.assertRaises(frappe.PermissionError):
                    merge_ticket(source=source, target=target)
        frappe.set_user("Administrator")
        for ticket in (self.theirs, self.own):
            self.assertFalse(frappe.db.get_value("HD Ticket", ticket, "is_merged"))

    def test_member_merges(self):
        frappe.set_user(self.member)
        merge_ticket(source=self.theirs, target=self.other)
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.theirs, "merged_with"), self.other
        )

    def test_outsider_cannot_split(self):
        communication = self.first_communication(self.theirs)
        frappe.set_user(self.outsider)
        with self.assertRaises(frappe.PermissionError):
            split_ticket(subject="Split", communication_id=communication)
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("Communication", communication, "reference_name"),
            self.theirs,
        )

    def test_member_splits(self):
        communication = self.first_communication(self.theirs)
        frappe.set_user(self.member)
        split = split_ticket(subject="Split", communication_id=communication)
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("HD Ticket", split, "ticket_split_from"), self.theirs
        )

    def test_split_needs_a_ticket_communication(self):
        todo = frappe.get_doc({"doctype": "ToDo", "description": "x"}).insert(
            ignore_permissions=True
        )
        elsewhere = frappe.get_doc(
            {
                "doctype": "Communication",
                "communication_type": "Communication",
                "subject": "Not on a ticket",
                "content": "x",
                "reference_doctype": "ToDo",
                "reference_name": todo.name,
            }
        ).insert(ignore_permissions=True)
        frappe.set_user(self.member)
        for name in (elsewhere.name, "no-such-communication"):
            with self.subTest(name=name):
                with self.assertRaises(frappe.PermissionError):
                    split_ticket(subject="Split", communication_id=name)


SPLIT_KEY = "test_split_key"


class TestSplitClearsNoCopyFields(FrappeTestCase):
    """A split ticket starts without the source's no_copy values."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Adding a column is DDL, which commits: do it once for the class.
        create_custom_field(
            "HD Ticket",
            {
                "fieldname": SPLIT_KEY,
                "label": "Test Split Key",
                "fieldtype": "Data",
                "unique": 1,
                "no_copy": 1,
            },
        )

    @classmethod
    def tearDownClass(cls):
        frappe.db.rollback()
        frappe.delete_doc("Custom Field", f"HD Ticket-{SPLIT_KEY}", force=True)
        frappe.db.commit()
        super().tearDownClass()

    def test_split_of_a_ticket_with_a_unique_no_copy_value(self):
        ticket = make_ticket(description="Keyed source", **{SPLIT_KEY: "key-1"})
        communication = frappe.get_all(
            "Communication",
            filters={"reference_doctype": "HD Ticket", "reference_name": ticket.name},
            pluck="name",
        )[0]

        split = split_ticket(subject="Split", communication_id=communication)

        self.assertFalse(frappe.db.get_value("HD Ticket", split, SPLIT_KEY))
        self.assertEqual(
            frappe.db.get_value("HD Ticket", ticket.name, SPLIT_KEY), "key-1"
        )


class TestTicketDeleteRights(FrappeTestCase):
    """Only Agent Managers, System Managers and Administrator delete tickets,
    whatever the DocPerms or Custom DocPerms grant the Agent role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # an earlier class's rolled-back teams can leave their rules cached
        clear_doctype_map("Assignment Rule", "HD Ticket")

    def setUp(self):
        frappe.set_user("Administrator")
        self.agent = make_agent("delete_rights_agent@example.com")
        self.manager = make_agent_manager("delete_rights_manager@example.com")
        self.system_manager = make_agent("delete_rights_sysman@example.com")
        frappe.get_doc("User", self.system_manager).add_roles("System Manager")
        self.requester = create_user("delete_rights_requester@example.com").name
        self.ticket = make_ticket(raised_by=self.requester).name

    def tearDown(self):
        frappe.set_user("Administrator")

    def assertAgentCannotDelete(self):
        with self.assertRaises(frappe.PermissionError):
            delete_doc_as(self.agent, "HD Ticket", self.ticket)
        self.assertTrue(frappe.db.exists("HD Ticket", self.ticket))

        frappe.set_user(self.agent)
        try:
            with self.assertRaises(frappe.PermissionError):
                frappe.delete_doc("HD Ticket", self.ticket)
        finally:
            frappe.set_user("Administrator")
        self.assertTrue(frappe.db.exists("HD Ticket", self.ticket))

        undeleted = delete_items_as(self.agent, "HD Ticket", [self.ticket])
        self.assertEqual(undeleted, [self.ticket])
        self.assertTrue(frappe.db.exists("HD Ticket", self.ticket))

    def test_agent_cannot_delete_ticket(self):
        self.assertAgentCannotDelete()

    def test_agent_cannot_delete_ticket_when_custom_perms_allow_it(self):
        with custom_docperm("HD Ticket", "Agent", delete=1):
            self.assertTrue(
                frappe.has_permission("HD Ticket", "delete", user=self.agent)
            )
            self.assertAgentCannotDelete()

    def test_share_does_not_grant_delete(self):
        frappe.share.add_docshare(
            "HD Ticket",
            self.ticket,
            self.agent,
            read=1,
            write=1,
            share=1,
            flags={"ignore_share_permission": True},
        )
        with custom_docperm("HD Ticket", "Agent", delete=1):
            self.assertAgentCannotDelete()

    def test_managers_can_delete_tickets(self):
        for user in (self.manager, self.system_manager, "Administrator"):
            with self.subTest(user=user):
                ticket = make_ticket(raised_by=self.requester).name
                delete_doc_as(user, "HD Ticket", ticket)
                self.assertFalse(frappe.db.exists("HD Ticket", ticket))

        ticket = make_ticket(raised_by=self.requester).name
        self.assertFalse(delete_items_as(self.manager, "HD Ticket", [ticket]))
        self.assertFalse(frappe.db.exists("HD Ticket", ticket))

    def test_deleted_newest_ticket_number_is_not_reused(self):
        deleted = make_ticket(raised_by=self.requester).name
        delete_doc_as("Administrator", "HD Ticket", deleted)

        ticket = make_ticket(raised_by=self.requester).name
        self.assertGreater(int(ticket), int(deleted))

        # Outside tests, the deleted ticket's link clean-up runs after commit
        # (issue 381).
        todo, comment = add_ticket_todo_and_comment(ticket)
        delete_dynamic_links("HD Ticket", deleted)
        self.assertTrue(frappe.db.exists("ToDo", todo))
        self.assertTrue(frappe.db.exists("Comment", comment))

    def delete_numbered_ticket(self, name: str):
        """Import a ticket named `name`, as an admin's data import can, and
        delete it."""
        with patch.dict(frappe.flags, {"in_import": True}):
            ticket = make_ticket(raised_by=self.requester, name=name)
        self.assertEqual(ticket.name, name)
        delete_doc_as("Administrator", "HD Ticket", name)
        self.assertFalse(frappe.db.exists("HD Ticket", name))

    def test_deleting_a_number_the_series_cannot_hold_keeps_the_series(self):
        """The series counter is a signed 32-bit int."""
        self.addCleanup(set_ticket_series_current, get_ticket_series_current())
        current = get_ticket_series_current()
        for name in ("2147483648", "9999999999", "99999999999"):
            with self.subTest(name=name):
                self.delete_numbered_ticket(name)
                self.assertEqual(get_ticket_series_current(), current)

        self.delete_numbered_ticket("2147483647")
        self.assertEqual(get_ticket_series_current(), 2147483647)

    def test_requester_and_owner_cannot_delete(self):
        owner = create_user("delete_rights_owner@example.com").name
        frappe.db.set_value("HD Ticket", self.ticket, "owner", owner)
        ticket = frappe.get_doc("HD Ticket", self.ticket)

        for user in (self.requester, owner):
            with self.subTest(user=user):
                self.assertTrue(has_permission(ticket, user=user, ptype="read"))
                self.assertFalse(has_permission(ticket, user=user, ptype="delete"))

    def test_other_checks_are_unchanged(self):
        ticket = frappe.get_doc("HD Ticket", self.ticket)
        self.assertTrue(has_permission(ticket, user=self.agent))
        for ptype in ("read", "write", "create", "share"):
            with self.subTest(ptype=ptype):
                self.assertTrue(has_permission(ticket, user=self.agent, ptype=ptype))
        self.assertTrue(has_permission(ticket, user=self.manager, ptype="delete"))


READER_ROLE = "Test Ticket Reader"
WRITE_RIGHTS = ("write", "create", "delete", "share", "email", "print", "export")


class TestTicketReaders(FrappeTestCase):
    """A role HD Settings lists as a ticket reader role reads every ticket an
    agent would, and does nothing else with one."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.reader = "ticket_reader@example.com"
        self.requester = create_user("ticket_reader_requester@example.com").name
        self.agent = make_agent("ticket_reader_agent@example.com")
        self.ticket = make_ticket(raised_by=self.requester)
        add_comment(self.ticket.name, "Internal note")

    def tearDown(self):
        frappe.set_user("Administrator")

    def readers(self, **kwargs):
        return ticket_reader_role(READER_ROLE, users=[self.reader], **kwargs)

    def test_reader_reads_any_ticket(self):
        with self.readers():
            self.assertTrue(is_ticket_reader(self.reader))
            for ptype in ("read", "select"):
                self.assertTrue(
                    frappe.has_permission(
                        "HD Ticket", ptype, doc=self.ticket.name, user=self.reader
                    ),
                    ptype,
                )
            self.assertIsNone(permission_query(self.reader), "agents' visibility")
            frappe.set_user(self.reader)
            self.assertIn(self.ticket.name, frappe.get_list("HD Ticket", pluck="name"))

    def test_role_reads_nothing_unless_listed(self):
        with self.readers(listed=False):
            self.assertFalse(is_ticket_reader(self.reader))
            self.assertFalse(
                frappe.has_permission(
                    "HD Ticket", "read", doc=self.ticket.name, user=self.reader
                )
            )
            frappe.set_user(self.reader)
            self.assertNotIn(
                self.ticket.name, frappe.get_list("HD Ticket", pluck="name")
            )

    def test_reader_does_nothing_else_whatever_its_docperms(self):
        with self.readers(rights=("read", "select", "report", *WRITE_RIGHTS)):
            for ptype in WRITE_RIGHTS:
                self.assertFalse(
                    frappe.has_permission(
                        "HD Ticket", ptype, doc=self.ticket.name, user=self.reader
                    ),
                    ptype,
                )
            with self.assertRaises(frappe.PermissionError):
                set_value_as(
                    self.reader, "HD Ticket", self.ticket.name, {"subject": "Changed"}
                )
            with self.assertRaises(frappe.PermissionError):
                insert_as(
                    self.reader,
                    {"doctype": "HD Ticket", "subject": "New", "description": "x"},
                )
            with self.assertRaises(frappe.PermissionError):
                delete_doc_as(self.reader, "HD Ticket", self.ticket.name)

        self.assertEqual(
            frappe.db.get_value("HD Ticket", self.ticket.name, "subject"),
            self.ticket.subject,
        )

    def test_reader_cannot_write_its_own_ticket(self):
        mine = make_ticket(raised_by=create_user(self.reader).name)
        with self.readers(rights=("read", "write")):
            self.assertFalse(
                frappe.has_permission(
                    "HD Ticket", "write", doc=mine.name, user=self.reader
                )
            )

    def test_reader_reads_no_notes_or_activity(self):
        with self.readers():
            self.assertFalse(
                frappe.has_permission("HD Ticket Comment", "read", user=self.reader)
            )
            self.assertFalse(
                frappe.has_permission("HD Ticket Activity", "read", user=self.reader)
            )
            frappe.set_user(self.reader)
            activities = get_ticket_activities(self.ticket.name)
        self.assertEqual(activities["comments"], [])
        self.assertEqual(activities["history"], [])

    def test_reader_cannot_reply_assign_or_mark_seen(self):
        communications = frappe.db.count(
            "Communication", {"reference_name": self.ticket.name}
        )
        with self.readers():
            frappe.set_user(self.reader)
            ticket = frappe.get_doc("HD Ticket", self.ticket.name)
            for call in (
                lambda: ticket.create_communication_via_contact(message="Reply"),
                lambda: ticket.assign_agent(self.agent),
                ticket.mark_seen,
            ):
                with self.assertRaises(frappe.PermissionError):
                    call()
            frappe.set_user(self.agent)
            last = ticket.get_last_communication()
            self.assertEqual(last.reference_name, str(self.ticket.name))
            frappe.set_user("Administrator")

        self.assertEqual(
            frappe.db.count("Communication", {"reference_name": self.ticket.name}),
            communications,
        )
        self.assertFalse(
            frappe.get_doc("HD Ticket", self.ticket.name).get_assigned_agents()
        )

    def test_last_communication_is_not_whitelisted(self):
        # It returns the whole email, and Frappe runs a ticket's whitelisted
        # methods for anyone who may read the ticket, requesters included.
        with self.assertRaises(frappe.PermissionError):
            frappe.is_whitelisted(HDTicket.get_last_communication)

    def test_reader_cannot_assign_unassign_or_comment_through_frappe(self):
        # (assign_to.close is the assignee's alone, in Frappe itself.)
        from frappe.desk.form import assign_to
        from frappe.desk.form.utils import add_comment as add_desk_comment

        assign_to.add(
            {
                "assign_to": [self.agent],
                "doctype": "HD Ticket",
                "name": self.ticket.name,
            }
        )
        comments = frappe.db.count(
            "Comment",
            {"reference_doctype": "HD Ticket", "reference_name": self.ticket.name},
        )
        with self.readers():
            frappe.set_user(self.reader)
            for call in (
                lambda: assign_to.add(
                    {
                        "assign_to": [
                            create_user("ticket_reader_other@example.com").name
                        ],
                        "doctype": "HD Ticket",
                        "name": self.ticket.name,
                    }
                ),
                lambda: assign_to.remove("HD Ticket", self.ticket.name, self.agent),
                lambda: add_desk_comment(
                    "HD Ticket", self.ticket.name, "Hello", self.reader, "Reader"
                ),
            ):
                with self.assertRaises(frappe.PermissionError):
                    call()
            frappe.set_user("Administrator")

        self.assertEqual(
            frappe.db.get_all(
                "ToDo",
                {
                    "reference_type": "HD Ticket",
                    "reference_name": self.ticket.name,
                    "status": "Open",
                },
                pluck="allocated_to",
            ),
            [self.agent],
        )
        self.assertEqual(
            frappe.db.count(
                "Comment",
                {"reference_doctype": "HD Ticket", "reference_name": self.ticket.name},
            ),
            comments,
        )

    def test_reader_reads_only_the_files_of_a_tickets_emails(self):
        on_ticket = make_private_file(
            "Administrator",
            attached_to_doctype="HD Ticket",
            attached_to_name=self.ticket.name,
        )
        on_email = make_private_file(
            "Administrator", attached_to_doctype="Communication", attached_to_name="x"
        )
        self.assertTrue(
            frappe.has_permission("File", "read", doc=on_ticket, user=self.agent)
        )
        with self.readers():
            self.assertFalse(
                frappe.has_permission("File", "read", doc=on_ticket, user=self.reader)
            )
            self.assertIsNone(
                ticket_reader_file_permission(on_email, "read", self.reader)
            )
        self.assertIsNone(ticket_reader_file_permission(on_ticket, "read", self.agent))

    def test_reader_cannot_download_a_tickets_own_file(self):
        """The path that serves /private/files checks File.is_downloadable."""
        from frappe.core.doctype.file.utils import find_file_by_url

        on_ticket = make_private_file(
            "Administrator",
            attached_to_doctype="HD Ticket",
            attached_to_name=self.ticket.name,
        )
        with self.readers():
            frappe.set_user(self.reader)
            self.assertIsNone(find_file_by_url(on_ticket.file_url))
            frappe.set_user(self.agent)
            self.assertEqual(find_file_by_url(on_ticket.file_url).name, on_ticket.name)

    def test_reader_zips_only_the_files_of_a_tickets_emails(self):
        """Through Frappe's dispatch, under each name a client may call it by."""
        import io
        import zipfile

        from frappe.handler import execute_cmd

        on_ticket = make_private_file(
            "Administrator",
            attached_to_doctype="HD Ticket",
            attached_to_name=self.ticket.name,
            file_name="ticket-own.txt",
        )

        def zipped_as(user, cmd):
            frappe.set_user(user)
            frappe.local.response = frappe._dict()
            frappe.local.form_dict = frappe._dict(
                files=frappe.as_json([on_ticket.name])
            )
            frappe.local.request = frappe._dict(method="POST")
            try:
                execute_cmd(cmd)
            finally:
                del frappe.local.request
            content = frappe.local.response.filecontent
            return zipfile.ZipFile(io.BytesIO(content)).namelist()

        for cmd in (
            "frappe.core.api.file.zip_files",
            "frappe.core.doctype.file.file.zip_files",
        ):
            with self.subTest(cmd=cmd), self.readers():
                self.assertEqual(
                    frappe.override_whitelisted_method(cmd),
                    "helpdesk.overrides.file.zip_files",
                )
                self.assertEqual(zipped_as(self.reader, cmd), [])
                self.assertEqual(zipped_as(self.agent, cmd), ["ticket-own.txt"])
            frappe.set_user("Administrator")

    def test_reader_adds_no_file(self):
        on_ticket = make_private_file(
            "Administrator",
            attached_to_doctype="HD Ticket",
            attached_to_name=self.ticket.name,
        )
        with self.readers():
            with self.assertRaises(frappe.PermissionError):
                make_private_file(self.reader, content=b"new")
            frappe.set_user(self.reader)
            with self.assertRaises(frappe.PermissionError):
                frappe.get_doc(
                    {
                        "doctype": "File",
                        "file_url": on_ticket.file_url,
                        "is_private": 1,
                        "attached_to_doctype": "Communication",
                        "attached_to_name": "x",
                    }
                ).insert(ignore_permissions=True)
            frappe.set_user("Administrator")

    def test_reader_cannot_assign_or_comment_on_a_tickets_email(self):
        """assign_to.add and add_comment insert these documents (ignore_permissions)."""
        add_message(self.ticket.name, "Sent", self.agent, subject="Email to assign")
        email = frappe.db.get_value(
            "Communication",
            {"reference_name": self.ticket.name, "subject": "Email to assign"},
            "name",
        )
        with self.readers():
            frappe.set_user(self.reader)
            todo = frappe.get_doc(
                {
                    "doctype": "ToDo",
                    "allocated_to": self.agent,
                    "reference_type": "Communication",
                    "reference_name": email,
                    "description": "x",
                }
            )
            comment = frappe.get_doc(
                {
                    "doctype": "Comment",
                    "comment_type": "Comment",
                    "reference_doctype": "Communication",
                    "reference_name": email,
                    "content": "x",
                }
            )
            for doc in (todo, comment):
                with self.assertRaises(frappe.PermissionError):
                    doc.insert(ignore_permissions=True)
            frappe.set_user("Administrator")

    def test_agents_are_never_readers(self):
        with ticket_reader_role(READER_ROLE, users=[self.agent]):
            self.assertFalse(is_ticket_reader(self.agent))
            self.assertTrue(
                frappe.has_permission(
                    "HD Ticket", "write", doc=self.ticket.name, user=self.agent
                )
            )

    def test_roles_every_user_holds_are_ignored(self):
        with hd_settings(ticket_reader_roles="All\nGuest\nDesk User\n"):
            self.assertFalse(is_ticket_reader(self.requester))
            self.assertFalse(is_ticket_reader("Guest"))
