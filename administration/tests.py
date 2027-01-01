
import csv
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AccountStatus
from actions.models import Action, ActionAssignment
from events.models import Event
from organization.models import (
    Chapter,
    ChapterStatus,
    CitizenshipClass,
    CitizenshipRecord,
    CommunityGroup,
    GovernanceBody,
    GovernanceMembership,
    GroupMembership,
    Household,
    HouseholdLeadership,
    HouseholdLeadershipType,
    HouseholdMembership,
    Office,
    Order,
    OrderMembership,
    SocialRank,
    UserOffice,
    UserSocialRank,
)
from voting.models import Vote


User = get_user_model()


class MemberRosterExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            username="roster_admin",
            email="admin@example.test",
            password="test-password",
        )

        cls.manager = User.objects.create_user(
            username="roster_manager",
        )
        cls.manager.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="accounts",
                codename="change_user",
            )
        )

        cls.approver = User.objects.create_user(
            username="roster_approver",
        )
        cls.approver.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="accounts",
                codename="approve_membership",
            )
        )

        cls.member = User.objects.create_user(
            username="roster_member",
            eldvatten_name="Willow Weaver",
            email="private@example.test",
            account_status=AccountStatus.MEMBER,
        )

        cls.suspended = User.objects.create_user(
            username="suspended_member",
            account_status=AccountStatus.SUSPENDED,
        )

        cls.inactive = User.objects.create_user(
            username="inactive_member",
            account_status=AccountStatus.MEMBER,
            is_active=False,
        )

        cls.household = Household.objects.create(
            name="House Cypress",
        )
        cls.group = CommunityGroup.objects.create(
            name="Group Ash",
        )
        cls.chapter_status = ChapterStatus.objects.create(
            name="Active",
        )
        cls.chapter = Chapter.objects.create(
            name="North Chapter",
            status=cls.chapter_status,
        )
        cls.citizenship = CitizenshipClass.objects.create(
            name="Citizen",
        )
        cls.rank = SocialRank.objects.create(
            name="Thegn",
        )
        cls.office = Office.objects.create(
            name="Secretary",
        )
        cls.governance = GovernanceBody.objects.create(
            name="Council",
        )
        cls.order = Order.objects.create(
            name="Order of Lanterns",
        )
        cls.leadership_type = HouseholdLeadershipType.objects.create(
            name="Head",
        )

    def setUp(self):
        self.client.force_login(self.admin)
        self.url = reverse("administration:member_roster_export")

    def download(self, params=None):
        response = self.client.get(self.url, params or {})
        self.assertEqual(response.status_code, 200)

        rows = list(
            csv.reader(
                io.StringIO(
                    response.content.decode("utf-8-sig")
                )
            )
        )

        return response, rows

    def test_exports_only_active_approved_members_without_email(self):
        response, rows = self.download()

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[1][:2],
            ["Willow Weaver", "roster_member"],
        )
        self.assertNotIn("Email", rows[0])
        self.assertNotIn(
            "private@example.test",
            response.content.decode("utf-8-sig"),
        )
        self.assertEqual(
            response["Cache-Control"],
            "private, no-store",
        )
        self.assertIn(
            "attachment; filename=",
            response["Content-Disposition"],
        )

    def test_exports_current_affiliations_but_not_history(self):
        today = timezone.localdate()
        attrs = {
            "started_at": today,
            "changed_by": self.admin,
        }

        CitizenshipRecord.objects.create(
            user=self.member,
            citizenship_class=self.citizenship,
            chapter=self.chapter,
            **attrs,
        )
        UserSocialRank.objects.create(
            user=self.member,
            social_rank=self.rank,
            **attrs,
        )
        HouseholdMembership.objects.create(
            user=self.member,
            household=self.household,
            **attrs,
        )
        HouseholdLeadership.objects.create(
            user=self.member,
            household=self.household,
            leadership_type=self.leadership_type,
            **attrs,
        )
        UserOffice.objects.create(
            user=self.member,
            office=self.office,
            chapter=self.chapter,
            **attrs,
        )
        GovernanceMembership.objects.create(
            user=self.member,
            governance_body=self.governance,
            **attrs,
        )
        OrderMembership.objects.create(
            user=self.member,
            order=self.order,
            **attrs,
        )
        GroupMembership.objects.create(
            user=self.member,
            community_group=self.group,
            **attrs,
        )

        old_group = CommunityGroup.objects.create(
            name="Former Group",
        )
        GroupMembership.objects.create(
            user=self.member,
            community_group=old_group,
            started_at=today - timedelta(days=5),
            ended_at=today,
            changed_by=self.admin,
        )

        _, rows = self.download()
        row = dict(zip(rows[0], rows[1]))

        self.assertEqual(row["Citizenship Class"], "Citizen")
        self.assertEqual(row["Chapter"], "North Chapter")
        self.assertEqual(row["Social Rank"], "Thegn")
        self.assertEqual(row["Households"], "House Cypress")
        self.assertEqual(
            row["Household Leadership"],
            "Head (House Cypress)",
        )
        self.assertEqual(
            row["Offices"],
            "Secretary (North Chapter)",
        )
        self.assertEqual(
            row["Governance Bodies"],
            "Council",
        )
        self.assertEqual(row["Orders"], "Order of Lanterns")
        self.assertEqual(row["Community Groups"], "Group Ash")
        self.assertNotIn("Former Group", str(rows))

    def test_search_and_role_filters_are_applied(self):
        User.objects.create_user(
            username="roster_other",
            eldvatten_name="River Stone",
            account_status=AccountStatus.MEMBER,
        )

        _, rows = self.download({"search": "Willow"})
        self.assertEqual(
            [row[1] for row in rows[1:]],
            ["roster_member"],
        )

        self.member.is_staff = True
        self.member.save(update_fields=["is_staff"])

        _, rows = self.download({
            "search": "Willow",
            "role": "staff",
        })
        self.assertEqual(len(rows), 2)

        _, rows = self.download({
            "search": "Willow",
            "role": "member",
        })
        self.assertEqual(len(rows), 1)

    def test_spreadsheet_formulas_are_neutralized(self):
        self.member.eldvatten_name = '=HYPERLINK("https://example.test")'
        self.member.save(update_fields=["eldvatten_name"])

        _, rows = self.download()

        self.assertTrue(rows[1][0].startswith("'="))

    def test_export_requires_account_management_permission(self):
        User.objects.filter(pk__in=[self.manager.pk, self.approver.pk]).update(
            account_status=AccountStatus.MEMBER,
        )

        self.client.force_login(self.manager)
        self.assertEqual(
            self.client.get(self.url).status_code,
            200,
        )

        self.client.force_login(self.approver)
        self.assertEqual(
            self.client.get(self.url).status_code,
            403,
        )

        self.client.force_login(self.member)
        self.assertEqual(
            self.client.get(self.url).status_code,
            403,
        )

        self.client.logout()
        self.assertEqual(
            self.client.get(self.url).status_code,
            302,
        )

    def test_export_button_respects_permission(self):
        User.objects.filter(pk__in=[self.manager.pk, self.approver.pk]).update(
            account_status=AccountStatus.MEMBER,
        )

        page_url = reverse("administration:account_list")

        self.assertContains(
            self.client.get(page_url),
            "Export Current Members",
        )

        self.client.force_login(self.approver)

        self.assertNotContains(
            self.client.get(page_url),
            "Export Current Members",
        )


class AdministrativeReportingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            username="report_admin",
            email="report-admin@example.test",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.staff = User.objects.create_user(
            username="report_staff",
            is_staff=True,
            account_status=AccountStatus.MEMBER,
        )

        cls.member = User.objects.create_user(
            username="report_member",
            email="report-member-private@example.test",
            account_status=AccountStatus.MEMBER,
        )

        cls.pending = User.objects.create_user(
            username="report_pending",
            account_status=AccountStatus.PENDING,
        )

    def setUp(self):
        self.url = reverse("administration:reporting_dashboard")
        self.client.force_login(self.admin)

    def metric(self, response, section_title, metric_label):
        section = next(
            section
            for section in response.context["sections"]
            if section["title"] == section_title
        )

        return dict(section["metrics"])[metric_label]

    def test_only_active_staff_superuser_can_access(self):
        self.assertEqual(
            self.client.get(self.url).status_code,
            200,
        )

        self.assertEqual(
            self.client.post(self.url).status_code,
            405,
        )

        self.client.force_login(self.staff)
        self.assertEqual(
            self.client.get(self.url).status_code,
            403,
        )

        self.client.force_login(self.member)
        self.assertEqual(
            self.client.get(self.url).status_code,
            403,
        )

        self.client.force_login(self.admin)
        self.admin.is_staff = False
        self.admin.save(update_fields=["is_staff"])

        self.assertEqual(
            self.client.get(self.url).status_code,
            403,
        )

        self.admin.is_staff = True
        self.admin.is_active = False
        self.admin.save(update_fields=["is_staff", "is_active"])
        self.client.force_login(self.admin)

        self.assertIn(
            self.client.get(self.url).status_code,
            (302, 403),
        )

        self.client.logout()
        self.assertEqual(
            self.client.get(self.url).status_code,
            302,
        )

    def test_account_counts_use_actual_account_statuses(self):
        User.objects.create_user(
            username="report_suspended",
            account_status=AccountStatus.SUSPENDED,
        )

        User.objects.create_user(
            username="report_rejected",
            account_status=AccountStatus.REJECTED,
        )

        User.objects.create_user(
            username="report_disabled",
            account_status=AccountStatus.DISABLED,
            is_active=False,
        )

        response = self.client.get(self.url)

        self.assertEqual(
            self.metric(response, "Accounts", "Total accounts"),
            7,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Approved members"),
            3,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Active approved members"),
            3,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Pending approval"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Suspended"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Rejected"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Disabled"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Accounts", "Inactive accounts"),
            1,
        )

        self.assertNotContains(
            response,
            "report-member-private@example.test",
        )

    def test_organization_counts_include_only_current_records(self):
        chapter_status = ChapterStatus.objects.create(
            name="Active",
        )

        chapter = Chapter.objects.create(
            name="North",
            status=chapter_status,
        )

        citizenship = CitizenshipClass.objects.create(
            name="Citizen",
        )

        rank = SocialRank.objects.create(
            name="Thegn",
        )

        house = Household.objects.create(
            name="House Ash",
        )

        today = timezone.localdate()

        CitizenshipRecord.objects.create(
            user=self.member,
            chapter=chapter,
            citizenship_class=citizenship,
            started_at=today,
            changed_by=self.admin,
        )

        UserSocialRank.objects.create(
            user=self.member,
            social_rank=rank,
            started_at=today,
            changed_by=self.admin,
        )

        HouseholdMembership.objects.create(
            user=self.member,
            household=house,
            started_at=today,
            changed_by=self.admin,
        )

        HouseholdMembership.objects.create(
            user=self.staff,
            household=house,
            started_at=today - timedelta(days=4),
            ended_at=today - timedelta(days=1),
            changed_by=self.admin,
        )

        response = self.client.get(self.url)

        self.assertEqual(
            self.metric(response, "Organization", "Chapters"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Organization", "Households"),
            1,
        )

        self.assertEqual(
            self.metric(
                response,
                "Organization",
                "Current citizenship records",
            ),
            1,
        )

        self.assertEqual(
            self.metric(
                response,
                "Organization",
                "Current social rank records",
            ),
            1,
        )

        self.assertEqual(
            self.metric(
                response,
                "Organization",
                "Current household memberships",
            ),
            1,
        )

    def test_event_action_and_voting_counts(self):
        now = timezone.now()

        Event.objects.create(
            title="Next event",
            organizer=self.admin,
            start_at=now + timedelta(days=1),
            end_at=now + timedelta(days=1, hours=2),
        )

        Event.objects.create(
            title="Past event",
            organizer=self.admin,
            start_at=now - timedelta(days=2),
            end_at=now - timedelta(days=1),
        )

        Event.objects.create(
            title="Cancelled event",
            organizer=self.admin,
            status=Event.Status.CANCELLED,
            start_at=now + timedelta(days=3),
            end_at=now + timedelta(days=3, hours=2),
        )

        action = Action.objects.create(
            title="Overdue action",
            created_by=self.admin,
            deadline=now - timedelta(days=1),
        )

        ActionAssignment.objects.create(
            action=action,
            user=self.member,
        )

        ActionAssignment.objects.create(
            action=action,
            user=self.staff,
            status=ActionAssignment.Status.COMPLETED,
            opened_at=now - timedelta(days=3),
            completed_at=now - timedelta(days=2),
        )

        Vote.objects.create(
            title="Draft vote",
            created_by=self.admin,
        )

        Vote.objects.create(
            title="Open vote",
            created_by=self.admin,
            status=Vote.Status.OPEN,
            opened_at=now,
        )

        response = self.client.get(self.url)

        self.assertEqual(
            self.metric(response, "Events", "Upcoming active events"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Events", "Past active events"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Events", "Cancelled events"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Actions", "Total actions"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Actions", "Active assignments"),
            2,
        )

        self.assertEqual(
            self.metric(
                response,
                "Actions",
                "Completed active assignments",
            ),
            1,
        )

        self.assertEqual(
            self.metric(
                response,
                "Actions",
                "Overdue incomplete assignments",
            ),
            1,
        )

        self.assertEqual(
            self.metric(response, "Voting", "Draft votes"),
            1,
        )

        self.assertEqual(
            self.metric(response, "Voting", "Open votes"),
            1,
        )

    def test_system_section_only_links_reporting_for_full_administrator(self):
        system_url = reverse(
            "administration:section",
            args=["system"],
        )

        self.assertContains(
            self.client.get(system_url),
            "Administrative Reporting",
        )

        self.staff.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="audit",
                codename="view_auditlog",
            )
        )

        self.client.force_login(self.staff)

        self.assertNotContains(
            self.client.get(system_url),
            "Administrative Reporting",
        )
