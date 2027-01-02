"""Administration views for accounts, organization, and reports."""


from datetime import date
import csv

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponse
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.views.decorators.http import require_GET, require_http_methods
from django.utils import timezone

from accounts.forms import (
    AccountActivationForm,
    AccountGroupForm,
    AccountStatusForm,
)
from accounts.models import AccountStatus
from accounts.services import (
    change_account_status,
    set_account_active,
    set_account_groups,
)
from audit.models import AuditLog
from audit.services import record_audit_event
from feedback.forms import BugReportManagementForm
from feedback.models import BugReport
from feedback.services import update_bug_report
from messaging.forms import MessageReportReviewForm
from messaging.models import MessageReport
from messaging.services import resolve_message_report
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

from .permissions import (
    can_access_administration,
    has_any_permission,
)
from .sections import (
    get_administration_sections,
    get_section_links,
)


User = get_user_model()


@login_required
def administration_index(request):
    """Show the administration landing page."""
    if not can_access_administration(request.user):
        raise PermissionDenied

    sections = get_administration_sections(request.user)

    return render(
        request,
        "administration/index.html",
        {
            "sections": sections,
        },
    )


@login_required
def administration_section(request, section_slug):
    """Show one administration section and its allowed links."""
    if not can_access_administration(request.user):
        raise PermissionDenied

    sections = get_administration_sections(request.user)

    section = next(
        (
            item
            for item in sections
            if item["slug"] == section_slug
        ),
        None,
    )

    if section is None:
        raise Http404("Administration section not found.")

    if not section["allowed"]:
        raise PermissionDenied

    links = get_section_links(
        request.user,
        section_slug,
    )

    return render(
        request,
        "administration/section.html",
        {
            "section": section,
            "links": links,
        },
    )


def require_audit_access(user):
    """Raise PermissionDenied unless the user may view audit records."""
    if not has_any_permission(
        user,
        ("audit.view_auditlog",),
    ):
        raise PermissionDenied


def require_bug_report_access(user):
    """Raise PermissionDenied unless the user may manage bug reports."""
    if not (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    ):
        raise PermissionDenied


def require_message_report_access(user):
    """Raise PermissionDenied unless the user may review message reports."""
    if not (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    ):
        raise PermissionDenied


def require_account_access(user):
    """Raise PermissionDenied unless the user may manage accounts."""
    if not has_any_permission(
        user,
        (
            "accounts.approve_membership",
            "accounts.change_user",
        ),
    ):
        raise PermissionDenied


def can_approve_membership(user):
    """Return whether the user may approve membership."""
    return has_any_permission(
        user,
        ("accounts.approve_membership",),
    )


def can_manage_account_status(user):
    """Return whether the user may change membership status."""
    return has_any_permission(
        user,
        ("accounts.change_user",),
    )


def can_manage_account_security(user):
    """Return whether the user may change account security settings."""
    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    )


def parse_filter_date(value):
    """Parse a filter date, or return None when the value is invalid."""
    if not value:
        return None

    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


@login_required
def audit_log_list(request):
    """Show filtered audit records."""
    require_audit_access(request.user)

    actor = request.GET.get("actor", "").strip()[:150]
    action = request.GET.get("action", "").strip()
    target_type = request.GET.get(
        "target_type",
        "",
    ).strip()[:100]
    source = request.GET.get("source", "").strip()

    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()

    valid_actions = {
        value
        for value, label in AuditLog.Action.choices
    }

    valid_sources = {
        value
        for value, label in AuditLog.Source.choices
    }

    if action not in valid_actions:
        action = ""

    if source not in valid_sources:
        source = ""

    start_date = parse_filter_date(date_from)
    end_date = parse_filter_date(date_to)

    logs = AuditLog.objects.select_related(
        "actor",
    ).all()

    if actor:
        logs = logs.filter(
            Q(actor_label__icontains=actor)
            | Q(actor__username__icontains=actor)
        )

    if action:
        logs = logs.filter(
            action=action,
        )

    if target_type:
        logs = logs.filter(
            target_type__icontains=target_type,
        )

    if source:
        logs = logs.filter(
            source=source,
        )

    if start_date:
        logs = logs.filter(
            recorded_at__date__gte=start_date,
        )

    if end_date:
        logs = logs.filter(
            recorded_at__date__lte=end_date,
        )

    logs = logs.order_by(
        "-recorded_at",
        "-pk",
    )

    paginator = Paginator(
        logs,
        50,
    )

    page = paginator.get_page(
        request.GET.get("page"),
    )

    query_parameters = request.GET.copy()
    query_parameters.pop("page", None)

    return render(
        request,
        "administration/audit_logs.html",
        {
            "page": page,
            "logs": page.object_list,
            "action_choices": AuditLog.Action.choices,
            "source_choices": AuditLog.Source.choices,
            "filters": {
                "actor": actor,
                "action": action,
                "target_type": target_type,
                "source": source,
                "date_from": date_from,
                "date_to": date_to,
            },
            "filter_query": query_parameters.urlencode(),
        },
    )


@login_required
def audit_log_detail(request, log_id):
    """Show one audit record."""
    require_audit_access(request.user)

    log = get_object_or_404(
        AuditLog.objects.select_related("actor"),
        pk=log_id,
    )

    old_values = (
        log.old_value
        if isinstance(log.old_value, dict)
        else {}
    )

    new_values = (
        log.new_value
        if isinstance(log.new_value, dict)
        else {}
    )

    changed_fields = []

    for field in sorted(
        old_values.keys() | new_values.keys()
    ):
        old_present = field in old_values
        new_present = field in new_values

        old_value = old_values.get(field)
        new_value = new_values.get(field)

        if (
            old_present != new_present
            or old_value != new_value
        ):
            changed_fields.append({
                "field": field,
                "old_present": old_present,
                "new_present": new_present,
                "old_value": old_value,
                "new_value": new_value,
            })

    return render(
        request,
        "administration/audit_log_detail.html",
        {
            "log": log,
            "changed_fields": changed_fields,
        },
    )


@login_required
def bug_report_list(request):
    """Show bug reports for triage."""
    require_bug_report_access(request.user)

    status = request.GET.get(
        "status",
        "",
    ).strip()

    valid_statuses = {
        value
        for value, label in BugReport.Status.choices
    }

    if status not in valid_statuses:
        status = ""

    reports = BugReport.objects.select_related(
        "reporter",
    ).all()

    if status:
        reports = reports.filter(
            status=status,
        )

    reports = reports.order_by(
        "-created_at",
        "-pk",
    )

    paginator = Paginator(
        reports,
        25,
    )

    page = paginator.get_page(
        request.GET.get("page"),
    )

    query_parameters = request.GET.copy()
    query_parameters.pop("page", None)

    return render(
        request,
        "administration/bug_reports.html",
        {
            "page": page,
            "reports": page.object_list,
            "status_choices": BugReport.Status.choices,
            "selected_status": status,
            "filter_query": query_parameters.urlencode(),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def bug_report_detail(request, report_id):
    """Show and update one bug report."""
    require_bug_report_access(request.user)

    report = get_object_or_404(
        BugReport.objects.select_related(
            "reporter",
        ),
        pk=report_id,
    )

    if request.method == "POST":
        form = BugReportManagementForm(
            request.POST,
            instance=report,
        )

        if form.is_valid():
            update_bug_report(
                report=report,
                status=form.cleaned_data["status"],
                admin_notes=form.cleaned_data["admin_notes"],
                request=request,
            )

            messages.success(
                request,
                "Bug report updated.",
            )

            return redirect(
                "administration:bug_report_detail",
                report_id=report.pk,
            )

    else:
        form = BugReportManagementForm(
            instance=report,
        )

    return render(
        request,
        "administration/bug_report_detail.html",
        {
            "report": report,
            "form": form,
        },
    )


def message_report_audit_values(report):
    """Return the message-report fields stored in an audit record."""
    return {
        "message_id": report.message_id,
        "conversation_id": report.reported_conversation_id,
        "message_sender_id": report.message_sender_id,
        "reporter_id": report.reporter_id,
        "status": report.status,
        "reviewed_by_id": report.reviewed_by_id,
    }


@login_required
def message_report_list(request):
    """Show message reports for review."""
    require_message_report_access(request.user)

    status = request.GET.get(
        "status",
        "",
    ).strip()

    valid_statuses = {
        value
        for value, label in MessageReport.Status.choices
    }

    if status not in valid_statuses:
        status = ""

    reports = MessageReport.objects.select_related(
        "reporter",
        "message_sender",
    ).all()

    if status:
        reports = reports.filter(
            status=status,
        )

    reports = reports.order_by(
        "-created_at",
        "-pk",
    )

    paginator = Paginator(
        reports,
        25,
    )

    page = paginator.get_page(
        request.GET.get("page"),
    )

    query_parameters = request.GET.copy()
    query_parameters.pop("page", None)

    return render(
        request,
        "administration/message_reports.html",
        {
            "page": page,
            "reports": page.object_list,
            "status_choices": MessageReport.Status.choices,
            "selected_status": status,
            "filter_query": query_parameters.urlencode(),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def message_report_detail(request, report_id):
    """Show and resolve one message report."""
    require_message_report_access(request.user)

    report = get_object_or_404(
        MessageReport.objects.select_related(
            "reporter",
            "message_sender",
            "reviewed_by",
        ),
        pk=report_id,
    )

    form = None

    if report.status == MessageReport.Status.OPEN:
        form = MessageReportReviewForm(
            request.POST or None
        )

        if request.method == "POST" and form.is_valid():
            old_value = message_report_audit_values(report)

            try:
                report = resolve_message_report(
                    user=request.user,
                    report=report,
                    status=form.cleaned_data["status"],
                    resolution_note=form.cleaned_data["resolution_note"],
                )
            except ValidationError as error:
                form.add_error(
                    None,
                    " ".join(error.messages)
                    if hasattr(error, "messages")
                    else str(error),
                )
            else:
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=AuditLog.Action.UPDATE,
                    target_type="MessageReport",
                    target_id=report.pk,
                    target_label=str(report),
                    old_value=old_value,
                    new_value=message_report_audit_values(report),
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                    notes="Direct message report reviewed.",
                )

                messages.success(
                    request,
                    "Message report updated.",
                )

                return redirect(
                    "administration:message_report_detail",
                    report_id=report.pk,
                )

    elif request.method == "POST":
        messages.error(
            request,
            "Only an open report can be reviewed.",
        )

        return redirect(
            "administration:message_report_detail",
            report_id=report.pk,
        )

    return render(
        request,
        "administration/message_report_detail.html",
        {
            "report": report,
            "form": form,
        },
    )


@login_required
@require_GET
def member_roster_export(request):
    """Download the member roster as a spreadsheet."""
    if not has_any_permission(request.user, ("accounts.change_user",)):
        raise PermissionDenied

    search = request.GET.get("search", "").strip()[:150]
    role = request.GET.get("role", "").strip()

    members = User.objects.filter(
        account_status=AccountStatus.MEMBER,
        is_active=True,
    )

    if search:
        members = members.filter(
            Q(username__icontains=search)
            | Q(eldvatten_name__icontains=search)
            | Q(display_name__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(email__icontains=search)
        )

    if role == "member":
        members = members.filter(is_staff=False, is_superuser=False)
    elif role == "staff":
        members = members.filter(is_staff=True, is_superuser=False)
    elif role == "superuser":
        members = members.filter(is_superuser=True)

    def current(model, *related):
        return model.objects.filter(
            ended_at__isnull=True,
        ).select_related(*related)

    members = members.prefetch_related(
        Prefetch(
            "citizenship_records",
            queryset=current(CitizenshipRecord, "citizenship_class", "chapter"),
            to_attr="roster_citizenships",
        ),
        Prefetch(
            "social_rank_records",
            queryset=current(UserSocialRank, "social_rank"),
            to_attr="roster_ranks",
        ),
        Prefetch(
            "household_memberships",
            queryset=current(HouseholdMembership, "household"),
            to_attr="roster_households",
        ),
        Prefetch(
            "household_leadership_records",
            queryset=current(HouseholdLeadership, "household", "leadership_type"),
            to_attr="roster_leadership",
        ),
        Prefetch(
            "office_records",
            queryset=current(UserOffice, "office", "chapter"),
            to_attr="roster_offices",
        ),
        Prefetch(
            "governance_memberships",
            queryset=current(GovernanceMembership, "governance_body"),
            to_attr="roster_governance",
        ),
        Prefetch(
            "order_memberships",
            queryset=current(OrderMembership, "order", "order_rank"),
            to_attr="roster_orders",
        ),
        Prefetch(
            "community_group_memberships",
            queryset=current(GroupMembership, "community_group"),
            to_attr="roster_groups",
        ),
    ).order_by("username", "pk")

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="eldvatten-member-roster-{timezone.localdate():%Y-%m-%d}.csv"'
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"

    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow((
        "EldVatten Name",
        "Username",
        "Citizenship Class",
        "Chapter",
        "Social Rank",
        "Households",
        "Household Leadership",
        "Offices",
        "Governance Bodies",
        "Orders",
        "Community Groups",
    ))

    def join_names(values):
        return "; ".join(sorted(set(values), key=str.casefold))

    def safe_cell(value):
        value = str(value) if value is not None else ""
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(
            ("\t", "\r", "\n")
        ):
            return "'" + value
        return value

    for member in members.iterator(chunk_size=200):
        writer.writerow([
            safe_cell(value)
            for value in (
                member.community_name,
                member.username,
                join_names(
                    record.citizenship_class.name
                    for record in member.roster_citizenships
                ),
                join_names(
                    record.chapter.name
                    for record in member.roster_citizenships
                ),
                join_names(
                    record.social_rank.name
                    for record in member.roster_ranks
                ),
                join_names(
                    record.household.name
                    for record in member.roster_households
                ),
                join_names(
                    f"{record.leadership_type.name} ({record.household.name})"
                    for record in member.roster_leadership
                ),
                join_names(
                    f"{record.office.name} ({record.chapter.name})"
                    for record in member.roster_offices
                ),
                join_names(
                    record.governance_body.name
                    for record in member.roster_governance
                ),
                join_names(
                    f"{record.order.name} ({record.order_rank.name})"
                    if record.order_rank_id
                    else record.order.name
                    for record in member.roster_orders
                ),
                join_names(
                    record.community_group.name
                    for record in member.roster_groups
                ),
            )
        ])

    return response


@login_required
def account_list(request):
    """Show accounts for administration."""
    require_account_access(request.user)

    search = request.GET.get(
        "search",
        "",
    ).strip()[:150]

    status = request.GET.get(
        "status",
        "",
    ).strip()

    role = request.GET.get(
        "role",
        "",
    ).strip()

    valid_statuses = {
        value
        for value, label in AccountStatus.choices
    }

    if status not in valid_statuses:
        status = ""

    if role not in {
        "",
        "member",
        "staff",
        "superuser",
    }:
        role = ""

    accounts = User.objects.all()

    if search:
        accounts = accounts.filter(
            Q(username__icontains=search)
            | Q(eldvatten_name__icontains=search)
            | Q(display_name__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(email__icontains=search)
        )

    if status:
        accounts = accounts.filter(
            account_status=status,
        )

    if role == "member":
        accounts = accounts.filter(
            is_staff=False,
            is_superuser=False,
        )

    elif role == "staff":
        accounts = accounts.filter(
            is_staff=True,
            is_superuser=False,
        )

    elif role == "superuser":
        accounts = accounts.filter(
            is_superuser=True,
        )

    accounts = accounts.order_by(
        "-date_joined",
        "-pk",
    )

    paginator = Paginator(
        accounts,
        25,
    )

    page = paginator.get_page(
        request.GET.get("page"),
    )

    query_parameters = request.GET.copy()
    query_parameters.pop("page", None)

    return render(
        request,
        "administration/accounts.html",
        {
            "page": page,
            "accounts": page.object_list,
            "status_choices": AccountStatus.choices,
            "filters": {
                "search": search,
                "status": status,
                "role": role,
            },
            "filter_query": query_parameters.urlencode(),
            "pending_count": User.objects.filter(
                account_status=AccountStatus.PENDING,
            ).count(),
            "member_count": User.objects.filter(
                account_status=AccountStatus.MEMBER,
            ).count(),
            "suspended_count": User.objects.filter(
                account_status=AccountStatus.SUSPENDED,
            ).count(),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def account_detail(request, user_id):
    """Show and update one account."""
    require_account_access(request.user)

    account = get_object_or_404(
        User.objects.prefetch_related("groups"),
        pk=user_id,
    )

    allow_approval = can_approve_membership(
        request.user
    )

    allow_status_management = (
        can_manage_account_status(request.user)
    )

    allow_security_management = (
        can_manage_account_security(request.user)
    )

    status_form = AccountStatusForm(
        instance=account,
        actor=request.user,
    )

    activation_form = AccountActivationForm(
        instance=account,
    )

    group_form = AccountGroupForm(
        instance=account,
    )

    if request.method == "POST":
        action = request.POST.get(
            "action",
            "",
        )

        if action == "status":
            if not (
                allow_approval
                or allow_status_management
            ):
                raise PermissionDenied

            status_form = AccountStatusForm(
                request.POST,
                instance=account,
                actor=request.user,
            )

            if status_form.is_valid():
                change_account_status(
                    account=account,
                    status=status_form.cleaned_data[
                        "account_status"
                    ],
                    request=request,
                )

                messages.success(
                    request,
                    "Membership status updated.",
                )

                return redirect(
                    "administration:account_detail",
                    user_id=account.pk,
                )

        elif action == "activation":
            if not allow_security_management:
                raise PermissionDenied

            activation_form = AccountActivationForm(
                request.POST,
                instance=account,
            )

            if activation_form.is_valid():
                set_account_active(
                    account=account,
                    is_active=activation_form.cleaned_data[
                        "is_active"
                    ],
                    request=request,
                )

                messages.success(
                    request,
                    "Account activation updated.",
                )

                return redirect(
                    "administration:account_detail",
                    user_id=account.pk,
                )

        elif action == "groups":
            if not allow_security_management:
                raise PermissionDenied

            group_form = AccountGroupForm(
                request.POST,
                instance=account,
            )

            if group_form.is_valid():
                set_account_groups(
                    account=account,
                    groups=group_form.cleaned_data[
                        "groups"
                    ],
                    request=request,
                )

                messages.success(
                    request,
                    "Administrative roles updated.",
                )

                return redirect(
                    "administration:account_detail",
                    user_id=account.pk,
                )

        else:
            raise PermissionDenied

    account_audit_logs = []

    if has_any_permission(
        request.user,
        ("audit.view_auditlog",),
    ):
        account_audit_logs = (
            AuditLog.objects
            .filter(
                target_id=str(account.pk),
                target_type__in=(
                    "user account",
                    "application role",
                ),
            )
            .order_by(
                "-recorded_at",
                "-pk",
            )[:10]
        )

    return render(
        request,
        "administration/account_detail.html",
        {
            "account": account,
            "status_form": status_form,
            "activation_form": activation_form,
            "group_form": group_form,
            "allow_approval": allow_approval,
            "allow_status_management": (
                allow_status_management
            ),
            "allow_security_management": (
                allow_security_management
            ),
            "account_audit_logs": account_audit_logs,
        },
    )
