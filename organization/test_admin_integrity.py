from datetime import timedelta
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from audit.services import record_audit_event

from .admin import HistoricalAssignmentAdmin
from .models import (
    CitizenshipRecord,
    CommunityGroup,
    GovernanceMembership,
    GroupMembership,
    HouseholdLeadership,
    HouseholdMembership,
    InitiateSponsorship,
    OrderMembership,
    UserOffice,
    UserSocialRank,
)


User = get_user_model()


class OrganizationAdminIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_user = User.objects.create_superuser(
            username="organization_admin_integrity",
            email="organization_admin_integrity@example.test",
            password="test-password",
        )
        cls.member = User.objects.create_user(
            username="organization_admin_integrity_member",
            password="test-password",
        )

    def setUp(self):
        self.request = RequestFactory().get("/admin/organization/")
        self.request.user = self.admin_user

    def get_admin(self, model):
        return admin.site._registry[model]

    def admin_delete_audits(self):
        return AuditLog.objects.filter(
            action=AuditLog.Action.DELETE,
            source=AuditLog.Source.ADMIN,
            method=AuditLog.Method.MANUAL,
            actor=self.admin_user,
        )

    def test_all_historical_assignments_disallow_admin_deletion(self):
        models = (
            CitizenshipRecord,
            UserSocialRank,
            UserOffice,
            HouseholdMembership,
            HouseholdLeadership,
            GovernanceMembership,
            OrderMembership,
            GroupMembership,
            InitiateSponsorship,
        )

        for model in models:
            with self.subTest(model=model.__name__):
                model_admin = self.get_admin(model)
                self.assertIsInstance(model_admin, HistoricalAssignmentAdmin)
                self.assertFalse(model_admin.has_delete_permission(self.request))
                self.assertNotIn("delete_selected", model_admin.get_actions(self.request))

                with self.assertRaises(PermissionDenied):
                    model_admin.delete_model(self.request, model())

                with self.assertRaises(PermissionDenied):
                    model_admin.delete_queryset(self.request, model.objects.none())

    def test_historical_assignment_delete_url_is_forbidden(self):
        group = CommunityGroup.objects.create(name="Protected history group")
        record = GroupMembership.objects.create(
            user=self.member,
            community_group=group,
            started_at=timezone.localdate() - timedelta(days=1),
            ended_at=timezone.localdate(),
            changed_by=self.admin_user,
        )
        self.client.force_login(self.admin_user)

        url = reverse("admin:organization_groupmembership_delete", args=[record.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.assertTrue(GroupMembership.objects.filter(pk=record.pk).exists())

    def test_historical_assignment_can_be_corrected_and_audited(self):
        group = CommunityGroup.objects.create(name="History correction group")
        record = GroupMembership.objects.create(
            user=self.member,
            community_group=group,
            started_at=timezone.localdate() - timedelta(days=5),
            changed_by=self.admin_user,
        )
        record.ended_at = timezone.localdate()

        self.get_admin(GroupMembership).save_model(
            self.request, record, form=None, change=True,
        )

        record.refresh_from_db()
        self.assertEqual(record.ended_at, timezone.localdate())
        audit = AuditLog.objects.get(
            target_type=GroupMembership._meta.verbose_name,
            target_id=str(record.pk),
            action=AuditLog.Action.UPDATE,
            source=AuditLog.Source.ADMIN,
        )
        self.assertIsNone(audit.old_value["ended_at"])
        self.assertEqual(audit.new_value["ended_at"], timezone.localdate().isoformat())

    def test_single_definition_delete_has_audit_record(self):
        group = CommunityGroup.objects.create(name="Single deletion")
        group_id = group.pk

        self.get_admin(CommunityGroup).delete_model(self.request, group)

        self.assertFalse(CommunityGroup.objects.filter(pk=group_id).exists())
        audit = self.admin_delete_audits().get(target_id=str(group_id))
        self.assertEqual(audit.target_type, CommunityGroup._meta.verbose_name)
        self.assertEqual(audit.old_value["name"], "Single deletion")

    def test_bulk_definition_delete_audits_every_record(self):
        groups = [
            CommunityGroup.objects.create(name="Bulk deletion A"),
            CommunityGroup.objects.create(name="Bulk deletion B"),
        ]
        group_ids = {str(group.pk) for group in groups}

        self.get_admin(CommunityGroup).delete_queryset(
            self.request, CommunityGroup.objects.filter(pk__in=group_ids),
        )

        self.assertFalse(CommunityGroup.objects.filter(pk__in=group_ids).exists())
        self.assertEqual(
            set(self.admin_delete_audits().values_list("target_id", flat=True)),
            group_ids,
        )

    def test_save_rolls_back_if_audit_write_fails(self):
        model_admin = self.get_admin(CommunityGroup)
        group = CommunityGroup(name="Rolled-back creation")

        with patch(
            "organization.admin.record_audit_event",
            side_effect=RuntimeError("Audit unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                model_admin.save_model(self.request, group, form=None, change=False)

        self.assertFalse(CommunityGroup.objects.filter(name=group.name).exists())

    def test_single_delete_rolls_back_if_audit_write_fails(self):
        group = CommunityGroup.objects.create(name="Rolled-back deletion")
        group_id = group.pk

        with patch(
            "organization.admin.record_audit_event",
            side_effect=RuntimeError("Audit unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                self.get_admin(CommunityGroup).delete_model(self.request, group)

        self.assertTrue(CommunityGroup.objects.filter(pk=group_id).exists())

    def test_bulk_delete_rolls_back_all_records_if_audit_fails(self):
        groups = [
            CommunityGroup.objects.create(name="Bulk rollback A"),
            CommunityGroup.objects.create(name="Bulk rollback B"),
        ]
        group_ids = [group.pk for group in groups]
        audit_calls = 0

        def fail_second_audit(*args, **kwargs):
            nonlocal audit_calls
            audit_calls += 1
            if audit_calls == 2:
                raise RuntimeError("Audit unavailable")
            return record_audit_event(*args, **kwargs)

        with patch(
            "organization.admin.record_audit_event",
            side_effect=fail_second_audit,
        ):
            with self.assertRaises(RuntimeError):
                self.get_admin(CommunityGroup).delete_queryset(
                    self.request,
                    CommunityGroup.objects.filter(pk__in=group_ids),
                )

        self.assertEqual(
            CommunityGroup.objects.filter(pk__in=group_ids).count(), 2,
        )
        self.assertFalse(self.admin_delete_audits().exists())
