"""Notification visibility, creation, and push delivery."""

import json

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from pywebpush import WebPushException, webpush

from accounts.models import (
    ACCOUNT_NOTICE_STATUSES,
    LIMITED_ACCESS_STATUSES,
    MEMBER_ACCESS_FILTER,
    AccountStatus,
)

from .models import (
    Notification,
    NotificationPreference,
    PushSubscription,
)


# ACCOUNT notices are about the recipient's own membership.
# Bug-report updates are also visible to Pending and Suspended accounts.
MEMBERSHIP_NOTICE_FILTER = Q(notification_type=Notification.Type.ACCOUNT)
ACCOUNT_NOTICE_FILTER = MEMBERSHIP_NOTICE_FILTER | Q(
    notification_type=Notification.Type.SYSTEM,
    source_type="BugReport",
)


def is_bug_report_notice(notification_type, source_type):
    """Return whether the notice is a bug-report update."""
    return (
        notification_type == Notification.Type.SYSTEM
        and source_type == "BugReport"
    )


def get_recipient_filter(notification_type, source_type):
    """Return the accounts that may receive this kind of notice."""
    if notification_type == Notification.Type.ACCOUNT:
        # Disabled accounts cannot sign in, but the notice is kept
        # so it is waiting if the account is later reopened.
        return (
            MEMBER_ACCESS_FILTER
            | Q(account_status__in=ACCOUNT_NOTICE_STATUSES)
            | Q(account_status=AccountStatus.DISABLED)
        )

    if is_bug_report_notice(notification_type, source_type):
        return MEMBER_ACCESS_FILTER | Q(
            account_status__in=LIMITED_ACCESS_STATUSES,
        )

    return MEMBER_ACCESS_FILTER


def get_visible_notifications(user):
    """Return stored notifications the user's current status may see."""
    notifications = Notification.objects.filter(user=user)

    if user.has_member_access:
        return notifications

    if user.has_account_access:
        return notifications.filter(ACCOUNT_NOTICE_FILTER)

    if user.account_status == AccountStatus.REJECTED:
        return notifications.filter(MEMBERSHIP_NOTICE_FILTER)

    return notifications.none()


def user_allows_push(
    *,
    user_id,
    notification_type,
    preferences,
):
    """Return whether the account's saved preferences allow this push."""
    preference = preferences.get(user_id)

    if preference is None:
        return True

    return preference.allows_push(
        notification_type,
    )


@transaction.atomic
def create_notifications(
    *,
    recipients,
    notification_type,
    title,
    message="",
    source_type="",
    source_id="",
    target_url="",
):
    """
    Create in-app notices for eligible recipients.

    Push delivery starts after the surrounding transaction commits,
    and only for recipients whose preferences allow that notice type.
    """
    recipient_ids = set()

    for recipient in recipients:
        if recipient is None:
            continue

        if not getattr(recipient, "pk", None):
            continue

        recipient_ids.add(recipient.pk)

    if recipient_ids:
        recipient_ids = set(
            get_user_model().objects
            .filter(pk__in=recipient_ids)
            .filter(get_recipient_filter(notification_type, source_type))
            .values_list("pk", flat=True)
        )

    if not recipient_ids:
        return []

    preferences = {
        preference.user_id: preference
        for preference in NotificationPreference.objects.filter(
            user_id__in=recipient_ids,
        )
    }

    notifications = [
        Notification(
            user_id=user_id,
            notification_type=notification_type,
            title=title,
            message=message,
            source_type=source_type,
            source_id=(
                str(source_id)
                if source_id is not None
                else ""
            ),
            target_url=target_url,
            push_requested=user_allows_push(
                user_id=user_id,
                notification_type=notification_type,
                preferences=preferences,
            ),
        )
        for user_id in recipient_ids
    ]

    created_notifications = (
        Notification.objects.bulk_create(
            notifications,
        )
    )

    push_notifications = [
        notification
        for notification in created_notifications
        if notification.push_requested
    ]

    if push_notifications:
        transaction.on_commit(
            lambda: send_push_notifications(
                push_notifications
            )
        )

    return created_notifications


def send_push_notifications(notifications):
    """Send a push alert for each notification that requested one."""
    for notification in notifications:
        send_push_notification(
            notification,
        )


def send_push_notification(notification):
    """Send one notification to the recipient's enabled, active devices."""
    now = timezone.now()

    # The recipient's status may have changed since creation.
    eligible_users = get_user_model().objects.filter(
        get_recipient_filter(
            notification.notification_type,
            notification.source_type,
        ),
        pk=notification.user_id,
    )

    subscriptions = PushSubscription.objects.filter(
        user_id__in=eligible_users.values("pk"),
        enabled=True,
        active=True,
    ).filter(
        Q(paused_until__isnull=True)
        | Q(paused_until__lte=now)
    )

    payload = json.dumps(
        {
            "title": notification.title,
            "message": notification.message,
            "target_url": (
                notification.target_url
                or "/notifications/"
            ),
        }
    )

    for subscription in subscriptions:
        send_push_to_subscription(
            subscription=subscription,
            payload=payload,
        )


def send_push_to_subscription(
    *,
    subscription,
    payload,
):
    """
    Deliver one push payload to a device subscription.

    A 404 or 410 response means the subscription is gone, so the
    device is marked inactive.
    """
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {
                    "p256dh":
                        subscription.p256dh_key,
                    "auth":
                        subscription.auth_key,
                },
            },
            data=payload,
            vapid_private_key=(
                settings.VAPID_PRIVATE_KEY
            ),
            vapid_claims={
                "sub": settings.VAPID_SUBJECT,
            },
        )

    except WebPushException as error:
        response = error.response

        if (
            response is not None
            and response.status_code in {
                404,
                410,
            }
        ):
            subscription.active = False

            subscription.save(
                update_fields=[
                    "active",
                    "updated_at",
                ]
            )


@transaction.atomic
def mark_notification_read(notification):
    """Mark a notification read and record when that happened."""
    if notification.is_read:
        return notification

    notification.is_read = True
    notification.read_at = timezone.now()

    notification.save(
        update_fields=[
            "is_read",
            "read_at",
        ]
    )

    return notification


@transaction.atomic
def mark_notification_unread(notification):
    """Mark a notification unread and clear its read time."""
    if not notification.is_read:
        return notification

    notification.is_read = False
    notification.read_at = None

    notification.save(
        update_fields=[
            "is_read",
            "read_at",
        ]
    )

    return notification


@transaction.atomic
def mark_all_notifications_read(user):
    """Mark every notification the account may currently see as read."""
    now = timezone.now()

    return get_visible_notifications(user).filter(
        is_read=False,
    ).update(
        is_read=True,
        read_at=now,
    )


def get_unread_notification_count(user):
    """Return how many visible notifications are still unread."""
    return get_visible_notifications(user).filter(
        is_read=False,
    ).count()


def get_user_notifications(
    user,
    *,
    read_state="all",
    notification_type="all",
):
    """Return visible notifications, optionally filtered by state and type."""
    notifications = get_visible_notifications(user)

    if read_state == "unread":
        notifications = notifications.filter(
            is_read=False,
        )

    elif read_state == "read":
        notifications = notifications.filter(
            is_read=True,
        )

    if (
        notification_type != "all"
        and notification_type
        in Notification.Type.values
    ):
        notifications = notifications.filter(
            notification_type=notification_type,
        )

    return notifications.order_by(
        "-created_at",
    )


def get_unread_notifications(user):
    """Return the account's visible unread notifications, newest first."""
    return get_visible_notifications(user).filter(
        is_read=False,
    ).order_by(
        "-created_at",
    )