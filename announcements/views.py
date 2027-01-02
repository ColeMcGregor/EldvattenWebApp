"""Announcement list, detail, and management views."""


from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.views.decorators.http import require_GET, require_POST

from .forms import (
    AnnouncementForm,
    AnnouncementTargetFormSet,
    target_rows_from_formset,
)
from .models import Announcement, AnnouncementRecipient
from .services import (
    acknowledge_announcement,
    get_announcement_report,
    get_managed_announcements,
    get_member_announcements,
    publish_announcement,
    set_announcement_active,
    user_can_publish_announcements,
    user_is_approved_member,
)


@login_required
def announcement_create(request):
    """
    Allow an active superuser to publish an announcement.
    """
    if not user_can_publish_announcements(request.user):
        raise PermissionDenied(
            "You do not have permission to publish announcements."
        )

    if request.method not in ("GET", "POST"):
        raise PermissionDenied("Unsupported request method.")

    post_data = request.POST if request.method == "POST" else None

    form = AnnouncementForm(post_data)

    # The unsaved parent is used only for formset validation.
    # The publishing service creates the persisted records.
    announcement = Announcement()

    target_formset = AnnouncementTargetFormSet(
        post_data,
        instance=announcement,
        prefix="targets",
    )

    if request.method == "POST":
        form_is_valid = form.is_valid()
        targets_are_valid = target_formset.is_valid()

        if form_is_valid and targets_are_valid:
            target_rows = target_rows_from_formset(
                target_formset
            )

            try:
                published = publish_announcement(
                    actor=request.user,
                    title=form.cleaned_data["title"],
                    body=form.cleaned_data["body"],
                    audience=form.cleaned_data["audience"],
                    target_rows=target_rows,
                    request=request,
                )

            except ValidationError as error:
                form.add_error(
                    None,
                    "; ".join(error.messages),
                )

            else:
                messages.success(
                    request,
                    "Announcement published successfully.",
                )

                return redirect(
                    "announcements:manage_detail",
                    announcement_id=published.pk,
                )

    return render(
        request,
        "announcements/form.html",
        {
            "form": form,
            "target_formset": target_formset,
            "page_title": "Publish Announcement",
        },
    )


@login_required
@require_GET
def announcement_detail(request, announcement_id):
    """
    Display an announcement to its recipients or superusers.

    Historical recipients may still view inactive announcements,
    but inactive announcements cannot be acknowledged.
    """
    can_publish = user_can_publish_announcements(
        request.user
    )

    if not can_publish and not user_is_approved_member(request.user):
        raise PermissionDenied(
            "You do not have access to announcements."
        )

    announcements = Announcement.objects.select_related(
        "created_by",
    )

    if not can_publish:
        announcements = announcements.filter(
            recipients__user=request.user,
        )

    announcement = get_object_or_404(
        announcements,
        pk=announcement_id,
    )

    recipient = (
        AnnouncementRecipient.objects
        .filter(
            announcement=announcement,
            user=request.user,
        )
        .select_related("notification")
        .first()
    )

    can_acknowledge = bool(
        recipient
        and recipient.acknowledged_at is None
        and announcement.is_active
        and user_is_approved_member(request.user)
    )

    return render(
        request,
        "announcements/detail.html",
        {
            "announcement": announcement,
            "recipient": recipient,
            "can_acknowledge": can_acknowledge,
            "can_publish_announcements": can_publish,
            "can_view_history": user_is_approved_member(request.user),
            "page_title": announcement.title,
        },
    )


@login_required
@require_POST
def announcement_acknowledge(request, announcement_id):
    """
    Explicit acknowledgment through POST only.

    Acknowledgment is independent of notification read status.
    """
    acknowledge_announcement(
        announcement_id=announcement_id,
        user=request.user,
    )

    messages.success(
        request,
        "Announcement acknowledged.",
    )

    # Two fixed destinations rather than accepting arbitrary redirect URLs.
    if request.POST.get("return_to") == "detail":
        return redirect(
            "announcements:detail",
            announcement_id=announcement_id,
        )

    return redirect(
        "community:forum_index",
    )


ANNOUNCEMENTS_PER_PAGE = 20


def _require_manager(user):
    if not user_can_publish_announcements(user):
        raise PermissionDenied(
            "You do not have permission to manage announcements."
        )


@login_required
@require_GET
def announcement_list(request):
    """Show the member every announcement sent to them."""
    if not user_is_approved_member(request.user):
        raise PermissionDenied(
            "You do not have access to announcements."
        )

    page = Paginator(
        get_member_announcements(request.user),
        ANNOUNCEMENTS_PER_PAGE,
    ).get_page(request.GET.get("page"))

    return render(
        request,
        "announcements/list.html",
        {
            "page": page,
            "can_publish_announcements": user_can_publish_announcements(
                request.user
            ),
            "page_title": "My Announcements",
        },
    )


@login_required
@require_GET
def announcement_manage_list(request):
    """Show published announcements for management."""
    _require_manager(request.user)

    announcements = get_managed_announcements(request.user)
    status = request.GET.get("status", "")

    if status in ("active", "inactive"):
        announcements = announcements.filter(is_active=status == "active")
    else:
        status = ""

    page = Paginator(
        announcements,
        ANNOUNCEMENTS_PER_PAGE,
    ).get_page(request.GET.get("page"))

    return render(
        request,
        "announcements/manage_list.html",
        {
            "page": page,
            "status": status,
            "page_title": "Manage Announcements",
        },
    )


@login_required
@require_GET
def announcement_manage_detail(request, announcement_id):
    """Show one announcement's recipients and acknowledgement state."""
    _require_manager(request.user)

    announcement = get_object_or_404(
        Announcement.objects.select_related("created_by"),
        pk=announcement_id,
    )

    return render(
        request,
        "announcements/manage_detail.html",
        {
            "announcement": announcement,
            "report": get_announcement_report(announcement),
            "is_recipient": (
                user_is_approved_member(request.user)
                and announcement.recipients.filter(user=request.user).exists()
            ),
            "page_title": announcement.title,
        },
    )


def _change_active_state(request, announcement_id, is_active):
    _require_manager(request.user)
    get_object_or_404(Announcement, pk=announcement_id)

    set_announcement_active(
        announcement_id=announcement_id,
        actor=request.user,
        is_active=is_active,
        request=request,
    )

    messages.success(
        request,
        "Announcement reactivated." if is_active else "Announcement deactivated.",
    )

    return redirect(
        "announcements:manage_detail",
        announcement_id=announcement_id,
    )


@login_required
@require_POST
def announcement_deactivate(request, announcement_id):
    """Deactivate an announcement so members no longer see it as current."""
    return _change_active_state(request, announcement_id, False)


@login_required
@require_POST
def announcement_reactivate(request, announcement_id):
    """Restore a deactivated announcement."""
    return _change_active_state(request, announcement_id, True)
