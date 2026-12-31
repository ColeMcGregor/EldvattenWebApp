
import unicodedata
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from audit.models import AuditLog
from audit.services import get_request_ip, record_audit_event
from notifications.models import Notification
from notifications.services import create_notifications

from .models import (
    AccountStatus,
    PasswordResetThrottle,
    User,
    get_time_zone_label,
    get_time_zone_names,
)


class DisplayTimeZone(ZoneInfo):
    """
    A time zone whose template label is always readable.

    Zones without a standard abbreviation report offsets such as
    "+0330". These are shown as "UTC+3:30" by the "T" date format.
    """

    def tzname(self, dt):
        name = super().tzname(dt)

        if dt is None or not name or name[0] not in "+-":
            return name

        hours = int(name[1:3])
        minutes = name[3:5]

        if not hours and not minutes:
            return "UTC"

        label = f"UTC{name[0]}{hours}"

        return f"{label}:{minutes}" if minutes else label


def time_zone_middleware(get_response):
    """Apply the signed-in user's time zone to the request."""

    def middleware(request):
        zone_name = getattr(request.user, "time_zone", None)

        if zone_name not in get_time_zone_names():
            zone_name = timezone.get_default_timezone_name()

        with timezone.override(DisplayTimeZone(zone_name)):
            request.time_zone_label = get_time_zone_label(zone_name)

            return get_response(request)

    return middleware


ACCOUNT_STATUS_TRANSITIONS = {
    AccountStatus.PENDING: {
        AccountStatus.MEMBER,
        AccountStatus.REJECTED,
        AccountStatus.DISABLED,
    },
    AccountStatus.MEMBER: {
        AccountStatus.SUSPENDED,
        AccountStatus.DISABLED,
    },
    AccountStatus.REJECTED: {
        AccountStatus.PENDING,
    },
    AccountStatus.SUSPENDED: {
        AccountStatus.MEMBER,
        AccountStatus.DISABLED,
    },
    AccountStatus.DISABLED: {
        AccountStatus.PENDING,
    },
}


PASSWORD_RESET_ACCOUNT_STATUSES = {
    AccountStatus.PENDING,
    AccountStatus.MEMBER,
    AccountStatus.SUSPENDED,
}

PASSWORD_RESET_WINDOW = timedelta(hours=1)
PASSWORD_RESET_EMAIL_LIMIT = 3
PASSWORD_RESET_IP_LIMIT = 10


@transaction.atomic
def register_account(*, form):
    account = form.save()

    notify_membership_approvers(account=account)

    return account


def get_membership_approvers():
    return (
        User.objects
        .filter(is_active=True)
        .filter(
            Q(is_superuser=True)
            | Q(
                user_permissions__codename=(
                    "approve_membership"
                ),
                user_permissions__content_type__app_label=(
                    "accounts"
                ),
            )
            | Q(
                groups__permissions__codename=(
                    "approve_membership"
                ),
                groups__permissions__content_type__app_label=(
                    "accounts"
                ),
            )
        )
        .distinct()
    )


def notify_membership_approvers(*, account):
    recipients = get_membership_approvers()

    return create_notifications(
        recipients=recipients,
        notification_type=Notification.Type.SYSTEM,
        title="New Membership Registration",
        message=(
            f"{account.username} has registered "
            "and is awaiting membership approval."
        ),
        source_type="User",
        source_id=account.pk,
        target_url=reverse(
            "administration:account_detail",
            kwargs={
                "user_id": account.pk,
            },
        ),
    )


def is_full_administrator(user):
    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    )


def require_full_administrator(user):
    if not is_full_administrator(user):
        raise PermissionDenied


def require_account_manager(user):
    if not (
        user.is_authenticated
        and user.is_active
        and (
            user.has_perm("accounts.approve_membership")
            or user.has_perm("accounts.change_user")
        )
    ):
        raise PermissionDenied


def validate_account_target(
    *,
    actor,
    account,
):
    if actor.pk == account.pk:
        raise PermissionDenied(
            "You cannot modify your own account here."
        )

    if account.is_superuser:
        raise PermissionDenied(
            "Superuser accounts must be managed "
            "through Django administration."
        )


def get_allowed_account_statuses(
    *,
    actor,
    account,
):
    if not (
        actor.is_authenticated
        and actor.is_active
    ):
        return set()

    if (
        actor.pk == account.pk
        or account.is_superuser
    ):
        return set()

    full_administrator = is_full_administrator(
        actor
    )

    if (
        account.is_staff
        and not full_administrator
    ):
        return set()

    current_status = account.account_status

    possible_statuses = (
        ACCOUNT_STATUS_TRANSITIONS.get(
            current_status,
            set(),
        )
    )

    can_change_users = actor.has_perm(
        "accounts.change_user"
    )

    can_approve = actor.has_perm(
        "accounts.approve_membership"
    )

    allowed_statuses = set()

    for status in possible_statuses:
        is_approval_action = (
            current_status == AccountStatus.PENDING
            and status in {
                AccountStatus.MEMBER,
                AccountStatus.REJECTED,
            }
        )

        if is_approval_action:
            if can_approve or can_change_users:
                allowed_statuses.add(status)

        elif can_change_users:
            allowed_statuses.add(status)

    return allowed_statuses


def get_status_audit_action(
    *,
    old_status,
    new_status,
):
    if (
        old_status == AccountStatus.PENDING
        and new_status == AccountStatus.MEMBER
    ):
        return AuditLog.Action.APPROVE

    if new_status == AccountStatus.SUSPENDED:
        return AuditLog.Action.SUSPEND

    if (
        old_status == AccountStatus.SUSPENDED
        and new_status == AccountStatus.MEMBER
    ):
        return AuditLog.Action.RESTORE

    return AuditLog.Action.UPDATE


@transaction.atomic
def change_account_status(
    *,
    account,
    status,
    request,
):
    actor = request.user

    require_account_manager(actor)

    account = User.objects.select_for_update().get(
        pk=account.pk,
    )

    validate_account_target(
        actor=actor,
        account=account,
    )

    if status == account.account_status:
        return account

    allowed_statuses = get_allowed_account_statuses(
        actor=actor,
        account=account,
    )

    if status not in allowed_statuses:
        raise PermissionDenied(
            "This membership status transition "
            "is not permitted."
        )

    old_status = account.account_status

    account.account_status = status

    account.save(
        update_fields=[
            "account_status",
        ]
    )

    record_audit_event(
        actor=actor,
        request=request,
        action=get_status_audit_action(
            old_status=old_status,
            new_status=status,
        ),
        target_type="user account",
        target_id=account.pk,
        target_label=str(account),
        old_value={
            "account_status": old_status,
        },
        new_value={
            "account_status": status,
        },
        source=AuditLog.Source.WEB_APP,
        method=AuditLog.Method.MANUAL,
    )

    return account


@transaction.atomic
def set_account_active(
    *,
    account,
    is_active,
    request,
):
    actor = request.user

    require_full_administrator(actor)

    account = User.objects.select_for_update().get(
        pk=account.pk,
    )

    validate_account_target(
        actor=actor,
        account=account,
    )

    old_is_active = account.is_active
    new_is_active = bool(is_active)

    if old_is_active == new_is_active:
        return account

    account.is_active = new_is_active

    account.save(
        update_fields=[
            "is_active",
        ]
    )

    record_audit_event(
        actor=actor,
        request=request,
        action=AuditLog.Action.UPDATE,
        target_type="user account",
        target_id=account.pk,
        target_label=str(account),
        old_value={
            "is_active": old_is_active,
        },
        new_value={
            "is_active": new_is_active,
        },
        source=AuditLog.Source.WEB_APP,
        method=AuditLog.Method.MANUAL,
    )

    return account


@transaction.atomic
def set_account_groups(
    *,
    account,
    groups,
    request,
):
    actor = request.user

    require_full_administrator(actor)

    account = User.objects.select_for_update().get(
        pk=account.pk,
    )

    validate_account_target(
        actor=actor,
        account=account,
    )

    requested_group_ids = {
        group.pk
        for group in groups
    }

    valid_group_ids = set(
        Group.objects.filter(
            pk__in=requested_group_ids,
        ).values_list(
            "pk",
            flat=True,
        )
    )

    if valid_group_ids != requested_group_ids:
        raise PermissionDenied(
            "One or more selected roles are invalid."
        )

    old_groups = set(
        account.groups.values_list(
            "name",
            flat=True,
        )
    )

    account.groups.set(
        valid_group_ids,
    )

    new_groups = set(
        account.groups.values_list(
            "name",
            flat=True,
        )
    )

    added_groups = sorted(
        new_groups - old_groups
    )

    removed_groups = sorted(
        old_groups - new_groups
    )

    for group_name in added_groups:
        record_audit_event(
            actor=actor,
            request=request,
            action=AuditLog.Action.ASSIGN,
            target_type="application role",
            target_id=account.pk,
            target_label=str(account),
            new_value={
                "role": group_name,
            },
            source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
        )

    for group_name in removed_groups:
        record_audit_event(
            actor=actor,
            request=request,
            action=AuditLog.Action.REMOVE,
            target_type="application role",
            target_id=account.pk,
            target_label=str(account),
            old_value={
                "role": group_name,
            },
            source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
        )

    return account


def can_reset_password(account):
    return (
        account is not None
        and account.is_active
        and account.account_status in PASSWORD_RESET_ACCOUNT_STATUSES
        and account.has_usable_password()
    )


def _consume_password_reset_quota(*, identifier, limit, now):
    identifier_hash = salted_hmac(
        "accounts.password_reset_throttle",
        identifier,
        algorithm="sha256",
    ).hexdigest()

    quota = PasswordResetThrottle.objects.filter(
        identifier=identifier_hash,
    )

    # Each statement is atomic, so concurrent requests cannot
    # exceed the limit.
    _, created = PasswordResetThrottle.objects.get_or_create(
        identifier=identifier_hash,
        defaults={
            "request_count": 1,
            "window_started_at": now,
        },
    )

    if created:
        return True

    restarted = quota.filter(
        window_started_at__lte=now - PASSWORD_RESET_WINDOW,
    ).update(
        request_count=1,
        window_started_at=now,
    )

    if restarted:
        return True

    return bool(
        quota.filter(
            request_count__lt=limit,
        ).update(
            request_count=F("request_count") + 1,
        )
    )


def consume_password_reset_quota(*, email, request):
    """
    Count one reset request and report whether it is allowed.

    Every submitted address is counted, whether or not an account
    uses it, so the limit does not reveal which accounts exist.
    """
    now = timezone.now()

    PasswordResetThrottle.objects.filter(
        window_started_at__lte=now - PASSWORD_RESET_WINDOW * 24,
    ).delete()

    client_ip = get_request_ip(request) or "unknown"

    if not _consume_password_reset_quota(
        identifier=f"ip:{client_ip}",
        limit=PASSWORD_RESET_IP_LIMIT,
        now=now,
    ):
        return False

    normalized_email = unicodedata.normalize(
        "NFKC",
        email.strip(),
    ).casefold()

    return _consume_password_reset_quota(
        identifier=f"email:{normalized_email}",
        limit=PASSWORD_RESET_EMAIL_LIMIT,
        now=now,
    )


@transaction.atomic
def reset_account_password(
    *,
    form,
    token,
    request,
    token_generator=default_token_generator,
):
    """
    Save a recovered password and audit it.

    Returns None if the account or token stopped being valid
    after the request was first checked.
    """
    account = (
        User.objects
        .select_for_update()
        .filter(pk=form.user.pk)
        .first()
    )

    if not (
        can_reset_password(account)
        and token_generator.check_token(account, token)
    ):
        return None

    form.user = account
    account = form.save()

    record_audit_event(
        actor=account,
        request=request,
        action=AuditLog.Action.UPDATE,
        target_type="user account",
        target_id=account.pk,
        target_label=str(account),
        new_value={
            "password": "reset",
        },
        source=AuditLog.Source.WEB_APP,
        method=AuditLog.Method.MANUAL,
        notes="Password reset through account recovery.",
    )

    return account
