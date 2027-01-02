"""Notification actions and push subscription endpoints."""

import json
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from accounts.services import get_account_home_url

from .forms import NotificationPreferenceForm
from .models import (
    NotificationPreference,
    PushSubscription,
)
from .services import (
    get_visible_notifications,
    mark_all_notifications_read,
    mark_notification_read,
    mark_notification_unread,
)


def get_notification_return_url(request):
    """Return a same-site next URL, or None when the value is unsafe."""
    next_url = request.POST.get(
        "next",
    )

    if next_url is None:
        next_url = request.GET.get(
            "next",
        )

    if not next_url:
        return None

    if not url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={
            request.get_host(),
        },
        require_https=request.is_secure(),
    ):
        return None

    return next_url


@login_required
@require_GET
def notification_list(request):
    """Send the notification inbox to My EldVatten."""
    return redirect(
        f"{reverse('my_eldvatten')}?section=notifications"
    )


@login_required
@require_GET
def notification_settings(request):
    """Send notification settings to the My EldVatten Settings page."""
    return redirect(
        f"{reverse('my_eldvatten')}?section=settings"
    )


@login_required
@require_POST
def notification_preferences_update(request):
    """Save account push preferences and return to Settings."""
    preference, _ = (
        NotificationPreference.objects.get_or_create(
            user=request.user,
        )
    )

    form = NotificationPreferenceForm(
        request.POST,
        instance=preference,
    )

    wants_json = (
        request.headers.get("X-Requested-With")
        == "XMLHttpRequest"
    )

    if form.is_valid():
        form.save()

        if wants_json:
            return JsonResponse(
                {
                    "success": True,
                },
            )

        messages.success(
            request,
            "Notification settings saved.",
        )
    else:
        if wants_json:
            return JsonResponse(
                {
                    "success": False,
                    "errors": form.errors,
                },
                status=400,
            )

        for errors in form.errors.values():
            for error in errors:
                messages.error(
                    request,
                    error,
                )

    settings_url = (
        f"{reverse('my_eldvatten')}"
        "?section=settings"
    )

    return redirect(settings_url)


@login_required
def notification_open(request, notification_id):
    """Mark a visible notification read and open its destination."""
    notification = get_object_or_404(
        get_visible_notifications(request.user),
        id=notification_id,
    )

    mark_notification_read(
        notification,
    )

    if notification.target_url:
        return redirect(
            notification.target_url,
        )

    return_url = get_notification_return_url(
        request,
    )

    if return_url:
        return redirect(
            return_url,
        )

    return redirect(
        "notifications:notification_list",
    )


@login_required
def notification_mark_read(
    request,
    notification_id,
):
    """Mark one visible notification as read."""
    if request.method != "POST":
        return redirect(
            "notifications:notification_list",
        )

    notification = get_object_or_404(
        get_visible_notifications(request.user),
        id=notification_id,
    )

    mark_notification_read(
        notification,
    )

    return_url = get_notification_return_url(
        request,
    )

    if return_url:
        return redirect(
            return_url,
        )

    return redirect(
        "notifications:notification_list",
    )


@login_required
def notification_mark_unread(
    request,
    notification_id,
):
    """Mark one visible notification as unread."""
    if request.method != "POST":
        return redirect(
            "notifications:notification_list",
        )

    notification = get_object_or_404(
        get_visible_notifications(request.user),
        id=notification_id,
    )

    mark_notification_unread(
        notification,
    )

    return_url = get_notification_return_url(
        request,
    )

    if return_url:
        return redirect(
            return_url,
        )

    return redirect(
        "notifications:notification_list",
    )


@login_required
def notification_mark_all_read(request):
    """Mark every notification the account may see as read."""
    if request.method != "POST":
        return redirect(
            "notifications:notification_list",
        )

    updated_count = mark_all_notifications_read(
        request.user,
    )

    if updated_count:
        messages.success(
            request,
            f"Marked {updated_count} notification(s) as read.",
        )

    return_url = get_notification_return_url(
        request,
    )

    if return_url:
        return redirect(
            return_url,
        )

    return redirect(
        "notifications:notification_list",
    )


@login_required
@require_GET
def push_login_sync(request):
    """Restore this browser's push session after sign-in."""
    return render(
        request,
        "notifications/push_login_sync.html",
        {
            "redirect_url": get_account_home_url(request.user),
        },
    )


@login_required
@require_GET
def push_public_key(request):
    """Return the VAPID public key used to subscribe this browser."""
    return JsonResponse(
        {
            "public_key": settings.VAPID_PUBLIC_KEY,
        },
    )


@login_required
@require_POST
def push_subscribe(request):
    """Save or refresh this browser's push subscription."""
    try:
        data = json.loads(
            request.body,
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid request data.",
            },
            status=400,
        )

    endpoint = data.get("endpoint")

    keys = data.get(
        "keys",
        {},
    )

    p256dh_key = keys.get("p256dh")
    auth_key = keys.get("auth")

    device_name = data.get(
        "device_name",
        "",
    )

    if not endpoint or not p256dh_key or not auth_key:
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Push subscription data is incomplete.",
            },
            status=400,
        )

    subscription, created = (
        PushSubscription.objects.update_or_create(
            user=request.user,
            endpoint=endpoint,
            defaults={
                "p256dh_key": p256dh_key,
                "auth_key": auth_key,
                "device_name": device_name,
                "enabled": True,
                "active": True,
                "paused_until": None,
            },
        )
    )

    if not request.user.push_prompt_seen:
        request.user.push_prompt_seen = True

        request.user.save(
            update_fields=[
                "push_prompt_seen",
            ],
        )

    return JsonResponse(
        {
            "success": True,
            "created": created,
            "subscription_id": subscription.id,
        },
    )


@login_required
@require_POST
def push_status(request):
    """Return whether this browser's subscription is registered and usable."""
    try:
        data = json.loads(
            request.body,
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid request data.",
            },
            status=400,
        )

    endpoint = data.get("endpoint")

    if not endpoint:
        return JsonResponse(
            {
                "success": True,
                "registered": False,
            },
        )

    subscription = (
        PushSubscription.objects.filter(
            user=request.user,
            endpoint=endpoint,
        )
        .first()
    )

    if subscription is None:
        return JsonResponse(
            {
                "success": True,
                "registered": False,
            },
        )

    is_paused = (
        subscription.paused_until is not None
        and subscription.paused_until > timezone.now()
    )

    return JsonResponse(
        {
            "success": True,
            "registered": True,
            "enabled": subscription.enabled,
            "active": subscription.active,
            "paused": is_paused,
            "paused_until": subscription.paused_until,
        },
    )


@login_required
@require_POST
def push_set_enabled(request):
    """Enable or disable push alerts on one registered device."""
    try:
        data = json.loads(
            request.body,
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid request data.",
            },
            status=400,
        )

    endpoint = data.get("endpoint")
    enabled = data.get("enabled")

    if not endpoint or not isinstance(enabled, bool):
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Endpoint and enabled state are required.",
            },
            status=400,
        )

    subscription = get_object_or_404(
        PushSubscription,
        user=request.user,
        endpoint=endpoint,
    )

    subscription.enabled = enabled

    if enabled:
        subscription.active = True
    else:
        subscription.active = False

    subscription.save(
        update_fields=[
            "enabled",
            "active",
            "updated_at",
        ],
    )

    return JsonResponse(
        {
            "success": True,
            "enabled": subscription.enabled,
            "active": subscription.active,
        },
    )


@login_required
@require_POST
def push_set_active(request):
    """Mark one enabled device active or inactive for the current session."""
    try:
        data = json.loads(
            request.body,
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid request data.",
            },
            status=400,
        )

    endpoint = data.get("endpoint")
    active = data.get("active")

    if not endpoint or not isinstance(active, bool):
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Endpoint and active state are required.",
            },
            status=400,
        )

    subscription = get_object_or_404(
        PushSubscription,
        user=request.user,
        endpoint=endpoint,
    )

    if active and not subscription.enabled:
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Push notifications are disabled on this device.",
            },
            status=409,
        )

    subscription.active = active

    subscription.save(
        update_fields=[
            "active",
            "updated_at",
        ],
    )

    return JsonResponse(
        {
            "success": True,
            "active": subscription.active,
        },
    )


@login_required
@require_POST
def push_pause(request):
    """Pause push alerts on one device for 1 to 24 hours."""
    try:
        data = json.loads(
            request.body,
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid request data.",
            },
            status=400,
        )

    endpoint = data.get("endpoint")
    hours = data.get("hours")

    if not endpoint:
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Push subscription endpoint is required.",
            },
            status=400,
        )

    if not isinstance(hours, int) or not 1 <= hours <= 24:
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Pause must be between 1 and 24 hours.",
            },
            status=400,
        )

    subscription = get_object_or_404(
        PushSubscription,
        user=request.user,
        endpoint=endpoint,
    )

    subscription.paused_until = (
        timezone.now()
        + timedelta(
            hours=hours,
        )
    )

    subscription.save(
        update_fields=[
            "paused_until",
            "updated_at",
        ],
    )

    return JsonResponse(
        {
            "success": True,
            "paused_until": subscription.paused_until,
        },
    )


@login_required
@require_POST
def push_reset_pause(request):
    """Clear a pause on one device subscription."""
    try:
        data = json.loads(
            request.body,
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid request data.",
            },
            status=400,
        )

    endpoint = data.get("endpoint")

    if not endpoint:
        return JsonResponse(
            {
                "success": False,
                "error":
                    "Push subscription endpoint is required.",
            },
            status=400,
        )

    subscription = get_object_or_404(
        PushSubscription,
        user=request.user,
        endpoint=endpoint,
    )

    subscription.paused_until = None

    subscription.save(
        update_fields=[
            "paused_until",
            "updated_at",
        ],
    )

    return JsonResponse(
        {
            "success": True,
        },
    )