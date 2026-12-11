
import csv
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AccountStatus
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
