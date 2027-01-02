"""Account access rules, time zones, and membership notices."""


import unicodedata
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import SESSION_KEY, logout
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from audit.models import AuditLog
from audit.services import get_request_ip, record_audit_event
from notifications.models import Notification
from notifications.services import create_notifications

from .models import (
    MEMBER_ACCESS_FILTER,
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


class AccountStatusBackend(ModelBackend):
    """
    Apply account status to sign-in and role permissions.

    Disabled accounts cannot sign in. Roles stay assigned to other
    non-members but grant nothing until the account is a Member.
    """

    def user_can_authenticate(self, user):
        return super().user_can_authenticate(user) and user.can_sign_in

    def get_user_permissions(self, user_obj, obj=None):
        if not getattr(user_obj, "has_member_access", False):
            return set()

        return super().get_user_permissions(user_obj, obj)

    def get_group_permissions(self, user_obj, obj=None):
        if not getattr(user_obj, "has_member_access", False):
            return set()

        return super().get_group_permissions(user_obj, obj)

    def get_all_permissions(self, user_obj, obj=None):
        if not getattr(user_obj, "has_member_access", False):
            return set()

        return super().get_all_permissions(user_obj, obj)


# Every route not listed below requires member access.
RESTRICTED_ACCOUNT_ROUTES = frozenset({
    "home",
    "about",
    "calendar",
    "tavern",
    "contact",
    "privacy",
    "service_worker",
    "register",
    "login",
    "logout",
    "account_status",
    "password_reset",
    "password_reset_done",
    "password_reset_confirm",
    "password_reset_complete",
    "events:event_list",
    "events:event_detail",
    "feedback:report_bug",
    "feedback:report_received",
})

LIMITED_ACCOUNT_ROUTES = frozenset({
    "notification_setup",
    "my_eldvatten_password_change",
    "profile_image",
    "feedback:my_reports",
    "feedback:my_report_detail",
    "notifications:notification_list",
    "notifications:notification_open",
    "notifications:notification_mark_read",
    "notifications:notification_mark_unread",
    "notifications:notification_mark_all_read",
    "notifications:push_login_sync",
    "notifications:push_public_key",
    "notifications:push_subscribe",
    "notifications:push_status",
    "notifications:push_set_enabled",
    "notifications:push_set_active",
})

PENDING_ACCOUNT_ROUTES = frozenset({
    "my_eldvatten_account_update",
})

# Rejected accounts may finish signing in, then read and clear
# their membership notices.
REJECTED_ACCOUNT_ROUTES = frozenset({
    "notifications:notification_list",
    "notifications:notification_open",
    "notifications:notification_mark_read",
    "notifications:notification_mark_unread",
    "notifications:notification_mark_all_read",
    "notifications:push_login_sync",
    "notifications:push_set_active",
})

# Entry points that send restricted accounts to their status page.
ACCOUNT_ENTRY_ROUTES = frozenset({
    "tavern_main",
    "my_eldvatten",
})


def get_account_home_url(user):
    """Return the Tavern for members, otherwise the account status page."""
    return reverse(
        "tavern_main" if user.has_member_access else "account_status"
    )


def account_can_access_route(user, route):
    """Return whether the account's status allows this named route."""
    if user.has_member_access or route in RESTRICTED_ACCOUNT_ROUTES:
        return True

    if user.has_account_access and route in LIMITED_ACCOUNT_ROUTES:
        return True

    if (
        user.account_status == AccountStatus.REJECTED
        and route in REJECTED_ACCOUNT_ROUTES
    ):
        return True

    return (
        user.account_status == AccountStatus.PENDING
        and route in PENDING_ACCOUNT_ROUTES
    )


class AccountAccessMiddleware:
    """Limit signed-in non-members to the routes their status allows."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # The backend refused this session's account, so end the session.
        if SESSION_KEY in request.session and not request.user.is_authenticated:
            logout(request)

        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user

        if not user.is_authenticated or user.has_member_access:
            return None

        route = request.resolver_match.view_name

        if account_can_access_route(user, route):
            return None

        if route in ACCOUNT_ENTRY_ROUTES and request.method in ("GET", "HEAD"):
            return redirect("account_status")

        raise PermissionDenied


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


PASSWORD_RESET_WINDOW = timedelta(hours=1)
PASSWORD_RESET_EMAIL_LIMIT = 3
PASSWORD_RESET_IP_LIMIT = 10


@transaction.atomic
def register_account(*, form):
    """Save a new pending account and notify membership approvers."""
    account = form.save()

    notify_membership_approvers(account=account)

    return account


def get_membership_approvers():
    """Return active members who can approve new registrations."""
    return (
        User.objects
        .filter(is_active=True)
        .filter(MEMBER_ACCESS_FILTER)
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
    """Notify membership approvers that a new account is waiting."""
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
    """Return whether the user is an active staff superuser."""
    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    )


def require_full_administrator(user):
    """Raise PermissionDenied unless the user is a full administrator."""
    if not is_full_administrator(user):
        raise PermissionDenied


def require_account_manager(user):
    """Raise PermissionDenied unless the user may manage accounts."""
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
    """Reject account changes aimed at the actor or at a superuser."""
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
    """Return the membership statuses this actor may assign to the account."""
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
    """Map a membership status change onto the matching audit action."""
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
    """
    Change an account's membership status when the transition is allowed.

    The change is audited and the account is notified.
    """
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

    notify_account_status_change(
        account=account,
        old_status=old_status,
        new_status=status,
    )

    return account


def notify_account_status_change(*, account, old_status, new_status):
    """Notify the account that its membership status changed."""
    if old_status == new_status:
        return []

    if new_status == AccountStatus.MEMBER:
        if old_status == AccountStatus.SUSPENDED:
            title = "Membership restored"
            message = (
                "Your EldVatten membership has been restored."
            )
        else:
            title = "Membership approved"
            message = (
                "Your EldVatten membership has been approved."
            )
        target_url = reverse("tavern_main")
    elif new_status == AccountStatus.REJECTED:
        title = "Registration not approved"
        message = (
            "Your request to join EldVatten was not approved."
        )
        target_url = reverse("account_status")
    elif new_status == AccountStatus.SUSPENDED:
        title = "Account suspended"
        message = "Your EldVatten membership has been suspended."
        target_url = reverse("account_status")
    elif new_status == AccountStatus.DISABLED:
        title = "Account disabled"
        message = "Your EldVatten account has been disabled."
        target_url = ""
    elif new_status == AccountStatus.PENDING:
        title = "Registration reopened"
        message = (
            "Your EldVatten registration is waiting "
            "for approval again."
        )
        target_url = reverse("account_status")
    else:
        return []

    return create_notifications(
        recipients=[account],
        notification_type=Notification.Type.ACCOUNT,
        title=title,
        message=message,
        source_type="AccountStatus",
        source_id=account.pk,
        target_url=target_url,
    )


@transaction.atomic
def set_account_active(
    *,
    account,
    is_active,
    request,
):
    """Activate or deactivate an account as a full administrator."""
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
    """Replace an account's groups. Only a full administrator may do this."""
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
    """Return whether the account may recover a password."""
    return (
        account is not None
        and account.is_active
        and account.has_account_access
        and account.has_usable_password()
    )


def _consume_password_reset_quota(*, identifier, limit, now):
    """Count one reset attempt against a hashed identifier and its limit."""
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
