from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from .forms import (
    ChapterStatusForm,
    CitizenshipAssignmentForm,
    CommunityGroupForm,
    GovernanceMembershipForm,
    HouseholdMembershipForm,
    HouseholdLeadershipAssignmentForm,
    GroupMembershipForm,
    OfficeAssignmentForm,
    OrderForm,
    OrderMembershipForm,
    SocialRankAssignmentForm,
    InitiateSponsorshipForm,
)
from .models import (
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
    OrderRank,
    SocialRank,
    UserOffice,
    UserSocialRank,
    InitiateSponsorship,
)

User = get_user_model()


class OrganizationFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            username="org_admin", email="org_admin@example.test", password="test-password"
        )
        cls.member = User.objects.create_user(
            username="org_member_one", account_status="MEMBER", password="test-password",
            eldvatten_name="Zora Weaver", display_name="Ordinary One",
        )
        cls.other_member = User.objects.create_user(
            username="org_member_two", account_status="MEMBER", password="test-password",
            eldvatten_name="Astrid Weaver", display_name="Ordinary Two",
        )
        cls.third_member = User.objects.create_user(
            username="org_member_three", account_status="MEMBER", password="test-password",
            display_name="Mira Fallback",
        )
        cls.status = ChapterStatus.objects.create(name="Active test status")
        cls.blocked_status = ChapterStatus.objects.create(
            name="Inactive test status", is_selectable=False, allows_new_citizens=False
        )
        cls.chapter = Chapter.objects.create(name="Test Chapter", status=cls.status)
        cls.household = Household.objects.create(name="Test Household")
        cls.citizenship = CitizenshipClass.objects.create(name="Test Citizen")
        cls.social_rank = SocialRank.objects.create(name="Test Rank")
        cls.office = Office.objects.create(name="Test Office")
        cls.governance = GovernanceBody.objects.create(name="Test Council")
        cls.ranked_order = Order.objects.create(name="Test Ranked Order", uses_ranks=True)
        cls.unranked_order = Order.objects.create(name="Test Unranked Order", uses_ranks=False)
        cls.order_rank = OrderRank.objects.create(name="Test Larling", rank_order=1)
        cls.group = CommunityGroup.objects.create(name="Test Community Group")
        cls.leadership_type = HouseholdLeadershipType.objects.create(name="Test Head")

    def setUp(self):
        self.client.force_login(self.admin)
        self.today = timezone.localdate()

    def grant(self, user, *codenames):
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="organization", codename__in=codenames
        ))

    def audit(self, action, target_id=None):
        records = AuditLog.objects.filter(
            actor=self.admin, action=action, source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
        )
        if target_id is not None:
            records = records.filter(target_id=str(target_id))
        return records


class OrganizationAccessTests(OrganizationFixtures):
    def test_anonymous_users_are_redirected_from_all_management_and_detail_routes(self):
        self.client.logout()
        routes = [
            reverse("organization:index"),
            reverse("organization:chapter_manage"),
            reverse("organization:chapter_status_manage"),
            reverse("organization:chapter_detail", args=[self.chapter.pk]),
            reverse("organization:household_manage"),
            reverse("organization:household_leadership_manage"),
            reverse("organization:household_detail", args=[self.household.pk]),
            reverse("organization:citizenship_manage"),
            reverse("organization:social_rank_manage"),
            reverse("organization:office_manage"),
            reverse("organization:governance_manage"),
            reverse("organization:governance_detail", args=[self.governance.pk]),
            reverse("organization:order_manage"),
            reverse("organization:order_rank_manage"),
            reverse("organization:order_detail", args=[self.ranked_order.pk]),
            reverse("organization:community_group_manage"),
            reverse("organization:community_group_detail", args=[self.group.pk]),
            reverse("organization:sponsorship_manage"),
        ]
        for url in routes:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("next=", response["Location"])

    def test_unprivileged_member_cannot_access_organization_pages(self):
        self.client.force_login(self.member)
        for route in (
            "index", "chapter_manage", "chapter_status_manage", "household_manage",
            "household_leadership_manage", "citizenship_manage",
            "social_rank_manage", "office_manage", "governance_manage",
            "order_manage", "order_rank_manage", "community_group_manage",
            "sponsorship_manage",
        ):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(f"organization:{route}")).status_code, 403)

    def test_superuser_can_access_all_management_pages(self):
        for route in (
            "index", "chapter_manage", "chapter_status_manage", "household_manage",
            "household_leadership_manage", "citizenship_manage",
            "social_rank_manage", "office_manage", "governance_manage",
            "order_manage", "order_rank_manage", "community_group_manage",
        ):
            with self.subTest(route=route):
                response = self.client.get(reverse(f"organization:{route}"))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "administration/organization_manage.html" if route != "index" else "administration/organization_index.html")

    def test_management_routes_reject_unsupported_http_methods(self):
        for route in (
            "chapter_manage", "chapter_status_manage", "household_manage", "household_leadership_manage",
            "citizenship_manage",
            "social_rank_manage", "office_manage", "governance_manage",
            "order_manage", "order_rank_manage", "community_group_manage",
            "sponsorship_manage",
        ):
            with self.subTest(route=route):
                self.assertEqual(self.client.delete(reverse(f"organization:{route}")).status_code, 405)

    def test_detail_pages_require_get_and_missing_records_return_404(self):
        detail_routes = (
            ("chapter_detail", self.chapter.pk),
            ("household_detail", self.household.pk),
            ("governance_detail", self.governance.pk),
            ("order_detail", self.ranked_order.pk),
            ("community_group_detail", self.group.pk),
        )
        for name, pk in detail_routes:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(f"organization:{name}", args=[pk])).status_code, 200)
                self.assertEqual(self.client.post(reverse(f"organization:{name}", args=[pk])).status_code, 405)
                self.assertEqual(self.client.get(reverse(f"organization:{name}", args=[999999])).status_code, 404)

    def test_view_only_permissions_allow_read_but_not_create_or_edit(self):
        self.grant(self.member, "view_communitygroup")
        self.client.force_login(self.member)
        url = reverse("organization:community_group_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_add"])
        self.assertFalse(response.context["can_edit"])
        self.assertEqual(self.client.get(url + "?action=create").status_code, 403)
        self.assertEqual(self.client.get(url + f"?edit={self.group.pk}").status_code, 403)
        self.assertEqual(self.client.post(url + "?action=create", {"name": "Not Allowed"}).status_code, 403)
        self.assertEqual(self.client.get(reverse("organization:community_group_detail", args=[self.group.pk])).status_code, 200)
        self.assertFalse(CommunityGroup.objects.filter(name="Not Allowed").exists())

    def test_assignment_only_permission_does_not_grant_definition_edit(self):
        self.grant(self.member, "add_groupmembership")
        self.client.force_login(self.member)
        url = reverse("organization:community_group_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_assign"])
        self.assertFalse(response.context["can_add"])
        self.assertEqual(self.client.get(url + "?action=create").status_code, 403)
        self.assertEqual(self.client.get(reverse("organization:community_group_detail", args=[self.group.pk])).status_code, 403)

    def test_membership_history_not_disclosed_to_definition_only_viewer(self):
        GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.other_member, "view_communitygroup")
        self.client.force_login(self.other_member)
        response = self.client.get(reverse("organization:community_group_detail", args=[self.group.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sections"], [])
        response = self.client.get(reverse("organization:community_group_manage"))
        self.assertFalse(response.context["can_view_assignments"])
        self.assertNotContains(response, "Zora Weaver")

    def test_index_allows_view_only_role_and_displays_only_permitted_area(self):
        self.grant(self.member, "view_communitygroup")
        self.client.force_login(self.member)

        response = self.client.get(reverse("organization:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(area["title"], area["url"]) for area in response.context["areas"]],
            [("Community Groups", reverse("organization:community_group_manage"))],
        )
        self.assertContains(response, "Community Groups")
        self.assertNotContains(response, "Households")

        administration = self.client.get(reverse("administration:index"))
        self.assertContains(administration, "Organization")
        section = self.client.get(
            reverse("administration:section", args=["organization"])
        )
        self.assertContains(section, "Manage Organization")

    def test_delete_only_permission_does_not_expose_organization(self):
        self.grant(self.member, "delete_communitygroup")
        self.client.force_login(self.member)

        self.assertEqual(
            self.client.get(reverse("organization:index")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("administration:section", args=["organization"])
            ).status_code,
            403,
        )

    def test_assignment_only_permission_can_reach_its_area(self):
        self.grant(self.member, "add_groupmembership")
        self.client.force_login(self.member)

        response = self.client.get(reverse("organization:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [area["title"] for area in response.context["areas"]],
            ["Community Groups"],
        )
        self.assertEqual(
            self.client.get(
                response.context["areas"][0]["url"]
            ).status_code,
            200,
        )

    def test_combined_areas_link_to_a_route_the_user_can_access(self):
        cases = (
            ("view_socialrank", "Citizenship & Ranks", "social_rank_manage"),
            ("view_governancebody", "Offices & Governance", "governance_manage"),
            ("view_orderrank", "Orders", "order_rank_manage"),
        )

        for permission, expected_title, expected_route in cases:
            with self.subTest(permission=permission):
                # Use independent accounts so permissions never accumulate.
                user = User.objects.create_user(
                    username=f"org_nav_{expected_route}", account_status="MEMBER",
                    password="test-password",
                )
                self.grant(user, permission)
                self.client.force_login(user)

                response = self.client.get(reverse("organization:index"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [(area["title"], area["url"]) for area in response.context["areas"]],
                    [(expected_title, reverse(f"organization:{expected_route}"))],
                )
                self.assertEqual(
                    self.client.get(response.context["areas"][0]["url"]).status_code,
                    200,
                )

    def test_management_tabs_hide_inaccessible_sibling_pages(self):
        cases = (
            ("view_socialrank", "social_rank_manage", "Social Ranks"),
            ("view_governancebody", "governance_manage", "Governance"),
            ("view_orderrank", "order_rank_manage", "Order Ranks"),
        )

        for permission, route, expected_tab in cases:
            with self.subTest(route=route):
                user = User.objects.create_user(
                    username=f"org_tabs_{route}", account_status="MEMBER",
                    password="test-password",
                )
                self.grant(user, permission)
                self.client.force_login(user)

                response = self.client.get(reverse(f"organization:{route}"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [tab["title"] for tab in response.context["tabs"]],
                    [expected_tab],
                )

    def test_chapter_definition_viewer_cannot_read_assignment_history(self):
        CitizenshipRecord.objects.create(
            user=self.member,
            citizenship_class=self.citizenship,
            chapter=self.chapter,
            started_at=self.today,
            changed_by=self.admin,
        )
        UserOffice.objects.create(
            user=self.other_member,
            office=self.office,
            chapter=self.chapter,
            started_at=self.today,
            changed_by=self.admin,
        )
        self.grant(self.third_member, "view_chapter")
        self.client.force_login(self.third_member)

        response = self.client.get(
            reverse("organization:chapter_detail", args=[self.chapter.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sections"], [])
        self.assertNotContains(response, "Zora Weaver")
        self.assertNotContains(response, "Astrid Weaver")

    def test_chapter_assignment_permissions_show_only_their_own_records(self):
        CitizenshipRecord.objects.create(
            user=self.member,
            citizenship_class=self.citizenship,
            chapter=self.chapter,
            started_at=self.today,
            changed_by=self.admin,
        )
        UserOffice.objects.create(
            user=self.other_member,
            office=self.office,
            chapter=self.chapter,
            started_at=self.today,
            changed_by=self.admin,
        )
        self.grant(self.third_member, "view_chapter", "view_citizenshiprecord")
        self.client.force_login(self.third_member)

        url = reverse("organization:chapter_detail", args=[self.chapter.pk])
        response = self.client.get(url)
        self.assertEqual(
            [section["title"] for section in response.context["sections"]],
            ["Current Citizens", "Former Citizens"],
        )
        self.assertContains(response, "Zora Weaver")
        self.assertNotContains(response, "Astrid Weaver")

        self.grant(self.third_member, "view_useroffice")
        response = self.client.get(url)
        self.assertEqual(len(response.context["sections"]), 4)
        self.assertContains(response, "Astrid Weaver")

    def test_household_definition_viewer_cannot_read_assignment_history(self):
        HouseholdMembership.objects.create(
            user=self.member,
            household=self.household,
            started_at=self.today,
            changed_by=self.admin,
        )
        HouseholdLeadership.objects.create(
            user=self.other_member,
            household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today,
            changed_by=self.admin,
        )
        self.grant(self.third_member, "view_household")
        self.client.force_login(self.third_member)

        url = reverse("organization:household_detail", args=[self.household.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sections"], [])
        self.assertNotContains(response, "Zora Weaver")
        self.assertNotContains(response, "Astrid Weaver")

    def test_household_assignment_permissions_show_only_their_own_records(self):
        HouseholdMembership.objects.create(
            user=self.member,
            household=self.household,
            started_at=self.today,
            changed_by=self.admin,
        )
        HouseholdLeadership.objects.create(
            user=self.other_member,
            household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today,
            changed_by=self.admin,
        )
        self.grant(self.third_member, "view_household", "view_householdmembership")
        self.client.force_login(self.third_member)

        url = reverse("organization:household_detail", args=[self.household.pk])
        response = self.client.get(url)
        self.assertEqual(
            [section["title"] for section in response.context["sections"]],
            ["Current Members", "Former Members"],
        )
        self.assertContains(response, "Zora Weaver")
        self.assertNotContains(response, "Astrid Weaver")

        self.grant(self.third_member, "view_householdleadership")
        response = self.client.get(url)
        self.assertEqual(len(response.context["sections"]), 4)
        self.assertContains(response, "Astrid Weaver")


class ChapterStatusManagementTests(OrganizationFixtures):
    def status_data(
        self, *, name="New Status", description="Chapter state",
        selectable=True, allows_citizens=True,
    ):
        result = {
            "name": name,
            "description": description,
        }
        if selectable:
            result["is_selectable"] = "on"
        if allows_citizens:
            result["allows_new_citizens"] = "on"
        return result

    def test_create_status_persists_flags_and_creates_audit_event(self):
        url = reverse("organization:chapter_status_manage")
        response = self.client.post(
            url + "?action=create",
            self.status_data(selectable=False, allows_citizens=True),
        )
        self.assertRedirects(response, url)
        status = ChapterStatus.objects.get(name="New Status")
        self.assertEqual(status.description, "Chapter state")
        self.assertFalse(status.is_selectable)
        self.assertTrue(status.allows_new_citizens)
        log = self.audit(AuditLog.Action.CREATE, status.pk).filter(
            target_type=ChapterStatus._meta.verbose_name
        ).get()
        self.assertEqual(log.new_value, {
            "name": "New Status",
            "description": "Chapter state",
            "is_selectable": False,
            "allows_new_citizens": True,
        })
        self.assertEqual(log.request_path, url)

    def test_edit_status_audits_previous_state_and_new_flags(self):
        url = reverse("organization:chapter_status_manage")
        original = self.status.name
        response = self.client.post(
            url + f"?edit={self.status.pk}",
            self.status_data(
                name="Updated Status", description="Updated description",
                selectable=False, allows_citizens=False,
            ),
        )
        self.assertRedirects(response, url)
        self.status.refresh_from_db()
        self.assertEqual(self.status.name, "Updated Status")
        self.assertFalse(self.status.is_selectable)
        self.assertFalse(self.status.allows_new_citizens)
        log = self.audit(AuditLog.Action.UPDATE, self.status.pk).filter(
            target_type=ChapterStatus._meta.verbose_name
        ).get()
        self.assertEqual(log.old_value["name"], original)
        self.assertTrue(log.old_value["is_selectable"])
        self.assertEqual(log.new_value["description"], "Updated description")
        self.assertFalse(log.new_value["allows_new_citizens"])

    def test_status_flags_are_independent(self):
        self.assertTrue(ChapterStatusForm(self.status_data(
            selectable=False, allows_citizens=True,
        )).is_valid())
        self.assertTrue(ChapterStatusForm(self.status_data(
            selectable=True, allows_citizens=False,
        )).is_valid())

    def test_status_not_selectable_preserves_existing_chapter(self):
        url = reverse("organization:chapter_status_manage")
        self.assertRedirects(self.client.post(
            url + f"?edit={self.status.pk}",
            self.status_data(
                name=self.status.name,
                selectable=False, allows_citizens=True,
            ),
        ), url)
        self.chapter.refresh_from_db()
        self.assertEqual(self.chapter.status_id, self.status.pk)
        edit_response = self.client.get(
            reverse("organization:chapter_manage"),
            {"edit": self.chapter.pk},
        )
        self.assertIn(
            self.status, edit_response.context["form"].fields["status"].queryset
        )
        create_response = self.client.get(
            reverse("organization:chapter_manage"), {"action": "create"},
        )
        self.assertNotIn(
            self.status, create_response.context["form"].fields["status"].queryset
        )

    def test_nonselectable_status_may_still_allow_new_citizens(self):
        self.status.is_selectable = False
        self.status.allows_new_citizens = True
        self.status.save(update_fields=["is_selectable", "allows_new_citizens"])
        data = {
            "operation": "assign", "user": self.member.pk,
            "citizenship_class": self.citizenship.pk,
            "chapter": self.chapter.pk,
            "started_at": self.today.isoformat(),
        }
        url = reverse("organization:citizenship_manage")
        self.assertRedirects(
            self.client.post(url + "?assignment=create", data), url
        )
        self.assertTrue(CitizenshipRecord.objects.filter(
            user=self.member, chapter=self.chapter, ended_at__isnull=True,
        ).exists())

    def test_closed_status_blocks_new_citizens_even_when_selectable(self):
        self.status.allows_new_citizens = False
        self.status.is_selectable = True
        self.status.save(update_fields=["allows_new_citizens", "is_selectable"])
        data = {
            "operation": "assign", "user": self.member.pk,
            "citizenship_class": self.citizenship.pk,
            "chapter": self.chapter.pk,
            "started_at": self.today.isoformat(),
        }
        url = reverse("organization:citizenship_manage")
        response = self.client.post(url + "?assignment=create", data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("chapter", response.context["assignment_form"].errors)
        self.assertFalse(CitizenshipRecord.objects.filter(user=self.member).exists())

    def test_invalid_status_does_not_write_or_audit(self):
        url = reverse("organization:chapter_status_manage")
        before = self.audit(AuditLog.Action.CREATE).count()
        response = self.client.post(url + "?action=create", self.status_data(name=" "))
        self.assertEqual(response.status_code, 200)
        self.assertIn("name", response.context["form"].errors)
        self.assertEqual(self.audit(AuditLog.Action.CREATE).count(), before)
        self.assertEqual(ChapterStatus.objects.count(), 2)

    def test_duplicate_status_name_is_rejected(self):
        url = reverse("organization:chapter_status_manage")
        response = self.client.post(url + "?action=create", self.status_data(
            name=self.status.name,
        ))
        self.assertEqual(response.status_code, 200)
        self.assertIn("name", response.context["form"].errors)
        self.assertEqual(ChapterStatus.objects.filter(name=self.status.name).count(), 1)

    def test_status_search_filters_and_invalid_filter(self):
        ChapterStatus.objects.create(
            name="Archive test", description="Archived chapter state",
            is_selectable=False, allows_new_citizens=True,
        )
        url = reverse("organization:chapter_status_manage")
        response = self.client.get(url, {"search": "Archived chapter"})
        self.assertEqual(response.context["page"].paginator.count, 1)
        response = self.client.get(url, {"status": "selectable"})
        self.assertEqual(
            {row["name"] for row in response.context["records"]},
            {self.status.name},
        )
        response = self.client.get(url, {"status": "unavailable"})
        self.assertEqual(response.context["page"].paginator.count, 2)
        response = self.client.get(url, {"status": "accepting"})
        self.assertEqual(response.context["page"].paginator.count, 2)
        response = self.client.get(url, {"status": "closed"})
        self.assertEqual(response.context["page"].paginator.count, 1)
        response = self.client.get(url, {"status": "invalid"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page"].paginator.count, 3)

    def test_status_page_is_paginated(self):
        ChapterStatus.objects.bulk_create([
            ChapterStatus(name=f"Extra chapter status {i:02}")
            for i in range(26)
        ])
        url = reverse("organization:chapter_status_manage")
        first = self.client.get(url)
        second = self.client.get(url, {"page": 2})
        self.assertEqual(len(first.context["records"]), 25)
        self.assertEqual(len(second.context["records"]), 3)

    def test_view_only_permission_reads_but_cannot_modify(self):
        self.grant(self.member, "view_chapterstatus")
        self.client.force_login(self.member)
        url = reverse("organization:chapter_status_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_add"])
        self.assertFalse(response.context["can_edit"])
        self.assertEqual(self.client.get(url + "?action=create").status_code, 403)
        self.assertEqual(self.client.get(url + f"?edit={self.status.pk}").status_code, 403)
        self.assertEqual(self.client.post(
            url + "?action=create", self.status_data(),
        ).status_code, 403)
        self.assertEqual(self.client.post(
            url + f"?edit={self.status.pk}", self.status_data(),
        ).status_code, 403)

    def test_add_only_permission_creates_but_cannot_edit(self):
        self.grant(self.member, "add_chapterstatus")
        self.client.force_login(self.member)
        url = reverse("organization:chapter_status_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_add"])
        self.assertFalse(response.context["can_edit"])
        self.assertRedirects(self.client.post(
            url + "?action=create", self.status_data(),
        ), url)
        self.assertEqual(self.client.get(url + f"?edit={self.status.pk}").status_code, 403)

    def test_change_only_permission_edits_but_cannot_create(self):
        self.grant(self.member, "change_chapterstatus")
        self.client.force_login(self.member)
        url = reverse("organization:chapter_status_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_add"])
        self.assertTrue(response.context["can_edit"])
        self.assertEqual(self.client.get(url + "?action=create").status_code, 403)
        self.assertRedirects(self.client.post(
            url + f"?edit={self.status.pk}",
            self.status_data(name=self.status.name, selectable=False),
        ), url)
        self.status.refresh_from_db()
        self.assertFalse(self.status.is_selectable)

    def test_status_only_permission_navigates_to_accessible_tab(self):
        self.grant(self.member, "view_chapterstatus")
        self.client.force_login(self.member)
        response = self.client.get(reverse("organization:index"))
        self.assertEqual(
            [(a["title"], a["url"]) for a in response.context["areas"]],
            [("Chapters", reverse("organization:chapter_status_manage"))],
        )
        self.assertEqual(self.client.get(reverse(
            "organization:chapter_manage"
        )).status_code, 403)
        status_response = self.client.get(reverse("organization:chapter_status_manage"))
        self.assertEqual(
            [tab["title"] for tab in status_response.context["tabs"]],
            ["Chapter Statuses"],
        )

    def test_chapter_only_permission_hides_status_tab(self):
        self.grant(self.member, "view_chapter")
        self.client.force_login(self.member)
        chapter_response = self.client.get(reverse("organization:chapter_manage"))
        self.assertEqual(
            [tab["title"] for tab in chapter_response.context["tabs"]],
            ["Chapters"],
        )
        self.assertEqual(self.client.get(reverse(
            "organization:chapter_status_manage"
        )).status_code, 403)

    def test_delete_only_permission_grants_no_access(self):
        self.grant(self.member, "delete_chapterstatus")
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse(
            "organization:chapter_status_manage"
        )).status_code, 403)
        self.assertEqual(self.client.get(reverse(
            "organization:index"
        )).status_code, 403)

    def test_post_without_create_or_edit_is_forbidden(self):
        url = reverse("organization:chapter_status_manage")
        self.assertEqual(self.client.post(url, self.status_data()).status_code, 403)
        self.assertFalse(ChapterStatus.objects.filter(name="New Status").exists())

    def test_audit_failure_rolls_back_new_status(self):
        from unittest.mock import patch
        url = reverse("organization:chapter_status_manage")
        with patch(
            "organization.views.record_audit_event",
            side_effect=RuntimeError("Audit unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(url + "?action=create", self.status_data())
        self.assertFalse(ChapterStatus.objects.filter(name="New Status").exists())


class DefinitionManagementTests(OrganizationFixtures):
    DEFINITIONS = (
        ("chapter_manage", Chapter, {"status": "status"}),
        ("household_manage", Household, {"is_assignable": "on"}),
        ("citizenship_manage", CitizenshipClass, {"is_assignable": "on"}),
        ("social_rank_manage", SocialRank, {"is_assignable": "on"}),
        ("office_manage", Office, {"is_assignable": "on"}),
        ("governance_manage", GovernanceBody, {"is_assignable": "on"}),
        ("order_manage", Order, {"is_assignable": "on", "uses_ranks": "on"}),
        ("community_group_manage", CommunityGroup, {"is_assignable": "on"}),
    )

    def post_data(self, kwargs, *, name, description="Test description"):
        data = {"name": name, "description": description}
        for field, value in kwargs.items():
            data[field] = self.status.pk if value == "status" else value
        return data

    def test_all_definition_pages_can_create_and_audit(self):
        for i, (route, model, extra) in enumerate(self.DEFINITIONS):
            with self.subTest(route=route):
                url = reverse(f"organization:{route}")
                name = f"Created Definition {i}"
                response = self.client.post(url + "?action=create", self.post_data(extra, name=name))
                self.assertRedirects(response, url)
                obj = model.objects.get(name=name)
                audit = self.audit(AuditLog.Action.CREATE, obj.pk).latest("pk")
                self.assertEqual(audit.new_value["name"], name)
                self.assertEqual(audit.request_path, url)
                if model is Order:
                    self.assertTrue(obj.uses_ranks)
                    self.assertTrue(audit.new_value["uses_ranks"])

    def test_all_definition_pages_can_edit_and_audit_prior_state(self):
        for i, (route, model, extra) in enumerate(self.DEFINITIONS):
            with self.subTest(route=route):
                obj = model.objects.create(
                    name=f"Edit Target {i}", description="Before",
                    **({"status": self.status} if model is Chapter else {}),
                )
                url = reverse(f"organization:{route}")
                new_name = f"Edited Definition {i}"
                response = self.client.post(
                    url + f"?edit={obj.pk}",
                    self.post_data(extra, name=new_name, description="After"),
                )
                self.assertRedirects(response, url)
                obj.refresh_from_db()
                self.assertEqual(obj.name, new_name)
                self.assertEqual(obj.description, "After")
                audit = self.audit(AuditLog.Action.UPDATE, obj.pk).latest("pk")
                self.assertEqual(audit.old_value["name"], f"Edit Target {i}")
                self.assertEqual(audit.new_value["description"], "After")

    def test_search_and_status_filters(self):
        route = reverse("organization:community_group_manage")
        CommunityGroup.objects.create(name="Unique Search Target", description="Findable")
        CommunityGroup.objects.create(name="Not Available", is_assignable=False)
        response = self.client.get(route, {"search": "Unique Search"})
        self.assertEqual(response.context["page"].paginator.count, 1)
        self.assertEqual(response.context["records"][0]["name"], "Unique Search Target")
        response = self.client.get(route, {"status": "unavailable"})
        self.assertEqual([r["name"] for r in response.context["records"]], ["Not Available"])
        response = self.client.get(route, {"status": "assignable"})
        self.assertNotIn("Not Available", [r["name"] for r in response.context["records"]])
        response = self.client.get(route, {"status": "nonsense"})
        self.assertEqual(response.status_code, 200)

    def test_chapter_status_filters_and_nonselectable_existing_status(self):
        target = Chapter.objects.create(name="Former Chapter", status=self.blocked_status)
        response = self.client.get(reverse("organization:chapter_manage"), {"status": self.blocked_status.pk})
        self.assertEqual([r["name"] for r in response.context["records"]], [target.name])
        response = self.client.get(reverse("organization:chapter_manage"), {"edit": target.pk})
        self.assertIn(self.blocked_status, response.context["form"].fields["status"].queryset)
        create_form = self.client.get(reverse("organization:chapter_manage"), {"action": "create"}).context["form"]
        self.assertNotIn(self.blocked_status, create_form.fields["status"].queryset)

    def test_invalid_create_does_not_write_or_audit(self):
        url = reverse("organization:community_group_manage")
        before = self.audit(AuditLog.Action.CREATE).count()
        response = self.client.post(url + "?action=create", {"name": ""})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(self.audit(AuditLog.Action.CREATE).count(), before)

    def test_duplicate_name_is_rejected(self):
        url = reverse("organization:community_group_manage")
        response = self.client.post(url + "?action=create", {
            "name": self.group.name, "description": "Duplicate", "is_assignable": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(CommunityGroup.objects.filter(name=self.group.name).count(), 1)

    def test_post_without_explicit_create_or_edit_is_forbidden(self):
        for route in ("chapter_manage", "household_manage", "community_group_manage", "order_rank_manage"):
            with self.subTest(route=route):
                self.assertEqual(self.client.post(reverse(f"organization:{route}"), {"name": "Bypass"}).status_code, 403)

    def test_pagination_limits_definition_page_to_25(self):
        CommunityGroup.objects.bulk_create([
            CommunityGroup(name=f"Paginated Group {i:02}") for i in range(30)
        ])
        url = reverse("organization:community_group_manage")
        page_one = self.client.get(url)
        page_two = self.client.get(url, {"page": 2})
        self.assertEqual(len(page_one.context["records"]), 25)
        self.assertEqual(len(page_two.context["records"]), 6)

    def test_disabling_definition_does_not_delete_it(self):
        url = reverse("organization:community_group_manage")
        response = self.client.post(url + f"?edit={self.group.pk}", {
            "name": self.group.name, "description": "Retired",
        })
        self.assertRedirects(response, url)
        self.group.refresh_from_db()
        self.assertFalse(self.group.is_assignable)
        self.assertTrue(CommunityGroup.objects.filter(pk=self.group.pk).exists())

    def test_order_rank_create_edit_search_and_audit(self):
        url = reverse("organization:order_rank_manage")
        response = self.client.post(url + "?action=create", {
            "name": "New Rank", "rank_order": 7, "is_assignable": "on",
        })
        self.assertRedirects(response, url)
        rank = OrderRank.objects.get(name="New Rank")
        self.assertEqual(self.audit(AuditLog.Action.CREATE, rank.pk).count(), 1)
        response = self.client.post(url + f"?edit={rank.pk}", {
            "name": "Renamed Rank", "rank_order": 8,
        })
        self.assertRedirects(response, url)
        rank.refresh_from_db()
        self.assertEqual(rank.rank_order, 8)
        self.assertFalse(rank.is_assignable)
        self.assertEqual(self.audit(AuditLog.Action.UPDATE, rank.pk).count(), 1)
        response = self.client.get(url, {"search": "Renamed"})
        self.assertEqual(response.context["page"].paginator.count, 1)


class AssignmentWorkflowTests(OrganizationFixtures):
    ASSIGNMENTS = (
        ("citizenship_manage", CitizenshipRecord, "citizenship_class", "citizenship"),
        ("social_rank_manage", UserSocialRank, "social_rank", "social_rank"),
        ("office_manage", UserOffice, "office", "office"),
        ("governance_manage", GovernanceMembership, "governance_body", "governance"),
        ("order_manage", OrderMembership, "order", "unranked_order"),
        ("community_group_manage", GroupMembership, "community_group", "group"),
    )

    def assignment_data(self, field, obj, *, user=None, started_at=None):
        data = {
            "operation": "assign", "user": (user or self.member).pk,
            field: obj.pk, "started_at": (started_at or self.today).isoformat(),
            "notes": "Assignment note",
        }
        if field in ("citizenship_class", "office"):
            data["chapter"] = self.chapter.pk
        return data

    def test_all_six_assignment_workflows_create_audit_and_end_without_deleting(self):
        for route, model, field, fixture_name in self.ASSIGNMENTS:
            with self.subTest(route=route):
                url = reverse(f"organization:{route}")
                obj = getattr(self, fixture_name)
                payload = self.assignment_data(field, obj)
                response = self.client.post(url + "?assignment=create", payload)
                self.assertRedirects(response, url)
                record = model.objects.get(user=self.member, **{field: obj})
                self.assertEqual(record.changed_by, self.admin)
                self.assertEqual(record.started_at, self.today)
                self.assertEqual(record.notes, "Assignment note")
                self.assertIsNone(record.ended_at)
                assignment_audit = self.audit(AuditLog.Action.ASSIGN, record.pk).filter(
                    target_type=model._meta.verbose_name,
                )
                self.assertEqual(assignment_audit.count(), 1)
                self.assertEqual(assignment_audit.get().new_value["user_id"], self.member.pk)

                response = self.client.post(url, {
                    "operation": "end", "assignment_id": record.pk,
                })
                self.assertRedirects(response, url)
                record.refresh_from_db()
                self.assertEqual(record.ended_at, self.today)
                self.assertEqual(record.changed_by, self.admin)
                self.assertTrue(model.objects.filter(pk=record.pk).exists())
                removal_audit = self.audit(AuditLog.Action.REMOVE, record.pk).filter(
                    target_type=model._meta.verbose_name,
                )
                self.assertEqual(removal_audit.count(), 1)
                self.assertEqual(removal_audit.get().new_value["ended_at"], self.today.isoformat())

    def test_all_six_reject_duplicate_active_assignments(self):
        for route, model, field, fixture_name in self.ASSIGNMENTS:
            with self.subTest(route=route):
                obj = getattr(self, fixture_name)
                payload = self.assignment_data(field, obj, user=self.other_member)
                url = reverse(f"organization:{route}")
                self.assertRedirects(self.client.post(url + "?assignment=create", payload), url)
                response = self.client.post(url + "?assignment=create", payload)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["assignment_form"].errors)
                self.assertEqual(model.objects.filter(user=self.other_member, **{field: obj}).count(), 1)

    def test_end_requires_current_record_and_never_deletes_history(self):
        record = GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today, changed_by=self.admin, ended_at=self.today,
        )
        url = reverse("organization:community_group_manage")
        response = self.client.post(url, {"operation": "end", "assignment_id": record.pk})
        self.assertEqual(response.status_code, 404)
        self.assertTrue(GroupMembership.objects.filter(pk=record.pk).exists())

    def test_future_dated_assignment_cannot_be_ended_early(self):
        future = self.today + timedelta(days=10)
        record = GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=future, changed_by=self.admin,
        )
        url = reverse("organization:community_group_manage")
        response = self.client.post(url, {"operation": "end", "assignment_id": record.pk})
        self.assertRedirects(response, url)
        record.refresh_from_db()
        self.assertIsNone(record.ended_at)
        self.assertFalse(self.audit(AuditLog.Action.REMOVE, record.pk).exists())

    def test_ended_assignment_is_visible_in_history(self):
        record = GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today - timedelta(days=30),
            ended_at=self.today, changed_by=self.admin,
        )
        response = self.client.get(reverse("organization:community_group_manage"))
        self.assertNotIn(record.pk, [item["id"] for item in response.context["current_assignments"]])
        self.assertIn(record.pk, [item["id"] for item in response.context["assignment_history"]])

    def test_invalid_assignment_does_not_create_audit_or_record(self):
        url = reverse("organization:community_group_manage")
        before = self.audit(AuditLog.Action.ASSIGN).count()
        response = self.client.post(url + "?assignment=create", {
            "operation": "assign", "user": self.member.pk,
            "community_group": "", "started_at": self.today.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["assignment_form"].errors)
        self.assertFalse(GroupMembership.objects.filter(user=self.member).exists())
        self.assertEqual(self.audit(AuditLog.Action.ASSIGN).count(), before)

    def test_unassignable_group_rejected_for_new_assignment(self):
        self.group.is_assignable = False
        self.group.save(update_fields=["is_assignable"])
        url = reverse("organization:community_group_manage")
        response = self.client.post(url + "?assignment=create", self.assignment_data("community_group", self.group))
        self.assertEqual(response.status_code, 200)
        self.assertIn("community_group", response.context["assignment_form"].errors)
        self.assertFalse(GroupMembership.objects.filter(user=self.member).exists())

    def test_nonselectable_chapter_rejected_for_new_citizenship(self):
        self.chapter.status = self.blocked_status
        self.chapter.save(update_fields=["status"])
        url = reverse("organization:citizenship_manage")
        response = self.client.post(
            url + "?assignment=create", self.assignment_data("citizenship_class", self.citizenship)
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("chapter", response.context["assignment_form"].errors)

    def test_one_user_can_hold_offices_in_different_chapters(self):
        other_chapter = Chapter.objects.create(name="Other chapter", status=self.status)
        url = reverse("organization:office_manage")
        first = self.assignment_data("office", self.office)
        second = dict(first, chapter=other_chapter.pk)
        self.assertRedirects(self.client.post(url + "?assignment=create", first), url)
        self.assertRedirects(self.client.post(url + "?assignment=create", second), url)
        self.assertEqual(UserOffice.objects.filter(user=self.member, office=self.office, ended_at__isnull=True).count(), 2)

    def test_order_requires_rank_only_when_order_uses_ranks(self):
        url = reverse("organization:order_manage")
        ranked_data = self.assignment_data("order", self.ranked_order)
        no_rank = self.client.post(url + "?assignment=create", ranked_data)
        self.assertEqual(no_rank.status_code, 200)
        self.assertIn("order_rank", no_rank.context["assignment_form"].errors)
        self.assertFalse(OrderMembership.objects.filter(user=self.member).exists())

        ranked_data["order_rank"] = self.order_rank.pk
        self.assertRedirects(self.client.post(url + "?assignment=create", ranked_data), url)
        ranked_membership = OrderMembership.objects.get(user=self.member, order=self.ranked_order)
        self.assertEqual(ranked_membership.order_rank, self.order_rank)

        unranked_data = self.assignment_data("order", self.unranked_order, user=self.other_member)
        unranked_data["order_rank"] = self.order_rank.pk
        has_rank = self.client.post(url + "?assignment=create", unranked_data)
        self.assertEqual(has_rank.status_code, 200)
        self.assertIn("order_rank", has_rank.context["assignment_form"].errors)
        unranked_data.pop("order_rank")
        self.assertRedirects(self.client.post(url + "?assignment=create", unranked_data), url)
        self.assertIsNone(OrderMembership.objects.get(user=self.other_member, order=self.unranked_order).order_rank)

    def test_cannot_change_rank_structure_after_any_order_membership(self):
        OrderMembership.objects.create(
            user=self.member, order=self.unranked_order,
            started_at=self.today, changed_by=self.admin,
        )
        url = reverse("organization:order_manage")
        response = self.client.post(url + f"?edit={self.unranked_order.pk}", {
            "name": self.unranked_order.name, "description": "Change attempted",
            "uses_ranks": "on", "is_assignable": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("uses_ranks", response.context["form"].errors)
        self.unranked_order.refresh_from_db()
        self.assertFalse(self.unranked_order.uses_ranks)

    def test_order_rank_not_assignable_is_rejected(self):
        self.order_rank.is_assignable = False
        self.order_rank.save(update_fields=["is_assignable"])
        url = reverse("organization:order_manage")
        data = self.assignment_data("order", self.ranked_order)
        data["order_rank"] = self.order_rank.pk
        response = self.client.post(url + "?assignment=create", data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("order_rank", response.context["assignment_form"].errors)

    def test_user_cannot_end_assignments_without_change_permission(self):
        record = GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.other_member, "view_groupmembership", "add_groupmembership")
        self.client.force_login(self.other_member)
        response = self.client.post(reverse("organization:community_group_manage"), {
            "operation": "end", "assignment_id": record.pk,
        })
        self.assertEqual(response.status_code, 403)
        record.refresh_from_db()
        self.assertIsNone(record.ended_at)

    def test_assignment_requires_add_permission(self):
        self.grant(self.other_member, "view_groupmembership")
        self.client.force_login(self.other_member)
        url = reverse("organization:community_group_manage")
        response = self.client.post(url + "?assignment=create", self.assignment_data("community_group", self.group))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(GroupMembership.objects.filter(user=self.member).exists())


class DetailPageTests(OrganizationFixtures):
    def test_chapter_detail_separates_current_and_historical_citizens_and_officers(self):
        CitizenshipRecord.objects.create(
            user=self.member, chapter=self.chapter, citizenship_class=self.citizenship,
            started_at=self.today, changed_by=self.admin,
        )
        CitizenshipRecord.objects.create(
            user=self.other_member, chapter=self.chapter, citizenship_class=self.citizenship,
            started_at=self.today - timedelta(days=20), ended_at=self.today,
            changed_by=self.admin,
        )
        UserOffice.objects.create(
            user=self.member, office=self.office, chapter=self.chapter,
            started_at=self.today, changed_by=self.admin,
        )
        UserOffice.objects.create(
            user=self.other_member, office=self.office, chapter=self.chapter,
            started_at=self.today - timedelta(days=20), ended_at=self.today,
            changed_by=self.admin,
        )
        response = self.client.get(reverse("organization:chapter_detail", args=[self.chapter.pk]))
        sections = {section["title"]: section for section in response.context["sections"]}
        for title in ("Current Citizens", "Former Citizens", "Current Officers", "Former Officers"):
            self.assertEqual(sections[title]["count"], 1)
        self.assertEqual(sections["Current Citizens"]["items"][0]["name"], "Zora Weaver")
        self.assertEqual(sections["Former Officers"]["items"][0]["name"], "Astrid Weaver")

    def test_household_detail_separates_current_and_former_members_and_leaders(self):
        HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        HouseholdMembership.objects.create(
            user=self.other_member, household=self.household,
            started_at=self.today - timedelta(days=10), ended_at=self.today,
            changed_by=self.admin,
        )
        HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type, started_at=self.today, changed_by=self.admin,
        )
        HouseholdLeadership.objects.create(
            user=self.other_member, household=self.household,
            leadership_type=self.leadership_type, started_at=self.today - timedelta(days=10),
            ended_at=self.today, changed_by=self.admin,
        )
        response = self.client.get(reverse("organization:household_detail", args=[self.household.pk]))
        sections = {section["title"]: section for section in response.context["sections"]}
        for title in ("Current Members", "Former Members", "Current Leadership", "Former Leadership"):
            self.assertEqual(sections[title]["count"], 1)

    def test_governance_order_and_group_details_show_current_and_former_members(self):
        fixtures = (
            ("governance_detail", self.governance, GovernanceMembership, "governance_body"),
            ("order_detail", self.unranked_order, OrderMembership, "order"),
            ("community_group_detail", self.group, GroupMembership, "community_group"),
        )
        for route, obj, model, field in fixtures:
            with self.subTest(route=route):
                model.objects.create(
                    user=self.member, started_at=self.today,
                    changed_by=self.admin, **{field: obj},
                )
                model.objects.create(
                    user=self.other_member,
                    started_at=self.today - timedelta(days=30),
                    ended_at=self.today, changed_by=self.admin, **{field: obj},
                )
                response = self.client.get(reverse(f"organization:{route}", args=[obj.pk]))
                sections = {s["title"]: s for s in response.context["sections"]}
                self.assertEqual(sections["Current Members"]["count"], 1)
                self.assertEqual(sections["Former Members"]["count"], 1)
                self.assertEqual(sections["Current Members"]["items"][0]["name"], "Zora Weaver")


class HouseholdMembershipWorkflowTests(OrganizationFixtures):
    def membership_data(self, *, user=None, household=None, started_at=None):
        return {
            "operation": "assign",
            "user": (user or self.member).pk,
            "household": (household or self.household).pk,
            "started_at": (started_at or self.today).isoformat(),
            "notes": "Test household assignment",
        }

    def test_assign_membership_records_audit_event_and_lists_member(self):
        url = reverse("organization:household_manage")
        response = self.client.post(url + "?assignment=create", self.membership_data())
        self.assertRedirects(response, url)

        membership = HouseholdMembership.objects.get(
            user=self.member, household=self.household,
        )
        self.assertEqual(membership.changed_by, self.admin)
        self.assertEqual(membership.started_at, self.today)
        self.assertEqual(membership.notes, "Test household assignment")
        self.assertIsNone(membership.ended_at)
        audit = self.audit(AuditLog.Action.ASSIGN, membership.pk).get()
        self.assertEqual(audit.target_type, HouseholdMembership._meta.verbose_name)
        self.assertEqual(audit.new_value["user_id"], self.member.pk)
        self.assertEqual(audit.new_value["household_id"], self.household.pk)

        response = self.client.get(url)
        self.assertIn(membership.pk, [
            item["id"] for item in response.context["current_assignments"]
        ])

    def test_end_membership_retains_history_and_audits(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        url = reverse("organization:household_manage")
        response = self.client.post(url, {
            "operation": "end", "assignment_id": membership.pk,
        })
        self.assertRedirects(response, url)
        membership.refresh_from_db()
        self.assertEqual(membership.ended_at, self.today)
        self.assertTrue(HouseholdMembership.objects.filter(pk=membership.pk).exists())
        audit = self.audit(AuditLog.Action.REMOVE, membership.pk).get()
        self.assertEqual(audit.new_value["ended_at"], self.today.isoformat())
        response = self.client.get(url)
        self.assertIn(membership.pk, [
            item["id"] for item in response.context["assignment_history"]
        ])
        self.assertNotIn(membership.pk, [
            item["id"] for item in response.context["current_assignments"]
        ])

    def test_duplicate_active_membership_is_rejected_without_new_audit(self):
        url = reverse("organization:household_manage")
        payload = self.membership_data()
        self.assertRedirects(self.client.post(url + "?assignment=create", payload), url)
        initial_audit_count = self.audit(AuditLog.Action.ASSIGN).count()
        response = self.client.post(url + "?assignment=create", payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("user", response.context["assignment_form"].errors)
        self.assertEqual(
            HouseholdMembership.objects.filter(
                user=self.member, household=self.household,
            ).count(),
            1,
        )
        self.assertEqual(self.audit(AuditLog.Action.ASSIGN).count(), initial_audit_count)

    def test_nonassignable_household_is_rejected(self):
        self.household.is_assignable = False
        self.household.save(update_fields=["is_assignable"])
        url = reverse("organization:household_manage")
        response = self.client.post(url + "?assignment=create", self.membership_data())
        self.assertEqual(response.status_code, 200)
        self.assertIn("household", response.context["assignment_form"].errors)
        self.assertFalse(HouseholdMembership.objects.filter(user=self.member).exists())

    def test_invalid_form_does_not_create_membership_or_audit(self):
        url = reverse("organization:household_manage")
        audit_count = self.audit(AuditLog.Action.ASSIGN).count()
        data = self.membership_data()
        data["user"] = ""
        response = self.client.post(url + "?assignment=create", data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("user", response.context["assignment_form"].errors)
        self.assertFalse(HouseholdMembership.objects.exists())
        self.assertEqual(self.audit(AuditLog.Action.ASSIGN).count(), audit_count)

    def test_ended_membership_can_be_reassigned(self):
        HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today - timedelta(days=5),
            ended_at=self.today - timedelta(days=1), changed_by=self.admin,
        )
        url = reverse("organization:household_manage")
        self.assertRedirects(
            self.client.post(url + "?assignment=create", self.membership_data()),
            url,
        )
        self.assertEqual(HouseholdMembership.objects.filter(
            user=self.member, household=self.household,
        ).count(), 2)
        self.assertEqual(HouseholdMembership.objects.filter(
            user=self.member, household=self.household,
            ended_at__isnull=True,
        ).count(), 1)

    def test_ending_already_ended_membership_returns_404(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, ended_at=self.today,
            changed_by=self.admin,
        )
        url = reverse("organization:household_manage")
        response = self.client.post(url, {
            "operation": "end", "assignment_id": membership.pk,
        })
        self.assertEqual(response.status_code, 404)

    def test_future_dated_membership_cannot_end_early(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today + timedelta(days=5), changed_by=self.admin,
        )
        url = reverse("organization:household_manage")
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": membership.pk,
        }), url)
        membership.refresh_from_db()
        self.assertIsNone(membership.ended_at)
        self.assertFalse(self.audit(AuditLog.Action.REMOVE, membership.pk).exists())

    def test_membership_history_is_hidden_from_definition_only_viewer(self):
        HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "view_household")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_view_assignments"])
        self.assertNotContains(response, "Zora Weaver")

    def test_assignment_only_user_can_view_and_create_without_editing_household(self):
        self.grant(self.third_member, "add_householdmembership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_manage")
        self.assertEqual(self.client.get(reverse("organization:index")).status_code, 200)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_assign"])
        self.assertFalse(response.context["can_add"])
        self.assertFalse(response.context["can_edit"])
        self.assertEqual(response.context["records"][0]["detail_url"], "")
        self.assertEqual(self.client.get(url + "?action=create").status_code, 403)
        self.assertEqual(self.client.get(url + f"?edit={self.household.pk}").status_code, 403)
        self.assertEqual(
            self.client.get(reverse("organization:household_detail", args=[self.household.pk])).status_code,
            403,
        )
        self.assertRedirects(
            self.client.post(url + "?assignment=create", self.membership_data()),
            url,
        )

    def test_membership_view_only_user_cannot_create_or_end(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "view_householdmembership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(membership.pk, [
            item["id"] for item in response.context["current_assignments"]
        ])
        self.assertEqual(self.client.get(url + "?assignment=create").status_code, 403)
        self.assertEqual(self.client.post(url + "?assignment=create", self.membership_data()).status_code, 403)
        self.assertEqual(self.client.post(url, {
            "operation": "end", "assignment_id": membership.pk,
        }).status_code, 403)
        membership.refresh_from_db()
        self.assertIsNone(membership.ended_at)

    def test_membership_add_only_user_cannot_end(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "add_householdmembership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_manage")
        self.assertEqual(self.client.post(url, {
            "operation": "end", "assignment_id": membership.pk,
        }).status_code, 403)
        membership.refresh_from_db()
        self.assertIsNone(membership.ended_at)

    def test_membership_change_only_user_can_end_without_creating(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "change_householdmembership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_manage")
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(url + "?assignment=create").status_code, 403)
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": membership.pk,
        }), url)
        membership.refresh_from_db()
        self.assertEqual(membership.ended_at, self.today)

    def test_membership_form_uses_consistent_member_display_order(self):
        choices = [
            (str(value), str(label))
            for value, label in HouseholdMembershipForm().fields["user"].choices
            if value
        ]
        labels = [label for _, label in choices]
        self.assertIn("Astrid Weaver (@org_member_two)", labels)
        self.assertIn("Zora Weaver (@org_member_one)", labels)
        self.assertLess(
            labels.index("Astrid Weaver (@org_member_two)"),
            labels.index("Zora Weaver (@org_member_one)"),
        )

    def test_membership_history_is_paginated(self):
        HouseholdMembership.objects.bulk_create([
            HouseholdMembership(
                user=self.member, household=self.household,
                started_at=self.today - timedelta(days=50 - day),
                ended_at=self.today - timedelta(days=49 - day),
                changed_by=self.admin,
            )
            for day in range(26)
        ])
        url = reverse("organization:household_manage")
        response = self.client.get(url)
        self.assertEqual(len(response.context["assignment_history"]), 25)
        second = self.client.get(url, {"history_page": 2})
        self.assertEqual(len(second.context["assignment_history"]), 1)


class HouseholdLeadershipWorkflowTests(OrganizationFixtures):
    def appointment_data(self, *, user=None, household=None, leadership_type=None, started_at=None):
        return {
            "operation": "assign",
            "user": (user or self.member).pk,
            "household": (household or self.household).pk,
            "leadership_type": (leadership_type or self.leadership_type).pk,
            "started_at": (started_at or self.today).isoformat(),
            "notes": "Leadership appointment note",
        }

    def test_create_and_edit_leadership_type_with_audit_history(self):
        url = reverse("organization:household_leadership_manage")
        response = self.client.post(url + "?action=create", {
            "name": "Household Steward", "description": "Steward duties",
            "is_assignable": "on",
        })
        self.assertRedirects(response, url)
        leadership_type = HouseholdLeadershipType.objects.get(name="Household Steward")
        audit = self.audit(AuditLog.Action.CREATE, leadership_type.pk).get()
        self.assertEqual(audit.new_value["name"], "Household Steward")

        response = self.client.post(url + f"?edit={leadership_type.pk}", {
            "name": "Senior Steward", "description": "Updated duties",
        })
        self.assertRedirects(response, url)
        leadership_type.refresh_from_db()
        self.assertFalse(leadership_type.is_assignable)
        self.assertEqual(leadership_type.name, "Senior Steward")
        audit = self.audit(AuditLog.Action.UPDATE, leadership_type.pk).get()
        self.assertEqual(audit.old_value["name"], "Household Steward")
        self.assertEqual(audit.new_value["name"], "Senior Steward")

    def test_invalid_or_duplicate_leadership_type_cannot_be_created(self):
        url = reverse("organization:household_leadership_manage")
        before = self.audit(AuditLog.Action.CREATE).count()
        response = self.client.post(url + "?action=create", {"name": ""})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        response = self.client.post(url + "?action=create", {
            "name": self.leadership_type.name, "is_assignable": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(self.audit(AuditLog.Action.CREATE).count(), before)

    def test_can_appoint_nonmember_and_audit(self):
        self.assertFalse(HouseholdMembership.objects.filter(user=self.member).exists())
        url = reverse("organization:household_leadership_manage")
        self.assertRedirects(self.client.post(
            url + "?assignment=create", self.appointment_data()
        ), url)
        appointment = HouseholdLeadership.objects.get(user=self.member)
        self.assertEqual(appointment.household, self.household)
        self.assertEqual(appointment.leadership_type, self.leadership_type)
        self.assertEqual(appointment.changed_by, self.admin)
        self.assertEqual(appointment.notes, "Leadership appointment note")
        self.assertFalse(HouseholdMembership.objects.filter(user=self.member).exists())
        audit = self.audit(AuditLog.Action.ASSIGN, appointment.pk).get()
        self.assertEqual(audit.new_value["household_id"], self.household.pk)
        self.assertEqual(audit.new_value["leadership_type_id"], self.leadership_type.pk)

        response = self.client.get(url)
        self.assertIn(appointment.pk, [x["id"] for x in response.context["current_assignments"]])

    def test_end_appointment_preserves_history_and_audits(self):
        appointment = HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        url = reverse("organization:household_leadership_manage")
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": appointment.pk,
        }), url)
        appointment.refresh_from_db()
        self.assertEqual(appointment.ended_at, self.today)
        self.assertEqual(appointment.changed_by, self.admin)
        audit = self.audit(AuditLog.Action.REMOVE, appointment.pk).get()
        self.assertEqual(audit.new_value["ended_at"], self.today.isoformat())
        self.assertIn(appointment.pk, [x["id"] for x in self.client.get(url).context["assignment_history"]])

    def test_duplicate_active_appointment_rejected_but_multiple_holders_and_roles_allowed(self):
        url = reverse("organization:household_leadership_manage")
        first = self.appointment_data()
        self.assertRedirects(self.client.post(url + "?assignment=create", first), url)
        audit_count = self.audit(AuditLog.Action.ASSIGN).count()
        response = self.client.post(url + "?assignment=create", first)
        self.assertEqual(response.status_code, 200)
        self.assertIn("user", response.context["assignment_form"].errors)
        self.assertEqual(self.audit(AuditLog.Action.ASSIGN).count(), audit_count)

        second = self.appointment_data(user=self.other_member)
        self.assertRedirects(self.client.post(url + "?assignment=create", second), url)
        other_role = HouseholdLeadershipType.objects.create(name="Second Role")
        self.assertRedirects(self.client.post(
            url + "?assignment=create",
            self.appointment_data(leadership_type=other_role),
        ), url)
        self.assertEqual(HouseholdLeadership.objects.filter(ended_at__isnull=True).count(), 3)

    def test_ending_membership_does_not_end_leadership_or_reverse(self):
        membership = HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        appointment = HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        membership_url = reverse("organization:household_manage")
        leadership_url = reverse("organization:household_leadership_manage")
        self.assertRedirects(self.client.post(membership_url, {
            "operation": "end", "assignment_id": membership.pk,
        }), membership_url)
        appointment.refresh_from_db()
        self.assertIsNone(appointment.ended_at)

        other_membership = HouseholdMembership.objects.create(
            user=self.other_member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        other_appointment = HouseholdLeadership.objects.create(
            user=self.other_member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        self.assertRedirects(self.client.post(leadership_url, {
            "operation": "end", "assignment_id": other_appointment.pk,
        }), leadership_url)
        other_membership.refresh_from_db()
        self.assertIsNone(other_membership.ended_at)
        membership.refresh_from_db()
        self.assertEqual(membership.ended_at, self.today)

    def test_inactive_type_and_household_cannot_receive_new_appointments(self):
        url = reverse("organization:household_leadership_manage")
        self.leadership_type.is_assignable = False
        self.leadership_type.save(update_fields=["is_assignable"])
        response = self.client.post(url + "?assignment=create", self.appointment_data())
        self.assertEqual(response.status_code, 200)
        self.assertIn("leadership_type", response.context["assignment_form"].errors)

        self.leadership_type.is_assignable = True
        self.leadership_type.save(update_fields=["is_assignable"])
        self.household.is_assignable = False
        self.household.save(update_fields=["is_assignable"])
        response = self.client.post(url + "?assignment=create", self.appointment_data())
        self.assertEqual(response.status_code, 200)
        self.assertIn("household", response.context["assignment_form"].errors)
        self.assertFalse(HouseholdLeadership.objects.exists())

    def test_ending_ended_or_future_appointment_is_rejected(self):
        url = reverse("organization:household_leadership_manage")
        ended = HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type, started_at=self.today,
            ended_at=self.today, changed_by=self.admin,
        )
        self.assertEqual(self.client.post(url, {
            "operation": "end", "assignment_id": ended.pk,
        }).status_code, 404)

        future = HouseholdLeadership.objects.create(
            user=self.other_member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today + timedelta(days=7), changed_by=self.admin,
        )
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": future.pk,
        }), url)
        future.refresh_from_db()
        self.assertIsNone(future.ended_at)
        self.assertFalse(self.audit(AuditLog.Action.REMOVE, future.pk).exists())

    def test_ended_appointment_can_be_reappointed(self):
        HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today - timedelta(days=10),
            ended_at=self.today - timedelta(days=2), changed_by=self.admin,
        )
        url = reverse("organization:household_leadership_manage")
        self.assertRedirects(self.client.post(
            url + "?assignment=create", self.appointment_data()
        ), url)
        self.assertEqual(HouseholdLeadership.objects.filter(user=self.member).count(), 2)
        self.assertEqual(HouseholdLeadership.objects.filter(
            user=self.member, ended_at__isnull=True,
        ).count(), 1)

    def test_only_type_viewer_cannot_see_appointment_history(self):
        HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "view_householdleadershiptype")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_leadership_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_view_assignments"])
        self.assertNotContains(response, "Zora Weaver")
        self.assertEqual(self.client.get(url + "?assignment=create").status_code, 403)

    def test_appointment_only_permission_can_appoint_without_editing_types(self):
        self.grant(self.third_member, "add_householdleadership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_leadership_manage")
        self.assertEqual(self.client.get(reverse("organization:index")).status_code, 200)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_add"])
        self.assertTrue(response.context["can_assign"])
        self.assertEqual(self.client.get(url + "?action=create").status_code, 403)
        self.assertEqual(self.client.get(url + f"?edit={self.leadership_type.pk}").status_code, 403)
        self.assertRedirects(self.client.post(
            url + "?assignment=create", self.appointment_data()
        ), url)

    def test_view_only_appointment_permission_cannot_create_or_end(self):
        appointment = HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "view_householdleadership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_leadership_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(appointment.pk, [x["id"] for x in response.context["current_assignments"]])
        self.assertEqual(self.client.post(
            url + "?assignment=create", self.appointment_data()
        ).status_code, 403)
        self.assertEqual(self.client.post(url, {
            "operation": "end", "assignment_id": appointment.pk,
        }).status_code, 403)

    def test_change_only_appointment_permission_may_end_but_not_appoint(self):
        appointment = HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.third_member, "change_householdleadership")
        self.client.force_login(self.third_member)
        url = reverse("organization:household_leadership_manage")
        self.assertEqual(self.client.get(url + "?assignment=create").status_code, 403)
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": appointment.pk,
        }), url)
        appointment.refresh_from_db()
        self.assertEqual(appointment.ended_at, self.today)

    def test_household_tabs_respect_leadership_permissions(self):
        self.grant(self.member, "view_household")
        self.client.force_login(self.member)
        response = self.client.get(reverse("organization:household_manage"))
        self.assertEqual([t["title"] for t in response.context["tabs"]], ["Households & Memberships"])

        user = User.objects.create_user(username="leadership_only", account_status="MEMBER", password="test-password")
        self.grant(user, "view_householdleadership")
        self.client.force_login(user)
        response = self.client.get(reverse("organization:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(x["title"], x["url"]) for x in response.context["areas"]],
            [("Households", reverse("organization:household_leadership_manage"))],
        )
        response = self.client.get(reverse("organization:household_leadership_manage"))
        self.assertEqual([t["title"] for t in response.context["tabs"]], ["Leadership"])
        self.assertEqual(self.client.get(reverse("organization:household_manage")).status_code, 403)

    def test_audit_failure_rolls_back_leadership_appointment(self):
        from unittest.mock import patch

        url = reverse("organization:household_leadership_manage")
        with patch(
            "organization.views.record_audit_event",
            side_effect=RuntimeError("Audit unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(url + "?assignment=create", self.appointment_data())

        self.assertFalse(HouseholdLeadership.objects.exists())

    def test_invalid_appointment_does_not_write_record_or_audit(self):
        url = reverse("organization:household_leadership_manage")
        data = self.appointment_data()
        data["leadership_type"] = ""
        before = self.audit(AuditLog.Action.ASSIGN).count()
        response = self.client.post(url + "?assignment=create", data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("leadership_type", response.context["assignment_form"].errors)
        self.assertFalse(HouseholdLeadership.objects.exists())
        self.assertEqual(self.audit(AuditLog.Action.ASSIGN).count(), before)

    def test_leadership_history_is_paginated(self):
        HouseholdLeadership.objects.bulk_create([
            HouseholdLeadership(
                user=self.member, household=self.household,
                leadership_type=self.leadership_type,
                started_at=self.today - timedelta(days=50 - day),
                ended_at=self.today - timedelta(days=49 - day),
                changed_by=self.admin,
            )
            for day in range(26)
        ])
        url = reverse("organization:household_leadership_manage")
        response = self.client.get(url)
        self.assertEqual(len(response.context["assignment_history"]), 25)
        self.assertEqual(len(self.client.get(url, {
            "history_page": 2,
        }).context["assignment_history"]), 1)


class MemberChoiceTests(OrganizationFixtures):
    FORMS = (
        CitizenshipAssignmentForm,
        SocialRankAssignmentForm,
        OfficeAssignmentForm,
        GovernanceMembershipForm,
        OrderMembershipForm,
        HouseholdMembershipForm,
        HouseholdLeadershipAssignmentForm,
        GroupMembershipForm,
    )

    def test_all_eight_dropdowns_show_name_username_and_sort_by_name(self):
        for form_class in self.FORMS:
            with self.subTest(form=form_class.__name__):
                form = form_class()
                choices = list(form.fields["user"].widget.choices)
                choices = [(value, str(label)) for value, label in choices if value]
                labels = [label for _, label in choices]
                self.assertIn("Astrid Weaver (@org_member_two)", labels)
                self.assertIn("Zora Weaver (@org_member_one)", labels)
                self.assertIn("Mira Fallback (@org_member_three)", labels)
                self.assertLess(
                    labels.index("Astrid Weaver (@org_member_two)"),
                    labels.index("Mira Fallback (@org_member_three)"),
                )
                self.assertLess(
                    labels.index("Mira Fallback (@org_member_three)"),
                    labels.index("Zora Weaver (@org_member_one)"),
                )
                displayed_names = [label.rsplit(" (@", 1)[0].casefold() for label in labels]
                self.assertEqual(displayed_names, sorted(displayed_names))

    def test_user_name_fallbacks_are_used_when_eldvatten_name_is_missing(self):
        other = User.objects.create_user(username="fallback_username", account_status="MEMBER", password="test-password")
        choices = {str(value): str(label) for value, label in GroupMembershipForm().fields["user"].choices}
        self.assertEqual(choices[str(other.pk)], "fallback_username (@fallback_username)")
        self.assertEqual(choices[str(self.third_member.pk)], "Mira Fallback (@org_member_three)")


class OrganizationModelConstraintTests(OrganizationFixtures):
    def test_duplicate_active_group_membership_fails_at_database(self):
        GroupMembership.objects.create(
            user=self.member, community_group=self.group, started_at=self.today,
            changed_by=self.admin,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                GroupMembership.objects.create(
                    user=self.member, community_group=self.group,
                    started_at=self.today, changed_by=self.admin,
                )

    def test_historical_group_membership_does_not_block_new_current_membership(self):
        GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today - timedelta(days=20),
            ended_at=self.today - timedelta(days=10), changed_by=self.admin,
        )
        GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today, changed_by=self.admin,
        )
        self.assertEqual(GroupMembership.objects.filter(user=self.member, community_group=self.group).count(), 2)

    def test_duplicate_active_household_leadership_fails_at_database(self):
        HouseholdLeadership.objects.create(
            user=self.member, household=self.household,
            leadership_type=self.leadership_type,
            started_at=self.today, changed_by=self.admin,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                HouseholdLeadership.objects.create(
                    user=self.member, household=self.household,
                    leadership_type=self.leadership_type,
                    started_at=self.today, changed_by=self.admin,
                )

    def test_order_membership_model_validates_rank_policy(self):
        unranked = OrderMembership(
            user=self.member, order=self.unranked_order, order_rank=self.order_rank,
            started_at=self.today, changed_by=self.admin,
        )
        ranked = OrderMembership(
            user=self.other_member, order=self.ranked_order,
            started_at=self.today, changed_by=self.admin,
        )
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            unranked.full_clean()
        with self.assertRaises(ValidationError):
            ranked.full_clean()


class HistoricalAssignmentDateIntegrityTests(OrganizationFixtures):
    def assignment_cases(self):
        return (
            (
                CitizenshipRecord,
                {
                    "user": self.member,
                    "citizenship_class": self.citizenship,
                    "chapter": self.chapter,
                },
            ),
            (
                UserSocialRank,
                {"user": self.member, "social_rank": self.social_rank},
            ),
            (
                UserOffice,
                {
                    "user": self.member,
                    "office": self.office,
                    "chapter": self.chapter,
                },
            ),
            (
                HouseholdMembership,
                {"user": self.member, "household": self.household},
            ),
            (
                HouseholdLeadership,
                {
                    "user": self.member,
                    "household": self.household,
                    "leadership_type": self.leadership_type,
                },
            ),
            (
                GovernanceMembership,
                {"user": self.member, "governance_body": self.governance},
            ),
            (
                OrderMembership,
                {"user": self.member, "order": self.unranked_order},
            ),
            (
                GroupMembership,
                {"user": self.member, "community_group": self.group},
            ),
            (
                InitiateSponsorship,
                {
                    "initiate": self.member,
                    "sponsor": self.other_member,
                    "sponsor_type": InitiateSponsorship.SponsorType.PRIMARY,
                },
            ),
        )

    def test_ongoing_assignments_allow_empty_end_dates(self):
        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                assignment = model(
                    **fields,
                    started_at=self.today,
                    changed_by=self.admin,
                )
                assignment.full_clean()
                assignment.save()
                self.assertIsNone(assignment.ended_at)

    def test_same_day_end_dates_are_valid(self):
        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                assignment = model(
                    **fields,
                    started_at=self.today,
                    ended_at=self.today,
                    changed_by=self.admin,
                )
                assignment.full_clean()
                assignment.save()
                self.assertEqual(assignment.ended_at, assignment.started_at)

    def test_future_dated_assignments_remain_valid(self):
        future = self.today + timedelta(days=7)
        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                assignment = model(
                    **fields,
                    started_at=future,
                    changed_by=self.admin,
                )
                assignment.full_clean()
                assignment.save()
                self.assertEqual(assignment.started_at, future)

    def test_invalid_date_ranges_fail_model_validation(self):
        from django.core.exceptions import ValidationError

        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                assignment = model(
                    **fields,
                    started_at=self.today,
                    ended_at=self.today - timedelta(days=1),
                    changed_by=self.admin,
                )
                with self.assertRaises(ValidationError) as context:
                    assignment.full_clean()
                self.assertIn("ended_at", context.exception.message_dict)
                self.assertFalse(model.objects.filter(**fields).exists())

    def test_invalid_date_ranges_fail_database_constraints(self):
        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        model.objects.create(
                            **fields,
                            started_at=self.today,
                            ended_at=self.today - timedelta(days=1),
                            changed_by=self.admin,
                        )
                self.assertFalse(model.objects.filter(**fields).exists())

    def test_invalid_date_updates_fail_database_constraints(self):
        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                assignment = model.objects.create(
                    **fields,
                    started_at=self.today,
                    ended_at=self.today + timedelta(days=1),
                    changed_by=self.admin,
                )
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        model.objects.filter(pk=assignment.pk).update(
                            ended_at=self.today - timedelta(days=1),
                        )
                assignment.refresh_from_db()
                self.assertEqual(
                    assignment.ended_at,
                    self.today + timedelta(days=1),
                )

    def test_invalid_dates_are_rejected_by_django_model_forms(self):
        from django.forms import modelform_factory

        for model, fields in self.assignment_cases():
            with self.subTest(model=model.__name__):
                form_class = modelform_factory(model, fields="__all__")
                data = {
                    name: value.pk if hasattr(value, "pk") else value
                    for name, value in fields.items()
                }
                data.update({
                    "started_at": self.today.isoformat(),
                    "ended_at": (
                        self.today - timedelta(days=1)
                    ).isoformat(),
                    "changed_by": self.admin.pk,
                })
                form = form_class(data=data)
                self.assertFalse(form.is_valid())
                self.assertIn("ended_at", form.errors)


class SponsorshipManagementTests(OrganizationFixtures):
    def sponsorship_data(
        self, *, initiate=None, sponsor=None, sponsor_type="PRIMARY",
        started_at=None, notes="Sponsorship note",
    ):
        return {
            "operation": "assign",
            "initiate": (initiate or self.member).pk,
            "sponsor": (sponsor or self.other_member).pk,
            "sponsor_type": sponsor_type,
            "started_at": (started_at or self.today).isoformat(),
            "notes": notes,
        }

    def create_sponsorship(
        self, *, initiate=None, sponsor=None, sponsor_type="PRIMARY",
        started_at=None, ended_at=None,
    ):
        return InitiateSponsorship.objects.create(
            initiate=initiate or self.member,
            sponsor=sponsor or self.other_member,
            sponsor_type=sponsor_type,
            started_at=started_at or self.today,
            ended_at=ended_at,
            changed_by=self.admin,
        )

    def test_superuser_can_open_sponsorship_page(self):
        response = self.client.get(reverse("organization:sponsorship_manage"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response, "administration/organization_manage.html",
        )
        self.assertTrue(response.context["can_assign"])
        self.assertTrue(response.context["can_end"])

    def test_sponsorship_uses_shared_assignment_layout_without_definition_table(self):
        self.create_sponsorship()
        response = self.client.get(reverse("organization:sponsorship_manage"))
        self.assertTemplateUsed(response, "administration/organization_manage.html")
        self.assertTrue(response.context["assignments_only"])
        self.assertContains(response, "Current Sponsorships")
        self.assertContains(response, "Sponsorship History")
        self.assertContains(response, "Initiate")
        self.assertContains(response, "Sponsor")
        self.assertContains(response, "Primary")
        self.assertContains(response, "Astrid Weaver")
        self.assertNotContains(response, 'id="organization-records-heading"')

    def test_sponsorship_filter_uses_type_parameter_on_shared_template(self):
        response = self.client.get(
            reverse("organization:sponsorship_manage"), {"type": "SECONDARY"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="type"')
        self.assertContains(response, 'value="SECONDARY"')
        self.assertTrue(response.context["status_filters"][1]["selected"])
        self.assertContains(response, "Initiate or sponsor")

    def test_add_primary_sponsorship_and_audit(self):
        url = reverse("organization:sponsorship_manage")
        response = self.client.post(
            url + "?assignment=create", self.sponsorship_data(),
        )
        self.assertRedirects(response, url)
        record = InitiateSponsorship.objects.get(initiate=self.member)
        self.assertEqual(record.sponsor, self.other_member)
        self.assertEqual(record.sponsor_type, "PRIMARY")
        self.assertEqual(record.notes, "Sponsorship note")
        self.assertEqual(record.changed_by, self.admin)
        self.assertIsNone(record.ended_at)
        event = self.audit(AuditLog.Action.ASSIGN, record.pk).get()
        self.assertEqual(event.target_type, InitiateSponsorship._meta.verbose_name)
        self.assertEqual(event.new_value["initiate_id"], self.member.pk)
        self.assertEqual(event.new_value["sponsor_id"], self.other_member.pk)
        self.assertEqual(event.new_value["sponsor_type"], "PRIMARY")
        self.assertEqual(event.new_value["started_at"], self.today.isoformat())

    def test_primary_and_secondary_can_coexist(self):
        url = reverse("organization:sponsorship_manage")
        for sponsor_type, sponsor in (
            ("PRIMARY", self.other_member),
            ("SECONDARY", self.third_member),
        ):
            self.assertRedirects(self.client.post(
                url, self.sponsorship_data(
                    sponsor_type=sponsor_type, sponsor=sponsor,
                ),
            ), url)
        self.assertEqual(
            InitiateSponsorship.objects.filter(
                initiate=self.member, ended_at__isnull=True,
            ).count(), 2,
        )

    def test_same_sponsor_can_fill_both_types(self):
        url = reverse("organization:sponsorship_manage")
        for sponsor_type in ("PRIMARY", "SECONDARY"):
            self.assertRedirects(self.client.post(
                url, self.sponsorship_data(sponsor_type=sponsor_type),
            ), url)
        self.assertEqual(InitiateSponsorship.objects.count(), 2)

    def test_sponsor_can_support_multiple_initiates(self):
        url = reverse("organization:sponsorship_manage")
        for initiate in (self.member, self.third_member):
            self.assertRedirects(self.client.post(
                url, self.sponsorship_data(initiate=initiate),
            ), url)
        self.assertEqual(InitiateSponsorship.objects.count(), 2)

    def test_cannot_sponsor_self(self):
        url = reverse("organization:sponsorship_manage")
        response = self.client.post(
            url, self.sponsorship_data(sponsor=self.member),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("sponsor", response.context["assignment_form"].errors)
        self.assertFalse(InitiateSponsorship.objects.exists())
        self.assertFalse(self.audit(AuditLog.Action.ASSIGN).exists())

    def test_duplicate_active_type_rejected_even_with_different_sponsor(self):
        url = reverse("organization:sponsorship_manage")
        self.create_sponsorship()
        response = self.client.post(
            url, self.sponsorship_data(sponsor=self.third_member),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("sponsor_type", response.context["assignment_form"].errors)
        self.assertEqual(InitiateSponsorship.objects.count(), 1)
        self.assertFalse(self.audit(AuditLog.Action.ASSIGN).exists())

    def test_end_sponsorship_preserves_history_and_audits(self):
        record = self.create_sponsorship()
        url = reverse("organization:sponsorship_manage")
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": record.pk,
        }), url)
        record.refresh_from_db()
        self.assertEqual(record.ended_at, self.today)
        self.assertTrue(InitiateSponsorship.objects.filter(pk=record.pk).exists())
        audit = self.audit(AuditLog.Action.REMOVE, record.pk).get()
        self.assertEqual(audit.old_value["ended_at"], None)
        self.assertEqual(audit.new_value["ended_at"], self.today.isoformat())
        response = self.client.get(url)
        self.assertFalse(response.context["current_sponsorships"])
        self.assertEqual(response.context["sponsorship_history"][0]["id"], record.pk)

    def test_new_sponsor_allowed_after_prior_sponsorship_ended(self):
        record = self.create_sponsorship(
            started_at=self.today - timedelta(days=3),
            ended_at=self.today - timedelta(days=1),
        )
        url = reverse("organization:sponsorship_manage")
        self.assertRedirects(self.client.post(
            url, self.sponsorship_data(sponsor=self.third_member),
        ), url)
        self.assertEqual(InitiateSponsorship.objects.count(), 2)
        self.assertEqual(InitiateSponsorship.objects.filter(
            initiate=self.member, sponsor_type="PRIMARY", ended_at__isnull=True,
        ).count(), 1)
        self.assertTrue(InitiateSponsorship.objects.filter(pk=record.pk).exists())

    def test_ending_record_twice_returns_404(self):
        record = self.create_sponsorship(ended_at=self.today)
        response = self.client.post(reverse("organization:sponsorship_manage"), {
            "operation": "end", "assignment_id": record.pk,
        })
        self.assertEqual(response.status_code, 404)
        self.assertTrue(InitiateSponsorship.objects.filter(pk=record.pk).exists())

    def test_future_dated_sponsorship_cannot_be_ended_yet(self):
        record = self.create_sponsorship(
            started_at=self.today + timedelta(days=5),
        )
        url = reverse("organization:sponsorship_manage")
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": record.pk,
        }), url)
        record.refresh_from_db()
        self.assertIsNone(record.ended_at)
        self.assertFalse(self.audit(AuditLog.Action.REMOVE, record.pk).exists())

    def test_invalid_assignments_do_not_create_records_or_audits(self):
        url = reverse("organization:sponsorship_manage")
        for key, value in (
            ("sponsor_type", "NONEXISTENT"),
            ("sponsor", ""),
            ("initiate", ""),
        ):
            with self.subTest(key=key):
                data = self.sponsorship_data()
                data[key] = value
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 200)
                self.assertIn(key, response.context["assignment_form"].errors)
                self.assertFalse(InitiateSponsorship.objects.exists())
                self.assertFalse(self.audit(AuditLog.Action.ASSIGN).exists())

    def test_missing_or_invalid_end_identifier_returns_404(self):
        url = reverse("organization:sponsorship_manage")
        for assignment_id in ("", "not-a-number", "99999999"):
            with self.subTest(assignment_id=assignment_id):
                response = self.client.post(url, {
                    "operation": "end", "assignment_id": assignment_id,
                })
                self.assertEqual(response.status_code, 404)

    def test_unknown_operation_is_forbidden(self):
        url = reverse("organization:sponsorship_manage")
        self.assertEqual(self.client.post(url, {"operation": "edit"}).status_code, 403)
        self.assertEqual(self.client.post(url, {}).status_code, 403)

    def test_view_only_role_can_see_records_but_not_change_them(self):
        record = self.create_sponsorship()
        self.grant(self.third_member, "view_initiatesponsorship")
        self.client.force_login(self.third_member)
        url = reverse("organization:sponsorship_manage")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_assign"])
        self.assertFalse(response.context["can_end"])
        self.assertContains(response, "Zora Weaver")
        self.assertEqual(self.client.get(url + "?assignment=create").status_code, 403)
        self.assertEqual(self.client.post(url, self.sponsorship_data()).status_code, 403)
        self.assertEqual(self.client.post(url, {
            "operation": "end", "assignment_id": record.pk,
        }).status_code, 403)

    def test_add_only_role_can_record_but_not_end(self):
        self.grant(self.third_member, "add_initiatesponsorship")
        self.client.force_login(self.third_member)
        url = reverse("organization:sponsorship_manage")
        self.assertTrue(self.client.get(url).context["can_assign"])
        self.assertRedirects(self.client.post(url, self.sponsorship_data()), url)
        record = InitiateSponsorship.objects.get(initiate=self.member)
        self.assertEqual(self.client.post(url, {
            "operation": "end", "assignment_id": record.pk,
        }).status_code, 403)
        record.refresh_from_db()
        self.assertIsNone(record.ended_at)

    def test_change_only_role_can_end_but_not_assign(self):
        record = self.create_sponsorship()
        self.grant(self.third_member, "change_initiatesponsorship")
        self.client.force_login(self.third_member)
        url = reverse("organization:sponsorship_manage")
        self.assertFalse(self.client.get(url).context["can_assign"])
        self.assertEqual(self.client.get(url + "?assignment=create").status_code, 403)
        self.assertEqual(self.client.post(url, self.sponsorship_data()).status_code, 403)
        self.assertRedirects(self.client.post(url, {
            "operation": "end", "assignment_id": record.pk,
        }), url)
        record.refresh_from_db()
        self.assertEqual(record.ended_at, self.today)

    def test_delete_only_role_cannot_access_or_navigate(self):
        self.grant(self.third_member, "delete_initiatesponsorship")
        self.client.force_login(self.third_member)
        self.assertEqual(self.client.get(reverse("organization:index")).status_code, 403)
        self.assertEqual(self.client.get(reverse("organization:sponsorship_manage")).status_code, 403)

    def test_single_permission_exposes_only_sponsorship_area(self):
        self.grant(self.third_member, "view_initiatesponsorship")
        self.client.force_login(self.third_member)
        response = self.client.get(reverse("organization:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(area["title"], area["url"]) for area in response.context["areas"]],
            [("Initiate Sponsorships", reverse("organization:sponsorship_manage"))],
        )
        admin_index = self.client.get(reverse("administration:index"))
        self.assertContains(admin_index, "Organization")

    def test_search_initiate_and_sponsor_names(self):
        self.create_sponsorship()
        self.create_sponsorship(
            initiate=self.third_member, sponsor=self.member,
            sponsor_type="SECONDARY",
        )
        url = reverse("organization:sponsorship_manage")
        response = self.client.get(url, {"search": "astrid"})
        self.assertEqual(response.context["current_page"].paginator.count, 1)
        self.assertEqual(response.context["current_sponsorships"][0]["sponsor"], "Astrid Weaver")
        response = self.client.get(url, {"search": "mira"})
        self.assertEqual(response.context["current_page"].paginator.count, 1)
        self.assertEqual(response.context["current_sponsorships"][0]["initiate"], "Mira Fallback")

    def test_sponsor_type_filter_preserves_original_history(self):
        primary = self.create_sponsorship(ended_at=self.today)
        secondary = self.create_sponsorship(
            sponsor=self.third_member, sponsor_type="SECONDARY",
        )
        url = reverse("organization:sponsorship_manage")
        response = self.client.get(url, {"type": "PRIMARY"})
        self.assertEqual([item["id"] for item in response.context["sponsorship_history"]], [primary.pk])
        self.assertEqual(response.context["current_sponsorships"], [])
        response = self.client.get(url, {"type": "SECONDARY"})
        self.assertEqual([item["id"] for item in response.context["current_sponsorships"]], [secondary.pk])
        response = self.client.get(url, {"type": "INVALID"})
        self.assertEqual(response.context["selected_type"], "")
        self.assertEqual(response.context["current_page"].paginator.count, 1)

    def test_current_and_historical_pagination(self):
        initiates = [
            User.objects.create_user(username=f"sponsored_user_{i}", account_status="MEMBER", password="test-password")
            for i in range(26)
        ]
        InitiateSponsorship.objects.bulk_create([
            InitiateSponsorship(
                initiate=person, sponsor=self.admin,
                sponsor_type="PRIMARY", started_at=self.today,
                changed_by=self.admin,
            ) for person in initiates
        ])
        InitiateSponsorship.objects.bulk_create([
            InitiateSponsorship(
                initiate=person, sponsor=self.other_member,
                sponsor_type="SECONDARY", started_at=self.today-timedelta(days=5),
                ended_at=self.today-timedelta(days=1), changed_by=self.admin,
            ) for person in initiates
        ])
        url = reverse("organization:sponsorship_manage")
        first = self.client.get(url)
        self.assertEqual(len(first.context["current_sponsorships"]), 25)
        self.assertEqual(len(first.context["sponsorship_history"]), 25)
        self.assertEqual(len(self.client.get(url, {"current_page": 2}).context["current_sponsorships"]), 1)
        self.assertEqual(len(self.client.get(url, {"history_page": 2}).context["sponsorship_history"]), 1)

    def test_both_selectors_show_community_names_and_usernames(self):
        form = InitiateSponsorshipForm()
        for key in ("initiate", "sponsor"):
            with self.subTest(field=key):
                labels = [str(label) for value, label in form.fields[key].choices if value]
                self.assertIn("Astrid Weaver (@org_member_two)", labels)
                self.assertIn("Zora Weaver (@org_member_one)", labels)
                self.assertLess(
                    labels.index("Astrid Weaver (@org_member_two)"),
                    labels.index("Zora Weaver (@org_member_one)"),
                )

    def test_audit_failure_rolls_back_new_sponsorship(self):
        from unittest.mock import patch
        url = reverse("organization:sponsorship_manage")
        with patch(
            "organization.views.record_audit_event",
            side_effect=RuntimeError("Audit unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(url, self.sponsorship_data())
        self.assertFalse(InitiateSponsorship.objects.exists())

    def test_audit_failure_rolls_back_end_sponsorship(self):
        from unittest.mock import patch
        record = self.create_sponsorship()
        url = reverse("organization:sponsorship_manage")
        with patch(
            "organization.views.record_audit_event",
            side_effect=RuntimeError("Audit unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(url, {
                    "operation": "end", "assignment_id": record.pk,
                })
        record.refresh_from_db()
        self.assertIsNone(record.ended_at)

    def test_database_rejects_active_duplicate_sponsor_type(self):
        self.create_sponsorship()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_sponsorship(sponsor=self.third_member)

    def test_database_rejects_self_sponsorship(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_sponsorship(sponsor=self.member)




class RegistryInspectorTests(OrganizationFixtures):
    """Shared Registry & Inspector UI: selection is read-only and permission-aware."""

    MANAGEMENT_ROUTES = (
        "chapter_manage", "chapter_status_manage", "household_manage",
        "household_leadership_manage", "citizenship_manage",
        "social_rank_manage", "office_manage", "governance_manage",
        "order_manage", "order_rank_manage", "community_group_manage",
        "sponsorship_manage",
    )

    def test_all_management_pages_render_registry_without_changing_global_shell(self):
        for route in self.MANAGEMENT_ROUTES:
            with self.subTest(route=route):
                response = self.client.get(reverse(f"organization:{route}"))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "administration/organization_manage.html")
                self.assertContains(response, 'class="organization-registry-layout"')
                self.assertContains(response, 'id="organization-inspector"')
                self.assertContains(response, 'class="administration-breadcrumb"')
                self.assertContains(response, "Organization management")

    def test_selecting_household_scopes_current_member_list_and_counts(self):
        second_household = Household.objects.create(name="Another Household")
        HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        HouseholdMembership.objects.create(
            user=self.other_member, household=second_household,
            started_at=self.today, changed_by=self.admin,
        )
        url = reverse("organization:household_manage")
        response = self.client.get(url, {"selected": self.household.pk})
        self.assertEqual(response.context["inspector"]["name"], self.household.name)
        members = response.context["inspector"]["groups"][0]["current"]
        self.assertEqual([member["name"] for member in members], [self.member.community_name])
        self.assertEqual(
            {row["name"]: row["count"] for row in response.context["registry"]["items"]},
            {self.household.name: 1, second_household.name: 1},
        )
        self.assertContains(response, 'aria-current="true"')
        # The inspector must not show another household's members.
        content = response.content.decode().split('id="organization-inspector"', 1)[1]
        self.assertIn(self.member.community_name, content)
        self.assertNotIn(self.other_member.community_name, content)

    def test_household_history_is_scoped_and_collapsible(self):
        second_household = Household.objects.create(name="Other House")
        HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today - timedelta(days=5), ended_at=self.today,
            changed_by=self.admin,
        )
        HouseholdMembership.objects.create(
            user=self.other_member, household=second_household,
            started_at=self.today - timedelta(days=5), ended_at=self.today,
            changed_by=self.admin,
        )
        response = self.client.get(reverse("organization:household_manage"), {
            "selected": self.household.pk,
        })
        groups = response.context["inspector"]["groups"]
        self.assertEqual(groups[0]["history_count"], 1)
        self.assertEqual(groups[0]["history"][0]["name"], self.member.community_name)
        self.assertContains(response, "Membership History")
        self.assertContains(response, '<details class="organization-registry-history"')

    def test_explicit_invalid_selection_does_not_fall_back_to_first_record(self):
        url = reverse("organization:household_manage")
        for value in ("not-a-number", "99999999", "-1"):
            with self.subTest(value=value):
                response = self.client.get(url, {"selected": value})
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.context["inspector"])
                self.assertContains(response, "No record selected")

    def test_add_member_form_preselects_inspected_household(self):
        response = self.client.get(reverse("organization:household_manage"), {
            "selected": self.household.pk, "assignment": "create",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["assignment_form"].initial["household"],
            self.household.pk,
        )
        self.assertContains(response, 'id="assignment-form"')

    def test_explicit_selected_parameter_is_kept_after_audited_add(self):
        url = reverse("organization:household_manage")
        response = self.client.post(
            url + f"?assignment=create&selected={self.household.pk}",
            {
                "operation": "assign", "user": self.member.pk,
                "household": self.household.pk,
                "started_at": self.today.isoformat(),
            },
        )
        self.assertRedirects(response, url + f"?selected={self.household.pk}")
        self.assertTrue(HouseholdMembership.objects.filter(
            user=self.member, household=self.household,
        ).exists())
        self.assertEqual(self.audit(AuditLog.Action.ASSIGN).count(), 1)

    def test_household_membership_read_only_user_cannot_end_records(self):
        HouseholdMembership.objects.create(
            user=self.member, household=self.household,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.other_member, "view_householdmembership")
        self.client.force_login(self.other_member)
        response = self.client.get(reverse("organization:household_manage"), {
            "selected": self.household.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["inspector"]["groups"][0]["current_count"], 1)
        self.assertFalse(response.context["inspector"]["groups"][0]["can_end"])
        self.assertNotContains(response, 'name="operation" value="end"')

    def test_definition_only_viewer_cannot_inspect_member_names(self):
        GroupMembership.objects.create(
            user=self.member, community_group=self.group,
            started_at=self.today, changed_by=self.admin,
        )
        self.grant(self.other_member, "view_communitygroup")
        self.client.force_login(self.other_member)
        response = self.client.get(reverse("organization:community_group_manage"), {
            "selected": self.group.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["inspector"]["groups"], [])
        self.assertNotContains(response, self.member.community_name)

    def test_inspector_current_relationships_paginate_25_per_selection(self):
        users = [
            User.objects.create_user(username=f"reg_member_{index:02}", account_status="MEMBER")
            for index in range(27)
        ]
        HouseholdMembership.objects.bulk_create([
            HouseholdMembership(
                user=user, household=self.household,
                started_at=self.today, changed_by=self.admin,
            ) for user in users
        ])
        url = reverse("organization:household_manage")
        first = self.client.get(url, {"selected": self.household.pk})
        group = first.context["inspector"]["groups"][0]
        self.assertEqual(group["current_count"], 27)
        self.assertEqual(len(group["current"]), 25)
        second = self.client.get(url, {
            "selected": self.household.pk, "reg_0_current": 2,
        })
        self.assertEqual(len(second.context["inspector"]["groups"][0]["current"]), 2)

    def test_chapter_relationships_respect_independent_permissions(self):
        CitizenshipRecord.objects.create(
            user=self.member, chapter=self.chapter,
            citizenship_class=self.citizenship, started_at=self.today,
            changed_by=self.admin,
        )
        UserOffice.objects.create(
            user=self.other_member, chapter=self.chapter,
            office=self.office, started_at=self.today,
            changed_by=self.admin,
        )
        self.grant(self.third_member, "view_chapter", "view_citizenshiprecord")
        self.client.force_login(self.third_member)
        response = self.client.get(reverse("organization:chapter_manage"), {
            "selected": self.chapter.pk,
        })
        groups = response.context["inspector"]["groups"]
        self.assertEqual([group["title"] for group in groups], ["Citizens"])
        self.assertContains(response, self.member.community_name)
        self.assertNotContains(response, self.other_member.community_name)

    def test_sponsorship_register_selects_initiates_and_preserves_search(self):
        InitiateSponsorship.objects.create(
            initiate=self.member, sponsor=self.admin,
            sponsor_type="PRIMARY", started_at=self.today, changed_by=self.admin,
        )
        InitiateSponsorship.objects.create(
            initiate=self.other_member, sponsor=self.admin,
            sponsor_type="SECONDARY", started_at=self.today, changed_by=self.admin,
        )
        url = reverse("organization:sponsorship_manage")
        response = self.client.get(url, {
            "selected": self.member.pk, "type": "PRIMARY",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["registry"]["count"], 1)
        self.assertEqual(response.context["inspector"]["name"], self.member.community_name)
        self.assertEqual(response.context["inspector"]["groups"][0]["current_count"], 1)
        self.assertNotContains(response, self.other_member.community_name)

    def test_selected_record_and_filters_survive_form_navigation_on_later_page(self):
        extra = [Household(name=f"ZZ House {index:02}") for index in range(26)]
        Household.objects.bulk_create(extra)
        later = Household.objects.order_by("name", "pk")[25]
        url = reverse("organization:household_manage")
        response = self.client.get(url, {
            "page": 2, "selected": later.pk, "assignment": "create",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["inspector"]["id"], later.pk)
        self.assertEqual(response.context["assignment_form"].initial["household"], later.pk)
        self.assertIn("page=2", response.context["registry_assignment_form_action"])
        self.assertIn(f"selected={later.pk}", response.context["registry_assignment_form_action"])