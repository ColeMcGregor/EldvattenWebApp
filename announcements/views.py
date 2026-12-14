
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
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
    publish_announcement,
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
                    "announcements:detail",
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
