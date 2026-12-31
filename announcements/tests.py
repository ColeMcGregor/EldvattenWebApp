
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AccountStatus
from audit.models import AuditLog
from notifications.models import Notification, NotificationPreference
from organization.models import (
    CommunityGroup,
    GroupMembership,
    Household,
    HouseholdMembership,
)

from .models import (
    Announcement,
    AnnouncementRecipient,
    AnnouncementTarget,
)
from .services import (
    acknowledge_announcement,
    get_pending_announcements,
    publish_announcement,
    resolve_announcement_recipients,
    set_announcement_active,
    user_can_publish_announcements,
)


User = get_user_model()


class AnnouncementTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            username="announcement_admin",
            email="announcement-admin@example.com",
            password="TestPassword123!",
        )

        cls.member_a = User.objects.create_user(
            username="announcement_member_a",
            password="TestPassword123!",
            account_status=AccountStatus.MEMBER,
        )

        cls.member_b = User.objects.create_user(
            username="announcement_member_b",
            password="TestPassword123!",
            account_status=AccountStatus.MEMBER,
        )

        cls.member_c = User.objects.create_user(
            username="announcement_member_c",
            password="TestPassword123!",
            account_status=AccountStatus.MEMBER,
        )

        cls.pending_member = User.objects.create_user(
            username="announcement_pending",
            password="TestPassword123!",
            account_status=AccountStatus.PENDING,
        )

        cls.inactive_member = User.objects.create_user(
            username="announcement_inactive",
            password="TestPassword123!",
            account_status=AccountStatus.MEMBER,
            is_active=False,
        )

        cls.household = Household.objects.create(
            name="Announcement Test Household",
        )

        cls.group = CommunityGroup.objects.create(
            name="Announcement Test Group",
        )

        today = timezone.localdate()

        # Members A and B belong to the same household.
        for member in (cls.member_a, cls.member_b):
            HouseholdMembership.objects.create(
                user=member,
                household=cls.household,
                started_at=today,
                changed_by=cls.admin,
            )

        # Only member B also belongs to this community group.
        GroupMembership.objects.create(
            user=cls.member_b,
            community_group=cls.group,
            started_at=today,
            changed_by=cls.admin,
        )

    def publish(
        self,
        *,
        audience=Announcement.Audience.ALL_MEMBERS,
        target_rows=None,
        title="Test Announcement",
        body="Please read and acknowledge this announcement.",
        actor=None,
    ):
        return publish_announcement(
            actor=actor if actor is not None else self.admin,
            title=title,
            body=body,
            audience=audience,
            target_rows=target_rows,
        )

    def detail_url(self, announcement):
        return reverse(
            "announcements:detail",
            args=[announcement.pk],
        )

    def acknowledge_url(self, announcement):
        return reverse(
            "announcements:acknowledge",
            args=[announcement.pk],
        )

    def form_data(self, *, audience=None, rows=None):
        if audience is None:
            audience = Announcement.Audience.ALL_MEMBERS

        rows = list(rows or [])

        data = {
            "title": "Published From Form",
            "body": "Announcement submitted through the publishing form.",
            "audience": audience,
            "targets-TOTAL_FORMS": str(max(1, len(rows))),
            "targets-INITIAL_FORMS": "0",
            "targets-MIN_NUM_FORMS": "0",
            "targets-MAX_NUM_FORMS": "1000",
        }

        for index, row in enumerate(rows):
            for field, value in row.items():
                data[f"targets-{index}-{field}"] = str(
                    value.pk if hasattr(value, "pk") else value
                )

        return data


class AnnouncementPublicationTests(AnnouncementTestBase):

    def test_only_active_superusers_can_publish(self):
        self.assertTrue(
            user_can_publish_announcements(self.admin)
        )
        self.assertFalse(
            user_can_publish_announcements(self.member_a)
        )

        self.admin.is_active = False
        self.assertFalse(
            user_can_publish_announcements(self.admin)
        )

    def test_all_members_publication_creates_correct_recipients(self):
        announcement = self.publish()

        recipient_ids = set(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
            ).values_list("user_id", flat=True)
        )

        self.assertEqual(
            recipient_ids,
            {
                self.member_a.pk,
                self.member_b.pk,
                self.member_c.pk,
            },
        )

        self.assertEqual(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
            ).count(),
            3,
        )

    def test_publication_creates_linked_notifications(self):
        announcement = self.publish()

        recipients = list(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
            ).select_related("notification")
        )

        self.assertEqual(len(recipients), 3)

        expected_url = self.detail_url(announcement)
        notification_ids = set()

        for recipient in recipients:
            notification = recipient.notification

            self.assertIsNotNone(notification)
            self.assertEqual(
                notification.user_id,
                recipient.user_id,
            )
            self.assertEqual(
                notification.notification_type,
                Notification.Type.COMMUNITY,
            )
            self.assertEqual(
                notification.source_type,
                "Announcement",
            )
            self.assertEqual(
                notification.source_id,
                str(announcement.pk),
            )
            self.assertEqual(
                notification.target_url,
                expected_url,
            )
            self.assertFalse(notification.is_read)
            self.assertIsNone(recipient.acknowledged_at)

            notification_ids.add(notification.pk)

        self.assertEqual(len(notification_ids), 3)

    def test_notification_preferences_are_respected(self):
        NotificationPreference.objects.create(
            user=self.member_a,
            push_enabled=False,
        )

        announcement = self.publish()

        recipient_a = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        recipient_b = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_b,
        )

        self.assertFalse(
            recipient_a.notification.push_requested
        )

        self.assertTrue(
            recipient_b.notification.push_requested
        )

    def test_publication_creates_audit_record(self):
        announcement = self.publish()

        audit = AuditLog.objects.get(
            action=AuditLog.Action.CREATE,
            target_type="Announcement",
            target_id=str(announcement.pk),
        )

        self.assertEqual(audit.actor, self.admin)
        self.assertEqual(
            audit.new_value["recipient_count"],
            3,
        )
        self.assertEqual(
            audit.new_value["title"],
            announcement.title,
        )

    def test_targeted_household_reaches_only_its_members(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"household": self.household},
            ],
        )

        self.assertEqual(
            resolve_announcement_recipients(announcement),
            {
                self.member_a.pk,
                self.member_b.pk,
            },
        )

        self.assertEqual(
            Notification.objects.filter(
                source_type="Announcement",
                source_id=str(announcement.pk),
            ).count(),
            2,
        )

    def test_selectors_within_one_target_are_intersection(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {
                    "household": self.household,
                    "community_group": self.group,
                },
            ],
        )

        self.assertEqual(
            resolve_announcement_recipients(announcement),
            {self.member_b.pk},
        )

    def test_separate_targets_are_alternatives(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"household": self.household},
                {"user": self.member_c},
            ],
        )

        recipient_ids = set(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
            ).values_list("user_id", flat=True)
        )

        self.assertEqual(
            recipient_ids,
            {
                self.member_a.pk,
                self.member_b.pk,
                self.member_c.pk,
            },
        )

        # A member matching multiple targets still receives
        # only one recipient record.
        self.assertEqual(len(recipient_ids), 3)

    def test_ended_memberships_do_not_match(self):
        membership = HouseholdMembership.objects.get(
            user=self.member_b,
            household=self.household,
        )

        membership.ended_at = timezone.localdate()
        membership.save(update_fields=["ended_at"])

        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"household": self.household},
            ],
        )

        self.assertEqual(
            resolve_announcement_recipients(announcement),
            {self.member_a.pk},
        )

    def test_recipient_snapshot_does_not_change_with_membership(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"household": self.household},
            ],
        )

        original_ids = set(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
            ).values_list("user_id", flat=True)
        )

        HouseholdMembership.objects.create(
            user=self.member_c,
            household=self.household,
            started_at=timezone.localdate(),
            changed_by=self.admin,
        )

        stored_ids = set(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
            ).values_list("user_id", flat=True)
        )

        self.assertEqual(original_ids, stored_ids)
        self.assertNotIn(self.member_c.pk, stored_ids)

    def test_targeted_announcement_requires_targets(self):
        with self.assertRaises(ValidationError):
            self.publish(
                audience=Announcement.Audience.TARGETED,
                target_rows=[],
            )

        self.assertEqual(Announcement.objects.count(), 0)

    def test_all_members_cannot_also_have_targets(self):
        with self.assertRaises(ValidationError):
            self.publish(
                audience=Announcement.Audience.ALL_MEMBERS,
                target_rows=[
                    {"household": self.household},
                ],
            )

        self.assertEqual(Announcement.objects.count(), 0)

    def test_invalid_combined_user_target_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.publish(
                audience=Announcement.Audience.TARGETED,
                target_rows=[
                    {
                        "user": self.member_a,
                        "household": self.household,
                    },
                ],
            )

        self.assertEqual(Announcement.objects.count(), 0)
        self.assertEqual(AnnouncementTarget.objects.count(), 0)

    def test_publication_with_no_eligible_recipients_rolls_back(self):
        with self.assertRaises(ValidationError):
            self.publish(
                audience=Announcement.Audience.TARGETED,
                target_rows=[
                    {"user": self.pending_member},
                ],
            )

        self.assertEqual(Announcement.objects.count(), 0)
        self.assertEqual(AnnouncementTarget.objects.count(), 0)
        self.assertEqual(AnnouncementRecipient.objects.count(), 0)

    def test_regular_member_cannot_publish_via_service(self):
        with self.assertRaises(PermissionDenied):
            self.publish(actor=self.member_a)

        self.assertEqual(Announcement.objects.count(), 0)

    def test_notification_failure_rolls_back_publication(self):
        with patch(
            "announcements.services.create_notifications",
            side_effect=RuntimeError("Notification failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.publish()

        self.assertEqual(Announcement.objects.count(), 0)
        self.assertEqual(AnnouncementRecipient.objects.count(), 0)
        self.assertEqual(
            AuditLog.objects.filter(
                target_type="Announcement",
            ).count(),
            0,
        )

    def test_incomplete_notification_creation_rolls_back(self):
        with patch(
            "announcements.services.create_notifications",
            return_value=[],
        ):
            with self.assertRaises(RuntimeError):
                self.publish()

        self.assertEqual(Announcement.objects.count(), 0)
        self.assertEqual(AnnouncementRecipient.objects.count(), 0)

    def test_pending_query_excludes_acknowledged_announcements(self):
        first = self.publish(title="First Notice")
        second = self.publish(title="Second Notice")

        acknowledge_announcement(
            announcement_id=first.pk,
            user=self.member_a,
        )

        pending_ids = set(
            get_pending_announcements(
                self.member_a
            ).values_list("announcement_id", flat=True)
        )

        self.assertEqual(pending_ids, {second.pk})

        # Acknowledgment is individual, not organization-wide.
        other_pending_ids = set(
            get_pending_announcements(
                self.member_b
            ).values_list("announcement_id", flat=True)
        )

        self.assertEqual(
            other_pending_ids,
            {first.pk, second.pk},
        )

    def test_pending_query_excludes_inactive_announcements(self):
        announcement = self.publish()

        announcement.is_active = False
        announcement.save(update_fields=["is_active"])

        self.assertFalse(
            get_pending_announcements(self.member_a).exists()
        )

    def test_pending_or_inactive_accounts_see_no_announcements(self):
        self.publish()

        self.assertFalse(
            get_pending_announcements(self.pending_member).exists()
        )
        self.assertFalse(
            get_pending_announcements(self.inactive_member).exists()
        )


class AnnouncementViewTests(AnnouncementTestBase):

    def test_superuser_can_open_publishing_form(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("announcements:create")
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "announcements/form.html",
        )
        self.assertContains(response, "Publish Announcement")

    def test_regular_member_cannot_open_publishing_form(self):
        self.client.force_login(self.member_a)

        response = self.client.get(
            reverse("announcements:create")
        )

        self.assertEqual(response.status_code, 403)

    def test_regular_member_cannot_publish_via_post(self):
        self.client.force_login(self.member_a)

        response = self.client.post(
            reverse("announcements:create"),
            data=self.form_data(),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Announcement.objects.count(), 0)

    def test_superuser_can_publish_all_members_from_form(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("announcements:create"),
            data=self.form_data(),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Announcement.objects.count(), 1)

        announcement = Announcement.objects.get()

        self.assertRedirects(
            response,
            reverse("announcements:manage_detail", args=[announcement.pk]),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            announcement.recipients.count(),
            3,
        )

    def test_superuser_can_publish_targeted_from_form(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("announcements:create"),
            data=self.form_data(
                audience=Announcement.Audience.TARGETED,
                rows=[
                    {"household": self.household.pk},
                ],
            ),
        )

        self.assertEqual(response.status_code, 302)

        announcement = Announcement.objects.get()

        recipient_ids = set(
            announcement.recipients.values_list(
                "user_id",
                flat=True,
            )
        )

        self.assertEqual(
            recipient_ids,
            {
                self.member_a.pk,
                self.member_b.pk,
            },
        )

    def test_targeted_form_without_targets_is_not_published(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("announcements:create"),
            data=self.form_data(
                audience=Announcement.Audience.TARGETED,
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Announcement.objects.count(), 0)
        self.assertContains(
            response,
            "requires at least one audience target",
        )

    def test_recipient_can_view_detail(self):
        announcement = self.publish()

        self.client.force_login(self.member_a)

        response = self.client.get(
            self.detail_url(announcement)
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "announcements/detail.html",
        )
        self.assertContains(response, announcement.title)
        self.assertContains(
            response,
            "Acknowledge Announcement",
        )

    def test_non_recipient_cannot_view_targeted_detail(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"user": self.member_a},
            ],
        )

        self.client.force_login(self.member_b)

        response = self.client.get(
            self.detail_url(announcement)
        )

        self.assertEqual(response.status_code, 404)

    def test_pending_account_cannot_view_detail(self):
        announcement = self.publish()

        self.client.force_login(self.pending_member)

        response = self.client.get(
            self.detail_url(announcement)
        )

        self.assertEqual(response.status_code, 403)

    def test_superuser_can_view_announcement_without_assignment(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"user": self.member_a},
            ],
        )

        self.client.force_login(self.admin)

        response = self.client.get(
            self.detail_url(announcement)
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, announcement.title)
        self.assertNotContains(
            response,
            "Acknowledge Announcement",
        )

    def test_inactive_announcement_remains_viewable_to_recipient(self):
        announcement = self.publish()

        announcement.is_active = False
        announcement.save(update_fields=["is_active"])

        self.client.force_login(self.member_a)

        response = self.client.get(
            self.detail_url(announcement)
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "no longer active",
        )

    def test_opening_notification_marks_read_but_not_acknowledged(self):
        announcement = self.publish()

        recipient = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        self.client.force_login(self.member_a)

        response = self.client.get(
            reverse(
                "notifications:notification_open",
                args=[recipient.notification_id],
            )
        )

        self.assertRedirects(
            response,
            self.detail_url(announcement),
            fetch_redirect_response=False,
        )

        recipient.refresh_from_db()
        recipient.notification.refresh_from_db()

        self.assertTrue(recipient.notification.is_read)
        self.assertIsNone(recipient.acknowledged_at)

    def test_member_cannot_open_another_members_notification(self):
        announcement = self.publish()

        recipient = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        self.client.force_login(self.member_b)

        response = self.client.get(
            reverse(
                "notifications:notification_open",
                args=[recipient.notification_id],
            )
        )

        self.assertEqual(response.status_code, 404)


class AnnouncementAcknowledgmentTests(AnnouncementTestBase):

    def test_recipient_can_acknowledge(self):
        announcement = self.publish()

        self.client.force_login(self.member_a)

        response = self.client.post(
            self.acknowledge_url(announcement)
        )

        self.assertRedirects(
            response,
            reverse("community:forum_index"),
            fetch_redirect_response=False,
        )

        recipient = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        self.assertIsNotNone(recipient.acknowledged_at)

        self.assertFalse(
            get_pending_announcements(self.member_a).exists()
        )

    def test_acknowledgment_does_not_mark_notification_read(self):
        announcement = self.publish()

        recipient = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        self.assertFalse(recipient.notification.is_read)

        acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )

        recipient.refresh_from_db()
        recipient.notification.refresh_from_db()

        self.assertIsNotNone(recipient.acknowledged_at)
        self.assertFalse(recipient.notification.is_read)

    def test_acknowledgment_is_idempotent(self):
        announcement = self.publish()

        first = acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )

        first_timestamp = first.acknowledged_at

        second = acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )

        self.assertEqual(
            second.acknowledged_at,
            first_timestamp,
        )

        self.assertEqual(
            AnnouncementRecipient.objects.filter(
                announcement=announcement,
                user=self.member_a,
            ).count(),
            1,
        )

    def test_non_recipient_cannot_acknowledge(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"user": self.member_a},
            ],
        )

        self.client.force_login(self.member_b)

        response = self.client.post(
            self.acknowledge_url(announcement)
        )

        self.assertEqual(response.status_code, 403)

    def test_pending_account_cannot_acknowledge(self):
        announcement = self.publish()

        self.client.force_login(self.pending_member)

        response = self.client.post(
            self.acknowledge_url(announcement)
        )

        self.assertEqual(response.status_code, 403)

    def test_inactive_announcement_cannot_be_acknowledged(self):
        announcement = self.publish()

        announcement.is_active = False
        announcement.save(update_fields=["is_active"])

        self.client.force_login(self.member_a)

        response = self.client.post(
            self.acknowledge_url(announcement)
        )

        self.assertEqual(response.status_code, 403)

        recipient = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        self.assertIsNone(recipient.acknowledged_at)

    def test_acknowledgment_requires_post(self):
        announcement = self.publish()

        self.client.force_login(self.member_a)

        response = self.client.get(
            self.acknowledge_url(announcement)
        )

        self.assertEqual(response.status_code, 405)

        recipient = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_a,
        )

        self.assertIsNone(recipient.acknowledged_at)

    def test_acknowledgment_can_return_to_detail(self):
        announcement = self.publish()

        self.client.force_login(self.member_a)

        response = self.client.post(
            self.acknowledge_url(announcement),
            data={"return_to": "detail"},
        )

        self.assertRedirects(
            response,
            self.detail_url(announcement),
            fetch_redirect_response=False,
        )

    def test_acknowledged_detail_displays_timestamp(self):
        announcement = self.publish()

        acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )

        self.client.force_login(self.member_a)

        response = self.client.get(
            self.detail_url(announcement)
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "You acknowledged this announcement",
        )
        self.assertNotContains(
            response,
            "Acknowledge Announcement",
        )

    def test_acknowledgment_does_not_affect_other_recipients(self):
        announcement = self.publish()

        acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )

        recipient_b = AnnouncementRecipient.objects.get(
            announcement=announcement,
            user=self.member_b,
        )

        self.assertIsNone(recipient_b.acknowledged_at)
        self.assertTrue(
            get_pending_announcements(self.member_b).exists()
        )


class AnnouncementManagementTests(AnnouncementTestBase):

    def url(self, name, announcement=None):
        args = [announcement.pk] if announcement else []
        return reverse(f"announcements:{name}", args=args)

    def set_active(self, announcement, is_active):
        return set_announcement_active(
            announcement_id=announcement.pk,
            actor=self.admin,
            is_active=is_active,
        )

    def notification_for(self, announcement, user):
        return announcement.recipients.get(user=user).notification

    def test_history_lists_only_the_members_announcements(self):
        acknowledged = self.publish(title="Earlier Notice")
        inactive = self.publish(title="Withdrawn Notice")
        self.publish(
            title="Someone Elses Notice",
            audience=Announcement.Audience.TARGETED,
            target_rows=[{"user": self.member_b}],
        )
        acknowledge_announcement(
            announcement_id=acknowledged.pk,
            user=self.member_a,
        )
        self.set_active(inactive, False)

        self.client.force_login(self.member_a)
        response = self.client.get(self.url("list"))

        self.assertContains(response, "Earlier Notice")
        self.assertContains(response, "Withdrawn Notice")
        self.assertContains(response, "announcement-status-inactive")
        self.assertNotContains(response, "Someone Elses Notice")
        self.assertNotContains(response, self.url("manage_list"))

    def test_history_empty_state_and_access(self):
        self.assertEqual(self.client.get(self.url("list")).status_code, 302)

        self.client.force_login(self.member_a)
        self.assertContains(
            self.client.get(self.url("list")),
            "You have not received any announcements.",
        )

        self.client.force_login(self.pending_member)
        self.assertEqual(self.client.get(self.url("list")).status_code, 403)

    def test_tavern_sidebar_links_to_history(self):
        self.client.force_login(self.member_a)
        response = self.client.get(reverse("community:forum_index"))

        self.assertContains(response, "My Announcements")
        self.assertNotContains(response, "Manage Announcements")

    def test_members_cannot_manage_announcements(self):
        announcement = self.publish()
        self.client.force_login(self.member_a)

        for url in (self.url("manage_list"), self.url("manage_detail", announcement)):
            self.assertEqual(self.client.get(url).status_code, 403)

        for name in ("deactivate", "reactivate"):
            self.assertEqual(
                self.client.post(self.url(name, announcement)).status_code,
                403,
            )

        with self.assertRaises(PermissionDenied):
            set_announcement_active(
                announcement_id=announcement.pk,
                actor=self.member_a,
                is_active=False,
            )

        announcement.refresh_from_db()
        self.assertTrue(announcement.is_active)

    def test_administration_links_to_management(self):
        self.client.force_login(self.admin)
        section = reverse("administration:section", args=["announcements"])

        self.assertContains(
            self.client.get(reverse("administration:index")),
            section,
        )
        self.assertContains(self.client.get(section), self.url("manage_list"))

        self.member_a.is_staff = True
        self.member_a.save(update_fields=["is_staff"])
        self.client.force_login(self.member_a)
        self.assertEqual(self.client.get(section).status_code, 403)

    def test_manage_list_shows_counts_and_filters(self):
        active = self.publish(title="Current Notice")
        inactive = self.publish(title="Withdrawn Notice")
        acknowledge_announcement(announcement_id=active.pk, user=self.member_a)
        self.set_active(inactive, False)
        self.client.force_login(self.admin)

        response = self.client.get(self.url("manage_list"))
        self.assertContains(response, "1 of 3")
        self.assertContains(response, "0 of 3")

        response = self.client.get(self.url("manage_list"), {"status": "inactive"})
        self.assertContains(response, "Withdrawn Notice")
        self.assertNotContains(response, "Current Notice")

        response = self.client.get(self.url("manage_list"), {"status": "active"})
        self.assertContains(response, "Current Notice")
        self.assertNotContains(response, "Withdrawn Notice")

    def test_manage_detail_reports_recipients(self):
        announcement = self.publish(
            audience=Announcement.Audience.TARGETED,
            target_rows=[
                {"household": self.household, "community_group": self.group},
                {"user": self.member_a},
                {"user": self.member_c},
            ],
        )
        acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )
        User.objects.filter(pk=self.member_b.pk).update(
            account_status=AccountStatus.SUSPENDED,
        )
        self.client.force_login(self.admin)

        response = self.client.get(self.url("manage_detail", announcement))
        report = response.context["report"]

        self.assertContains(response, "1 of 3 acknowledged")
        self.assertContains(
            response,
            "Household: Announcement Test Household and "
            "Community group: Announcement Test Group",
        )
        self.assertContains(response, "No longer an active member")
        self.assertEqual(
            [recipient.user for recipient in report["recipients"]],
            [self.member_c, self.member_b, self.member_a],
        )

    def test_deactivation_keeps_records_and_marks_notifications_read(self):
        announcement = self.publish()
        other = self.publish(title="Other Notice")
        acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )
        self.client.force_login(self.admin)

        response = self.client.post(self.url("deactivate", announcement))
        self.assertRedirects(response, self.url("manage_detail", announcement))

        announcement.refresh_from_db()
        self.assertFalse(announcement.is_active)
        self.assertEqual(announcement.recipients.count(), 3)
        self.assertIsNotNone(
            announcement.recipients.get(user=self.member_a).acknowledged_at
        )

        notification = self.notification_for(announcement, self.member_b)
        self.assertTrue(notification.is_read)
        self.assertIsNotNone(notification.read_at)
        self.assertFalse(self.notification_for(other, self.member_b).is_read)

        audit = AuditLog.objects.get(
            action=AuditLog.Action.ARCHIVE,
            target_type="Announcement",
            target_id=str(announcement.pk),
        )
        self.assertEqual(audit.actor, self.admin)
        self.assertEqual(audit.new_value, {"is_active": False})

    def test_reactivation_restores_only_pending_recipients(self):
        announcement = self.publish()
        acknowledge_announcement(
            announcement_id=announcement.pk,
            user=self.member_a,
        )
        self.set_active(announcement, False)
        notification_count = Notification.objects.count()
        self.client.force_login(self.admin)

        self.client.post(self.url("reactivate", announcement))

        self.assertFalse(get_pending_announcements(self.member_a).exists())
        self.assertTrue(get_pending_announcements(self.member_b).exists())
        self.assertEqual(Notification.objects.count(), notification_count)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.RESTORE,
                target_type="Announcement",
            ).exists()
        )

    def test_repeated_state_change_is_audited_once(self):
        announcement = self.publish()
        self.set_active(announcement, False)
        self.set_active(announcement, False)

        self.assertEqual(
            AuditLog.objects.filter(
                action=AuditLog.Action.ARCHIVE,
                target_type="Announcement",
            ).count(),
            1,
        )

    def test_state_changes_require_post(self):
        announcement = self.publish()
        self.client.force_login(self.admin)

        for name in ("deactivate", "reactivate"):
            self.assertEqual(
                self.client.get(self.url(name, announcement)).status_code,
                405,
            )
