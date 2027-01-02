"""Account registration, sign-in, status, and profile views."""


from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import (
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import (
    FileResponse,
    Http404,
    HttpResponseForbidden,
)
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_POST,
)

from administration.permissions import has_any_permission
from notifications.services import (
    get_unread_notification_count,
    get_user_notifications,
)

from .directory import (
    allowed_directory_groups,
    can_access_directory,
    filter_directory_members,
    visible_directory_members,
)
from .forms import (
    AccountSettingsForm,
    LoginForm,
    RegistrationForm,
    UserPasswordChangeForm,
    UserPasswordResetForm,
    UserSetPasswordForm,
)
from .models import AccountStatus, User
from .my_eldvatten import (
    build_my_eldvatten_context,
    get_active_section,
    get_my_eldvatten_template,
    get_profile_context,
)
from .services import (
    can_reset_password,
    consume_password_reset_quota,
    get_account_home_url,
    register_account,
    reset_account_password,
)


def register(request):
    """Create a pending account and start the first-login push prompt."""
    if request.user.is_authenticated:
        return redirect("home")

    if request.method == "POST":
        form = RegistrationForm(request.POST)

        if form.is_valid():
            user = register_account(
                form=form,
            )

            login(request, user)

            return redirect("notification_setup")
    else:
        form = RegistrationForm()

    return render(
        request,
        "accounts/register.html",
        {
            "form": form,
        },
    )


@login_required
def notification_setup(request):
    """Show the first-login push prompt until it is skipped or finished."""
    if request.user.push_prompt_seen:
        return redirect(get_account_home_url(request.user))

    if request.method == "POST":
        if request.POST.get("action") == "skip":
            request.user.push_prompt_seen = True

            request.user.save(
                update_fields=[
                    "push_prompt_seen",
                ],
            )

            return redirect(get_account_home_url(request.user))

    return render(
        request,
        "notifications/push_setup.html",
        {
            "redirect_url": get_account_home_url(request.user),
        },
    )


ACCOUNT_STATUS_MESSAGES = {
    AccountStatus.PENDING: (
        "Approval Pending",
        "Your registration is waiting for approval. The Tavern and "
        "member tools will open once an EldVatten approver accepts it.",
    ),
    AccountStatus.SUSPENDED: (
        "Account Suspended",
        "Your access to The Tavern and member tools is paused. "
        "Contact EldVatten if you have questions about this suspension.",
    ),
    AccountStatus.REJECTED: (
        "Registration Not Approved",
        "Your request to join EldVatten was not approved. "
        "Contact EldVatten if you have questions about this decision.",
    ),
}


def get_settings_url(user, *, password_open=False):
    """Return the Settings URL, optionally opening the password form."""
    if user.has_member_access:
        url = f"{reverse('my_eldvatten')}?section=settings"
        return f"{url}&password=open" if password_open else url

    url = reverse("account_status")
    return f"{url}?password=open#password" if password_open else url


@login_required
@require_GET
@never_cache
def account_status(request):
    """Show the signed-in account's membership status page."""
    user = request.user

    if user.has_member_access:
        return redirect("tavern_main")

    heading, explanation = ACCOUNT_STATUS_MESSAGES[user.account_status]

    context = {
        "status_heading": heading,
        "status_explanation": explanation,
    }

    if user.can_view_account_notices:
        context.update({
            "notifications": list(get_user_notifications(user)[:20]),
            "unread_count": get_unread_notification_count(user),
        })

    if user.has_account_access:
        context.update({
            "password_change_form": UserPasswordChangeForm(user=user),
            "password_open": request.GET.get("password") == "open",
        })

    if user.account_status == AccountStatus.PENDING:
        context["account_settings_form"] = AccountSettingsForm(instance=user)

    return render(request, "accounts/status.html", context)


@login_required
def my_eldvatten(request):
    """Show the My EldVatten page for the requested section."""
    active_section = get_active_section(
        request,
    )

    context = build_my_eldvatten_context(
        user=request.user,
        active_section=active_section,
        query_parameters=request.GET,
    )

    template_name = get_my_eldvatten_template(
        request,
    )

    return render(
        request,
        template_name,
        context,
    )


@login_required
@require_POST
def my_eldvatten_account_update(request):
    """Save profile settings from My EldVatten."""
    old_image_name = (
        request.user.profile_image.name
        if request.user.profile_image
        else ""
    )

    form = AccountSettingsForm(
        request.POST,
        request.FILES,
        instance=request.user,
    )

    if form.is_valid():
        if form.cleaned_data["remove_profile_image"]:
            form.instance.profile_image = ""

        with transaction.atomic():
            account = form.save()

            new_image_name = (
                account.profile_image.name
                if account.profile_image
                else ""
            )

            if (
                old_image_name
                and old_image_name != new_image_name
            ):
                image_storage = (
                    User._meta.get_field(
                        "profile_image"
                    ).storage
                )

                transaction.on_commit(
                    lambda: image_storage.delete(
                        old_image_name
                    )
                )

        messages.success(
            request,
            "Account settings saved.",
        )
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(
                    request,
                    error,
                )

    return redirect(get_settings_url(request.user))


@login_required
@require_GET
@never_cache
def profile_image(request, member_id):
    """Serve a member's profile image to an authorized viewer."""
    member = get_object_or_404(
        User,
        pk=member_id,
    )

    if member.pk != request.user.pk:
        can_manage_accounts = has_any_permission(
            request.user,
            (
                "accounts.approve_membership",
                "accounts.change_user",
            ),
        )

        if not can_manage_accounts:
            can_view_member = (
                visible_directory_members(request.user)
                .filter(pk=member.pk)
                .exists()
            )

            if not can_view_member:
                raise Http404

    if not member.profile_image:
        raise Http404

    extension = Path(
        member.profile_image.name
    ).suffix.lower()

    content_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }

    content_type = content_types.get(extension)

    if content_type is None:
        raise Http404

    try:
        image_file = member.profile_image.open("rb")
    except (OSError, ValueError):
        raise Http404 from None

    response = FileResponse(
        image_file,
        content_type=content_type,
    )

    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"

    return response


@login_required
@require_POST
def my_eldvatten_password_change(request):
    """Change the signed-in account's password."""
    form = UserPasswordChangeForm(
        user=request.user,
        data=request.POST,
    )

    if form.is_valid():
        user = form.save()

        update_session_auth_hash(
            request,
            user,
        )

        messages.success(
            request,
            "Password changed.",
        )

        return redirect(get_settings_url(user))

    for errors in form.errors.values():
        for error in errors:
            messages.error(
                request,
                error,
            )

    return redirect(
        get_settings_url(request.user, password_open=True)
    )


def user_login(request):
    """Sign in an account and send it to the home page its status allows."""
    if request.user.is_authenticated:
        return redirect(get_account_home_url(request.user))

    if request.method == "POST":
        form = LoginForm(
            request=request,
            data=request.POST,
        )

        if form.is_valid():
            login(
                request,
                form.get_user(),
            )

            return redirect(
                "notifications:push_login_sync",
            )
    else:
        form = LoginForm(
            request=request,
        )

    return render(
        request,
        "accounts/login.html",
        {
            "form": form,
        },
    )


@require_POST
def user_logout(request):
    """Sign the current account out."""
    logout(request)

    return redirect("home")


class UserPasswordResetView(auth_views.PasswordResetView):
    """Accept a password-reset request and apply the hourly request limits."""
    form_class = UserPasswordResetForm
    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/password_reset_email.txt"
    subject_template_name = "accounts/password_reset_subject.txt"

    def form_valid(self, form):
        if not consume_password_reset_quota(
            email=form.cleaned_data["email"],
            request=self.request,
        ):
            form.add_error(
                None,
                "Too many password reset requests. "
                "Please try again in an hour.",
            )

            response = self.form_invalid(form)
            response.status_code = 429

            return response

        form.save(
            use_https=(
                settings.PASSWORD_RESET_USE_HTTPS
                or self.request.is_secure()
            ),
            token_generator=self.token_generator,
            from_email=self.from_email,
            email_template_name=self.email_template_name,
            subject_template_name=self.subject_template_name,
            request=self.request,
            html_email_template_name=self.html_email_template_name,
            extra_email_context=self.extra_email_context,
        )

        return redirect(self.get_success_url())


class UserPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Set a new password when the reset token is still valid."""
    form_class = UserSetPasswordForm
    template_name = "accounts/password_reset_confirm.html"

    def get_user(self, uidb64):
        user = super().get_user(uidb64)

        return user if can_reset_password(user) else None

    def form_valid(self, form):
        token = self.request.session.pop(
            auth_views.INTERNAL_RESET_SESSION_TOKEN,
            None,
        )

        account = reset_account_password(
            form=form,
            token=token,
            request=self.request,
            token_generator=self.token_generator,
        )

        if account is None:
            self.validlink = False

            return self.render_to_response(
                self.get_context_data()
            )

        return redirect(self.get_success_url())


@login_required
@require_GET
@never_cache
def directory_index(request):
    """Show the member directory and a selected member profile."""
    if not can_access_directory(request.user):
        return HttpResponseForbidden(
            "Only active members can access the Directory."
        )

    search = request.GET.get("q", "").strip()[:100]
    group = request.GET.get("group", "").strip()
    category = request.GET.get("category", "all").strip()
    selected_id = request.GET.get("member", "").strip()

    groups = allowed_directory_groups(request.user)
    allowed_categories = {
        section["key"]
        for section in groups
    }

    if (
        category != "all"
        and category not in allowed_categories
    ):
        raise Http404

    allowed_values = {
        choice["value"]
        for section in groups
        for choice in section["choices"]
    }

    if group and group not in allowed_values:
        raise Http404

    if (
        group
        and category not in (
            "all",
            group.split(":", 1)[0],
        )
    ):
        raise Http404

    members = filter_directory_members(
        visible_directory_members(request.user),
        search=search,
        group=group,
    )

    if category != "all" and not group:
        members = members.none()

    selected_member = None

    if selected_id:
        if (
            not selected_id.isdecimal()
            or len(selected_id) > 20
        ):
            raise Http404

        selected_member = get_object_or_404(
            members,
            pk=int(selected_id),
        )

    context = {
        "directory_members": members,
        "directory_groups": groups,
        "search_query": search,
        "selected_group": group,
        "selected_category": category,
        "selected_member": selected_member,
        "profile_heading": "Member Profile",
    }

    if selected_member is not None:
        context.update(
            get_profile_context(selected_member)
        )

    if (
        request.headers.get("X-Requested-With")
        == "XMLHttpRequest"
    ):
        return render(
            request,
            "accounts/directory/profile_panel.html",
            context,
        )

    return render(
        request,
        "accounts/directory/index.html",
        context,
    )
