"""Announcement visibility, publishing, and acknowledgment rules."""


from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from accounts.models import AccountStatus, User
from audit.models import AuditLog
from audit.services import record_audit_event
from notifications.models import Notification
from notifications.services import create_notifications
from organization.models import (
    CitizenshipRecord,
    GovernanceMembership,
    GroupMembership,
    HouseholdLeadership,
    HouseholdMembership,
    OrderMembership,
    UserOffice,
    UserSocialRank,
)

from .models import Announcement, AnnouncementRecipient, AnnouncementTarget


def user_can_publish_announcements(user):
    # MVP: only active superusers may publish official announcements.
    """Return whether the user may publish official announcements."""
    return bool(
        user
        and user.is_authenticated
        and user.is_active
        and user.is_superuser
    )


def user_is_approved_member(user):
    """Return whether the user is an active approved member."""
    return bool(
        user
        and user.is_authenticated
        and user.is_active
        and user.account_status == AccountStatus.MEMBER
    )


def _approved_member_ids():
    return set(
        User.objects.filter(
            is_active=True,
            account_status=AccountStatus.MEMBER,
        ).values_list("id", flat=True)
    )


def resolve_announcement_target(target):
    """
    Intersect selectors within one target row.

    Only current organizational assignments and active,
    approved members are eligible.
    """
    user_ids = _approved_member_ids()

    if target.user_id is not None:
        return {target.user_id} & user_ids

    simple_selectors = (
        ("citizenship_class_id", CitizenshipRecord, "citizenship_class_id"),
        ("social_rank_id", UserSocialRank, "social_rank_id"),
        ("chapter_id", CitizenshipRecord, "chapter_id"),
        ("household_id", HouseholdMembership, "household_id"),
        ("governance_body_id", GovernanceMembership, "governance_body_id"),
        ("community_group_id", GroupMembership, "community_group_id"),
    )

    for target_field, record_model, record_field in simple_selectors:
        value_id = getattr(target, target_field)

        if value_id is None:
            continue

        matching_ids = record_model.objects.filter(
            **{record_field: value_id},
            ended_at__isnull=True,
        ).values_list("user_id", flat=True)

        user_ids.intersection_update(matching_ids)

    # Office and chapter must match the same office assignment.
    if target.office_id is not None:
        office_filter = {
            "office_id": target.office_id,
            "ended_at__isnull": True,
        }

        if target.chapter_id is not None:
            office_filter["chapter_id"] = target.chapter_id

        user_ids.intersection_update(
            UserOffice.objects.filter(
                **office_filter
            ).values_list("user_id", flat=True)
        )

    # A rank must belong to the selected Order, if both are set.
    if target.order_id is not None or target.order_rank_id is not None:
        order_filter = {
            "ended_at__isnull": True,
        }

        if target.order_id is not None:
            order_filter["order_id"] = target.order_id

        if target.order_rank_id is not None:
            order_filter["order_rank_id"] = target.order_rank_id

        user_ids.intersection_update(
            OrderMembership.objects.filter(
                **order_filter
            ).values_list("user_id", flat=True)
        )

    # A leadership type may be restricted to a particular household.
    if target.household_leadership_type_id is not None:
        leadership_filter = {
            "leadership_type_id": target.household_leadership_type_id,
            "ended_at__isnull": True,
        }

        if target.household_id is not None:
            leadership_filter["household_id"] = target.household_id

        user_ids.intersection_update(
            HouseholdLeadership.objects.filter(
                **leadership_filter
            ).values_list("user_id", flat=True)
        )

    return user_ids


def resolve_announcement_recipients(announcement):
    """
    Resolve the audience at publication time.

    Multiple target rows are OR alternatives. Within each
    target row, organizational selectors are AND conditions.
    """
    if announcement.audience == Announcement.Audience.ALL_MEMBERS:
        return _approved_member_ids()

    if announcement.audience != Announcement.Audience.TARGETED:
        raise ValidationError("Invalid announcement audience.")

    recipient_ids = set()

    for target in announcement.targets.all():
        recipient_ids.update(
            resolve_announcement_target(target)
        )

    return recipient_ids


def get_pending_announcements(user):
    """
    Return active announcements that the member has not acknowledged.

    Notification read state does not affect this queryset.
    """
    queryset = AnnouncementRecipient.objects.none()

    if not user_is_approved_member(user):
        return queryset

    return (
        AnnouncementRecipient.objects
        .filter(
            user=user,
            acknowledged_at__isnull=True,
            announcement__is_active=True,
        )
        .select_related(
            "announcement",
            "announcement__created_by",
            "notification",
        )
        .order_by(
            "-announcement__published_at",
            "-announcement_id",
        )
    )


def get_member_announcements(user):
    """Return every announcement sent to the member, newest first."""
    if not user_is_approved_member(user):
        return AnnouncementRecipient.objects.none()

    return (
        AnnouncementRecipient.objects
        .filter(user=user)
        .select_related("announcement", "announcement__created_by")
        .order_by("-announcement__published_at", "-announcement_id")
    )


def get_managed_announcements(user):
    """Return all announcements with acknowledgment counts."""
    if not user_can_publish_announcements(user):
        raise PermissionDenied(
            "Only administrators can manage announcements."
        )

    return (
        Announcement.objects
        .select_related("created_by")
        .annotate(
            recipient_count=Count("recipients"),
            acknowledged_count=Count(
                "recipients",
                filter=Q(recipients__acknowledged_at__isnull=False),
            ),
        )
        .order_by("-published_at", "-id")
    )


def get_announcement_report(announcement):
    """
    Describe the audience and recipients of an announcement.

    Recipients who still need to acknowledge are listed first,
    followed by former members and then those who acknowledged.
    """
    audience = []

    for target in announcement.targets.select_related(
        *AnnouncementTarget.SELECTOR_FIELDS
    ).order_by("id"):
        if target.user_id is not None:
            audience.append(target.user.community_name)
            continue

        audience.append(
            " and ".join(
                f"{target._meta.get_field(field).verbose_name.capitalize()}: "
                f"{getattr(target, field)}"
                for field in AnnouncementTarget.SELECTOR_FIELDS
                if getattr(target, f"{field}_id") is not None
            )
        )

    recipients = list(announcement.recipients.select_related("user"))

    for recipient in recipients:
        recipient.is_former_member = not user_is_approved_member(
            recipient.user
        )

    recipients.sort(
        key=lambda recipient: (
            recipient.acknowledged_at is not None,
            recipient.is_former_member,
            recipient.user.community_name.lower(),
        )
    )

    return {
        "audience": audience,
        "recipients": recipients,
        "recipient_count": len(recipients),
        "acknowledged_count": sum(
            recipient.acknowledged_at is not None
            for recipient in recipients
        ),
    }


@transaction.atomic
def set_announcement_active(*, announcement_id, actor, is_active, request=None):
    """
    Deactivate or reactivate an announcement.

    Recipients and acknowledgments are kept. Deactivation marks
    unread notifications read; reactivation sends no new ones.
    """
    if not user_can_publish_announcements(actor):
        raise PermissionDenied(
            "Only administrators can manage announcements."
        )

    announcement = Announcement.objects.select_for_update().get(
        pk=announcement_id
    )

    if announcement.is_active == is_active:
        return announcement

    now = timezone.now()
    announcement.is_active = is_active
    announcement.save(update_fields=["is_active"])

    if not is_active:
        Notification.objects.filter(
            pk__in=announcement.recipients.values("notification_id"),
            is_read=False,
        ).update(is_read=True, read_at=now)

    record_audit_event(
        action=AuditLog.Action.RESTORE if is_active else AuditLog.Action.ARCHIVE,
        target_type="Announcement",
        target_id=announcement.pk,
        target_label=announcement.title,
        actor=actor,
        request=request,
        old_value={"is_active": not is_active},
        new_value={"is_active": is_active},
        effective_at=now,
        source=AuditLog.Source.WEB_APP,
        method=AuditLog.Method.MANUAL,
    )

    return announcement


@transaction.atomic
def publish_announcement(
    *,
    actor,
    title,
    body,
    audience,
    target_rows=None,
    request=None,
):
    """
    Publish an announcement and snapshot its recipients.

    The announcement, targets, recipient records, audit entry,
    and notification records are committed together.

    Existing notification services handle push delivery after
    the database transaction commits.
    """
    if not user_can_publish_announcements(actor):
        raise PermissionDenied(
            "Only administrators can publish announcements."
        )

    target_rows = list(target_rows or [])

    if audience == Announcement.Audience.TARGETED and not target_rows:
        raise ValidationError(
            "A targeted announcement requires at least one audience target."
        )

    if audience == Announcement.Audience.ALL_MEMBERS and target_rows:
        raise ValidationError(
            "An all-members announcement cannot also have audience targets."
        )

    announcement = Announcement(
        title=title,
        body=body,
        audience=audience,
        created_by=actor,
    )

    announcement.full_clean()
    announcement.save()

    for row in target_rows:
        target = AnnouncementTarget(
            announcement=announcement,
            **{
                field: row.get(field)
                for field in AnnouncementTarget.SELECTOR_FIELDS
            },
        )

        target.full_clean()
        target.save()

    recipient_ids = resolve_announcement_recipients(announcement)

    if not recipient_ids:
        raise ValidationError(
            "No active approved members match this announcement audience."
        )

    recipient_records = AnnouncementRecipient.objects.bulk_create(
        [
            AnnouncementRecipient(
                announcement=announcement,
                user_id=user_id,
            )
            for user_id in sorted(recipient_ids)
        ]
    )

    record_audit_event(
        action=AuditLog.Action.CREATE,
        target_type="Announcement",
        target_id=announcement.pk,
        target_label=announcement.title,
        actor=actor,
        request=request,
        old_value=None,
        new_value={
            "title": announcement.title,
            "audience": announcement.audience,
            "is_active": announcement.is_active,
            "published_at": announcement.published_at.isoformat(),
            "recipient_count": len(recipient_ids),
            "targets": [
                {
                    f"{field}_id": getattr(target, f"{field}_id")
                    for field in AnnouncementTarget.SELECTOR_FIELDS
                }
                for target in announcement.targets.all()
            ],
        },
        effective_at=announcement.published_at,
        source=AuditLog.Source.WEB_APP,
        method=AuditLog.Method.MANUAL,
    )

    # Reuse the existing notification service. Its Web Push
    # dispatch is deferred until the outer transaction commits.
    notifications = create_notifications(
        recipients=User.objects.filter(
            pk__in=recipient_ids,
        ),
        notification_type=Notification.Type.COMMUNITY,
        title=announcement.title,
        message=(
            "A new EldVatten announcement requires "
            "your acknowledgment."
        ),
        source_type="Announcement",
        source_id=announcement.pk,
        target_url=reverse(
            "announcements:detail",
            kwargs={
                "announcement_id": announcement.pk,
            },
        ),
    )

    # Match by user ID rather than relying on bulk-create ordering.
    notification_by_user = {
        notification.user_id: notification.pk
        for notification in notifications
    }

    if (
        len(notification_by_user) != len(recipient_ids)
        or any(
            notification_id is None
            for notification_id in notification_by_user.values()
        )
    ):
        raise RuntimeError(
            "Announcement notification creation was incomplete."
        )

    for recipient in recipient_records:
        recipient.notification_id = notification_by_user[
            recipient.user_id
        ]

    AnnouncementRecipient.objects.bulk_update(
        recipient_records,
        ["notification"],
    )

    return announcement


@transaction.atomic
def acknowledge_announcement(*, announcement_id, user):
    """
    Record acknowledgment once.

    Only an active, approved recipient may acknowledge an
    active announcement. This never changes Notification.is_read.
    """
    if not user_is_approved_member(user):
        raise PermissionDenied(
            "Only active approved members can acknowledge announcements."
        )

    recipient = (
        AnnouncementRecipient.objects
        .select_for_update()
        .select_related("announcement")
        .filter(
            announcement_id=announcement_id,
            user=user,
        )
        .first()
    )

    if recipient is None:
        raise PermissionDenied(
            "You are not a recipient of this announcement."
        )

    if not recipient.announcement.is_active:
        raise PermissionDenied(
            "This announcement is no longer active."
        )

    if recipient.acknowledged_at is None:
        recipient.acknowledged_at = timezone.now()
        recipient.save(
            update_fields=["acknowledged_at"],
        )

    return recipient
