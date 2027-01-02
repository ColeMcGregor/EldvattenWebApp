"""Organization management views."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from administration.permissions import has_any_permission
from administration.sections import (
    get_organization_accessible_routes,
    get_organization_management_areas,
)
from audit.models import AuditLog
from audit.services import record_audit_event

from .forms import (
    ChapterForm,
    ChapterStatusForm,
    HouseholdForm,
    HouseholdMembershipForm,
    HouseholdLeadershipTypeForm,
    HouseholdLeadershipAssignmentForm,
    CitizenshipClassForm,
    SocialRankForm,
    CitizenshipAssignmentForm,
    SocialRankAssignmentForm,
    OfficeForm,
    GovernanceBodyForm,
    OfficeAssignmentForm,
    GovernanceMembershipForm,
    OrderForm,
    OrderRankForm,
    OrderMembershipForm,
    CommunityGroupForm,
    GroupMembershipForm,
    InitiateSponsorshipForm,
)
from .models import (
    Chapter,
    ChapterStatus,
    CitizenshipRecord,
    Household,
    HouseholdMembership,
    HouseholdLeadership,
    HouseholdLeadershipType,
    UserOffice,
    CitizenshipClass,
    SocialRank,
    UserSocialRank,
    Office,
    GovernanceBody,
    GovernanceMembership,
    Order,
    OrderRank,
    OrderMembership,
    CommunityGroup,
    GroupMembership,
    InitiateSponsorship,
)


def can_view_chapters(user):
    """Return whether the user may view chapters."""
    return has_any_permission(
        user,
        (
            "organization.view_chapter",
            "organization.add_chapter",
            "organization.change_chapter",
        ),
    )


def can_edit_chapters(user):
    """Return whether the user may edit chapters."""
    return has_any_permission(
        user,
        ("organization.change_chapter",),
    )


CHAPTER_TABS = (
    ("Chapters", "organization:chapter_manage"),
    ("Chapter Statuses", "organization:chapter_status_manage"),
)


def chapter_status_audit_values(status):
    """Return the chapter-status fields stored in an audit record."""
    return {
        "name": status.name,
        "description": status.description,
        "is_selectable": status.is_selectable,
        "allows_new_citizens": status.allows_new_citizens,
    }


def chapter_tabs_for(user, active_route):
    """Return the chapter management tabs this user may open."""
    accessible = get_organization_accessible_routes(user)
    return [
        {
            "title": title,
            "url": reverse(route),
            "active": route == active_route,
        }
        for title, route in CHAPTER_TABS
        if route in accessible
    ]


def chapter_audit_values(chapter):
    """Return the chapter fields stored in an audit record."""
    return {
        "name": chapter.name,
        "description": chapter.description,
        "status": chapter.status.name,
    }


# The registry/inspector UI is a read-only layer over the existing audited views.
# Keeping it here avoids a new app, module, URL route, or JavaScript dependency.
REGISTRY_RELATIONS = {
    "chapter_manage": (
        (CitizenshipRecord, "chapter", "Citizens", ("citizenship_class",)),
        (UserOffice, "chapter", "Officers", ("office",)),
    ),
    "household_manage": (
        (HouseholdMembership, "household", "Members", ()),
        (HouseholdLeadership, "household", "Leaders", ("leadership_type",)),
    ),
    "household_leadership_manage": (
        (HouseholdLeadership, "leadership_type", "Leaders", ("household",)),
    ),
    "citizenship_manage": (
        (CitizenshipRecord, "citizenship_class", "Citizens", ("chapter",)),
    ),
    "social_rank_manage": (
        (UserSocialRank, "social_rank", "Rank Holders", ()),
    ),
    "office_manage": (
        (UserOffice, "office", "Officers", ("chapter",)),
    ),
    "governance_manage": (
        (GovernanceMembership, "governance_body", "Members", ()),
    ),
    "order_manage": (
        (OrderMembership, "order", "Members", ("order_rank",)),
    ),
    "order_rank_manage": (
        (OrderMembership, "order_rank", "Rank Holders", ("order",)),
    ),
    "community_group_manage": (
        (GroupMembership, "community_group", "Members", ()),
    ),
    "sponsorship_manage": (
        (InitiateSponsorship, "initiate", "Sponsorships", ("sponsor",)),
    ),
}


def _registry_link(request, **updates):
    """Build selection and pagination URLs while keeping filters."""
    parameters = request.GET.copy()
    for key in ("action", "edit", "assignment"):
        parameters.pop(key, None)
    for key, value in updates.items():
        if value is None:
            parameters.pop(key, None)
        else:
            parameters[key] = str(value)
    query = parameters.urlencode()
    return f"{request.path}?{query}" if query else request.path


def _registry_selected(request, items):
    """Only select a record present on the current, already-filtered page."""
    raw = request.GET.get("selected")
    if raw is None:
        return items[0] if items else None
    if not raw.isdecimal() or len(raw) > 18:
        return None
    selected_id = int(raw)
    return next((item for item in items if item.pk == selected_id), None)


def _registry_can_read_relationship(user, model):
    name = model._meta.model_name
    return has_any_permission(user, (
        f"organization.view_{name}",
        f"organization.add_{name}",
        f"organization.change_{name}",
    ))


def _registry_status(record):
    if hasattr(record, "status"):
        return str(record.status)
    if hasattr(record, "is_selectable"):
        return "Selectable" if record.is_selectable else "Not selectable"
    if hasattr(record, "is_assignable"):
        return "Accepting" if record.is_assignable else "Unavailable"
    return ""


def _registry_relationships(request, context, selected, source=None):
    """Return paginated relationships for one selected record."""
    route = request.resolver_match.url_name
    results = []
    relations = REGISTRY_RELATIONS.get(route, ())
    for index, (model, foreign_key, title, extra_fields) in enumerate(relations):
        if not _registry_can_read_relationship(request.user, model):
            continue

        queryset = (source if model is InitiateSponsorship else model.objects.all())
        queryset = queryset.filter(**{f"{foreign_key}_id": selected.pk})
        person_field = "initiate" if model is InitiateSponsorship else "user"
        queryset = queryset.select_related(person_field, *extra_fields).order_by(
            "-started_at", "-pk"
        )

        current_key = f"reg_{index}_current"
        history_key = f"reg_{index}_history"
        current_page = Paginator(queryset.filter(ended_at__isnull=True), 25).get_page(
            request.GET.get(current_key)
        )
        history_page = Paginator(queryset.filter(ended_at__isnull=False), 25).get_page(
            request.GET.get(history_key)
        )

        def serialize(page):
            records = []
            for item in page.object_list:
                person = getattr(item, person_field)
                details = [
                    value.community_name if name == "sponsor" else str(value)
                    for name in extra_fields
                    if (value := getattr(item, name)) is not None
                ]
                if model is InitiateSponsorship:
                    details.append(item.get_sponsor_type_display())
                records.append({
                    "id": item.pk,
                    "name": person.community_name,
                    "details": " · ".join(details),
                    "started_at": item.started_at,
                    "ended_at": item.ended_at,
                })
            return records

        current_title = (context.get("assignment_current_title")
                         if index == 0 and route not in ("chapter_manage", "order_rank_manage")
                         else None) or f"Current {title}"
        history_title = (context.get("assignment_history_title")
                         if index == 0 and route not in ("chapter_manage", "order_rank_manage")
                         else None) or f"{title} History"
        end_allowed = (index == 0 and route not in ("chapter_manage", "order_rank_manage")
                       and context.get("can_end", False))
        results.append({
            "title": title,
            "current_title": current_title,
            "history_title": history_title,
            "current": serialize(current_page),
            "history": serialize(history_page),
            "current_count": current_page.paginator.count,
            "history_count": history_page.paginator.count,
            "has_details": bool(extra_fields) or model is InitiateSponsorship,
            "details_title": "Sponsor / Type" if model is InitiateSponsorship else "Details",
            "can_end": end_allowed,
            "end_label": context.get("assignment_end_label", "End Record"),
            "current_prev": (_registry_link(request, **{current_key: current_page.previous_page_number()})
                             if current_page.has_previous() else ""),
            "current_next": (_registry_link(request, **{current_key: current_page.next_page_number()})
                             if current_page.has_next() else ""),
            "history_prev": (_registry_link(request, history_open=1, **{history_key: history_page.previous_page_number()})
                             if history_page.has_previous() else ""),
            "history_next": (_registry_link(request, history_open=1, **{history_key: history_page.next_page_number()})
                             if history_page.has_next() else ""),
            "current_page_label": f"Page {current_page.number} of {current_page.paginator.num_pages}",
            "history_page_label": f"Page {history_page.number} of {history_page.paginator.num_pages}",
            "history_open": request.GET.get("history_open") == "1",
        })
    return results


def render_organization_register(request, context):
    """Compose the registry and inspector without changing write handlers."""
    route = request.resolver_match.url_name
    sponsorships = context.pop("_registry_sponsorship_source", None)

    if route == "sponsorship_manage":
        # Sponsorships have no definition model; use initiates as the register.
        User = get_user_model()
        initiates = User.objects.filter(
            pk__in=sponsorships.order_by().values("initiate_id")
        ).order_by("username", "pk")
        page = Paginator(initiates, 25).get_page(request.GET.get("page"))
        items = list(page.object_list)
    else:
        page = context["page"]
        items = list(page.object_list)

    selected = _registry_selected(request, items)
    relations = REGISTRY_RELATIONS.get(route, ())
    counts = {}
    if items and relations and _registry_can_read_relationship(request.user, relations[0][0]):
        model, field, _, _ = relations[0]
        source = sponsorships if model is InitiateSponsorship else model.objects.all()
        counts = {
            row[field]: row["total"]
            for row in source.filter(
                ended_at__isnull=True, **{f"{field}_id__in": [item.pk for item in items]}
            ).order_by().values(field).annotate(total=Count("pk"))
        }

    register = []
    for idx, item in enumerate(items):
        old = (context.get("records") or [])
        row = old[idx] if idx < len(old) and route != "sponsorship_manage" else {}
        register.append({
            "id": item.pk,
            "name": item.community_name if route == "sponsorship_manage" else item.name,
            "status": row.get("status_label") or (
                "Initiate" if route == "sponsorship_manage" else _registry_status(item)
            ),
            "count": counts.get(item.pk),
            "selected": selected is not None and item.pk == selected.pk,
            "url": _registry_link(
                request, selected=item.pk, history_open=None, reg_0_current=None, reg_0_history=None,
                reg_1_current=None, reg_1_history=None,
            ),
        })

    inspector = None
    if selected is not None:
        facts = []
        if route != "sponsorship_manage":
            for key, label in (
                ("status", "Chapter status"), ("is_assignable", "Accepting new entries"),
                ("is_selectable", "Selectable"),
                ("allows_new_citizens", "Accepts new citizens"),
                ("uses_ranks", "Uses ranks"), ("rank_order", "Display order"),
            ):
                if hasattr(selected, key):
                    value = getattr(selected, key)
                    facts.append({"label": label, "value": (
                        "Yes" if value else "No") if isinstance(value, bool) else str(value)})
        groups = _registry_relationships(request, context, selected, sponsorships)
        inspector = {
            "id": selected.pk,
            "name": selected.community_name if route == "sponsorship_manage" else selected.name,
            "description": getattr(selected, "description", ""),
            "status": "" if route == "sponsorship_manage" else _registry_status(selected),
            "facts": facts,
            "groups": groups,
            "count": counts.get(selected.pk),
            "can_accept": getattr(selected, "is_assignable", True),
            "edit_url": _registry_link(request, edit=selected.pk, selected=selected.pk) + "#organization-form",
            "assign_url": _registry_link(request, assignment="create", selected=selected.pk) + "#assignment-form",
            "selected_url": _registry_link(request, selected=selected.pk),
            "detail_url": "",
        }
        if route != "sponsorship_manage":
            for row in context.get("records", []):
                if row.get("id") == selected.pk:
                    inspector["detail_url"] = row.get("detail_url", "")
                    break
        # The forms remain bound to their existing POST endpoints. Selecting a
        # definition preselects it only for a new (unbound) relationship form.
        form = context.get("assignment_form")
        if form is not None and not form.is_bound and groups and relations:
            selected_field = relations[0][1]
            if selected_field in form.fields:
                form.initial[selected_field] = selected.pk

    # Keep all register filters/page context when entering a form or submitting it.
    context["registry_form_action"] = _registry_link(
        request,
        **({"edit": request.GET.get("edit")} if context.get("form_mode") == "edit"
           else {"action": "create"} if context.get("form_mode") == "create"
           else {}),
    )
    context["registry_assignment_form_action"] = _registry_link(request, assignment="create")

    context["registry"] = {
        "items": register,
        "page": page,
        "count": page.paginator.count,
        "previous": (_registry_link(request, page=page.previous_page_number(), selected=None)
                     if page.has_previous() else ""),
        "next": (_registry_link(request, page=page.next_page_number(), selected=None)
                 if page.has_next() else ""),
        "page_label": f"Page {page.number} of {page.paginator.num_pages}",
        "show_count": bool(relations) and bool(counts or any(
            _registry_can_read_relationship(request.user, relation[0])
            for relation in relations[:1]
        )),
    }
    context["inspector"] = inspector
    return render(request, "administration/organization_manage.html", context)


def _redirect_to_registry(request, manage_url):
    """Preserve an explicit inspector selection after a successful POST."""
    selected = request.GET.get("selected", "")
    if selected.isdecimal() and len(selected) <= 18:
        return redirect(_registry_link(request, selected=selected))
    return redirect(manage_url)


@login_required
def organization_index(request):
    """Show the organization landing page."""
    areas = get_organization_management_areas(request.user)

    if not areas:
        raise PermissionDenied

    return render(
        request,
        "administration/organization_index.html",
        {"areas": areas},
    )


@login_required
@require_http_methods(["GET", "POST"])
def chapter_manage(request):
    """Create, edit, or list chapters."""
    can_add = has_any_permission(
        request.user,
        ("organization.add_chapter",),
    )

    can_edit = can_edit_chapters(request.user)

    if not can_view_chapters(request.user):
        raise PermissionDenied

    manage_url = reverse(
        "organization:chapter_manage",
    )

    search = request.GET.get(
        "search",
        "",
    ).strip()[:150]

    status = request.GET.get(
        "status",
        "",
    ).strip()

    action = request.GET.get(
        "action",
        "",
    ).strip()

    edit_id = request.GET.get(
        "edit",
        "",
    ).strip()

    form = None
    form_mode = None
    form_action = ""
    chapter = None
    old_value = None

    if action == "create":
        if not can_add:
            raise PermissionDenied

        form_mode = "create"
        form_action = (
            f"{manage_url}?action=create"
        )

    elif edit_id:
        if not can_edit:
            raise PermissionDenied

        chapter = get_object_or_404(
            Chapter.objects.select_related("status"),
            pk=edit_id,
        )

        form_mode = "edit"
        form_action = (
            f"{manage_url}?edit={chapter.pk}"
        )

        old_value = chapter_audit_values(
            chapter,
        )

    if request.method == "POST":
        if form_mode is None:
            raise PermissionDenied

        form = ChapterForm(
            request.POST,
            instance=chapter,
        )

        if form.is_valid():
            with transaction.atomic():
                saved_chapter = form.save()

                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=(
                        AuditLog.Action.UPDATE
                        if chapter is not None
                        else AuditLog.Action.CREATE
                    ),
                    target_type="chapter",
                    target_id=saved_chapter.pk,
                    target_label=saved_chapter.name,
                    old_value=old_value,
                    new_value=chapter_audit_values(saved_chapter),
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )

            messages.success(
                request,
                (
                    "Chapter updated successfully."
                    if chapter is not None
                    else "Chapter created successfully."
                ),
            )

            return _redirect_to_registry(request, manage_url)

    elif form_mode:
        form = ChapterForm(
            instance=chapter,
        )

    chapters = Chapter.objects.select_related(
        "status",
    ).all()

    if search:
        chapters = chapters.filter(
            Q(name__icontains=search)
            | Q(description__icontains=search)
        )

    if status:
        if ChapterStatus.objects.filter(
            pk=status,
        ).exists():
            chapters = chapters.filter(
                status_id=status,
            )
        else:
            status = ""

    chapters = chapters.order_by(
        "name",
        "pk",
    )

    paginator = Paginator(
        chapters,
        25,
    )

    page = paginator.get_page(
        request.GET.get("page"),
    )

    records = []

    for item in page.object_list:
        records.append({
            "id": item.pk,
            "name": item.name,
            "status_label": item.status.name,
            "description": item.description,
            "detail_url": reverse(
                "organization:chapter_detail",
                kwargs={
                    "chapter_id": item.pk,
                },
            ),
            "can_edit": can_edit,
            "edit_url": (
                f"{manage_url}?edit={item.pk}"
                if can_edit
                else ""
            ),
        })

    status_filters = []

    for chapter_status in ChapterStatus.objects.order_by(
        "name",
    ):
        status_filters.append({
            "value": str(chapter_status.pk),
            "label": chapter_status.name,
            "selected": (
                status == str(chapter_status.pk)
            ),
        })

    query_parameters = request.GET.copy()

    for parameter in (
        "page",
        "action",
        "edit",
    ):
        query_parameters.pop(
            parameter,
            None,
        )

    return render_organization_register(
        request,
        {
            "title": "Chapters",
            "singular_title": "Chapter",
            "description": (
                "Manage EldVatten chapters, "
                "their descriptions, and statuses."
            ),
            "manage_url": manage_url,
            "create_url": (
                f"{manage_url}?action=create"
            ),
            "can_add": can_add,
            "can_edit": can_edit,
            "form": form,
            "form_mode": form_mode,
            "form_action": form_action,
            "records": records,
            "page": page,
            "search": search,
            "status_filters": status_filters,
            "filter_query": (
                query_parameters.urlencode()
            ),
            "tabs": chapter_tabs_for(request.user, "organization:chapter_manage"),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def chapter_status_manage(request):
    """Create, edit, or list chapter statuses."""
    can_view = has_any_permission(
        request.user, ("organization.view_chapterstatus",),
    )
    can_add = has_any_permission(
        request.user, ("organization.add_chapterstatus",),
    )
    can_edit = has_any_permission(
        request.user, ("organization.change_chapterstatus",),
    )
    if not (can_view or can_add or can_edit):
        raise PermissionDenied

    manage_url = reverse("organization:chapter_status_manage")
    search = request.GET.get("search", "").strip()[:150]
    status_filter = request.GET.get("status", "").strip()
    action = request.GET.get("action", "").strip()
    edit_id = request.GET.get("edit", "").strip()

    status_instance = None
    previous_values = None
    form = None
    form_mode = None
    form_action = ""

    if action == "create":
        if not can_add:
            raise PermissionDenied
        form_mode = "create"
        form_action = f"{manage_url}?action=create"
    elif edit_id:
        if not can_edit:
            raise PermissionDenied
        status_instance = get_object_or_404(ChapterStatus, pk=edit_id)
        previous_values = chapter_status_audit_values(status_instance)
        form_mode = "edit"
        form_action = f"{manage_url}?edit={status_instance.pk}"

    if request.method == "POST":
        if form_mode is None:
            raise PermissionDenied
        form = ChapterStatusForm(request.POST, instance=status_instance)
        if form.is_valid():
            # The status definition and its audit record commit together.
            with transaction.atomic():
                saved_status = form.save()
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=(
                        AuditLog.Action.UPDATE
                        if status_instance is not None
                        else AuditLog.Action.CREATE
                    ),
                    target_type=ChapterStatus._meta.verbose_name,
                    target_id=saved_status.pk,
                    target_label=saved_status.name,
                    old_value=previous_values,
                    new_value=chapter_status_audit_values(saved_status),
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )

            messages.success(
                request,
                (
                    "Chapter status updated successfully."
                    if status_instance is not None
                    else "Chapter status created successfully."
                ),
            )
            return _redirect_to_registry(request, manage_url)
    elif form_mode:
        form = ChapterStatusForm(instance=status_instance)

    statuses = ChapterStatus.objects.all()
    if search:
        statuses = statuses.filter(
            Q(name__icontains=search) | Q(description__icontains=search)
        )

    if status_filter == "selectable":
        statuses = statuses.filter(is_selectable=True)
    elif status_filter == "unavailable":
        statuses = statuses.filter(is_selectable=False)
    elif status_filter == "accepting":
        statuses = statuses.filter(allows_new_citizens=True)
    elif status_filter == "closed":
        statuses = statuses.filter(allows_new_citizens=False)
    else:
        status_filter = ""

    page = Paginator(
        statuses.order_by("name", "pk"), 25,
    ).get_page(request.GET.get("page"))

    records = [
        {
            "id": item.pk,
            "name": item.name,
            "status_label": (
                ("Selectable" if item.is_selectable else "Not selectable")
                + " · "
                + (
                    "Allows new citizens"
                    if item.allows_new_citizens
                    else "No new citizens"
                )
            ),
            "description": item.description,
            "detail_url": "",
            "can_edit": can_edit,
            "edit_url": (
                f"{manage_url}?edit={item.pk}" if can_edit else ""
            ),
        }
        for item in page.object_list
    ]

    query_parameters = request.GET.copy()
    for parameter in ("page", "action", "edit"):
        query_parameters.pop(parameter, None)

    return render_organization_register(
        request,
        {
            "title": "Chapter Statuses",
            "singular_title": "Chapter Status",
            "description": (
                "Manage which statuses can be assigned to chapters and "
                "whether chapters with each status may receive new citizens. "
                "Existing chapters retain their current status."
            ),
            "manage_url": manage_url,
            "create_url": f"{manage_url}?action=create",
            "can_add": can_add,
            "can_edit": can_edit,
            "form": form,
            "form_mode": form_mode,
            "form_action": form_action,
            "records": records,
            "page": page,
            "search": search,
            "status_filters": [
                {
                    "value": "selectable",
                    "label": "Selectable for chapters",
                    "selected": status_filter == "selectable",
                },
                {
                    "value": "unavailable",
                    "label": "Not selectable for chapters",
                    "selected": status_filter == "unavailable",
                },
                {
                    "value": "accepting",
                    "label": "Allows new citizens",
                    "selected": status_filter == "accepting",
                },
                {
                    "value": "closed",
                    "label": "Does not allow new citizens",
                    "selected": status_filter == "closed",
                },
            ],
            "filter_query": query_parameters.urlencode(),
            "tabs": chapter_tabs_for(
                request.user, "organization:chapter_status_manage"
            ),
        },
    )


@login_required
@require_http_methods(["GET"])
def chapter_detail(request, chapter_id):
    """Show one chapter and its members."""
    if not can_view_chapters(request.user):
        raise PermissionDenied

    chapter = get_object_or_404(
        Chapter.objects.select_related(
            "status",
        ),
        pk=chapter_id,
    )

    manage_url = reverse(
        "organization:chapter_manage",
    )

    can_edit = can_edit_chapters(
        request.user,
    )

    can_view_citizenships = has_any_permission(
        request.user,
        (
            "organization.view_citizenshiprecord",
            "organization.add_citizenshiprecord",
            "organization.change_citizenshiprecord",
        ),
    )
    can_view_officers = has_any_permission(
        request.user,
        (
            "organization.view_useroffice",
            "organization.add_useroffice",
            "organization.change_useroffice",
        ),
    )

    citizenship_records = []
    if can_view_citizenships:
        citizenship_records = list(
            CitizenshipRecord.objects.filter(
                chapter=chapter,
            ).select_related(
                "user",
                "citizenship_class",
            ).order_by(
                "user__username",
                "-started_at",
            )
        )

    office_records = []
    if can_view_officers:
        office_records = list(
            UserOffice.objects.filter(
                chapter=chapter,
            ).select_related(
                "user",
                "office",
            ).order_by(
                "office__name",
                "user__username",
                "-started_at",
            )
        )

    current_citizens = []
    former_citizens = []
    current_officers = []
    former_officers = []

    for record in citizenship_records:
        item = {
            "name": record.user.community_name,
            "details": record.citizenship_class.name,
            "started_at": record.started_at,
            "ended_at": record.ended_at,
        }

        if record.ended_at is None:
            current_citizens.append(item)
        else:
            former_citizens.append(item)

    for record in office_records:
        item = {
            "name": record.user.community_name,
            "details": record.office.name,
            "started_at": record.started_at,
            "ended_at": record.ended_at,
        }

        if record.ended_at is None:
            current_officers.append(item)
        else:
            former_officers.append(item)

    fields = [
        {
            "label": "Name",
            "value": chapter.name,
        },
        {
            "label": "Description",
            "value": chapter.description or "Not provided",
        },
        {
            "label": "Status",
            "value": chapter.status.name,
        },
        {
            "label": "Accepting New Citizens",
            "value": (
                "Yes"
                if chapter.status.allows_new_citizens
                else "No"
            ),
        },
        {
            "label": "Created",
            "value": chapter.created_at,
        },
        {
            "label": "Last Updated",
            "value": chapter.updated_at,
        },
    ]

    sections = []

    if can_view_officers:
        sections.append(
            {
                "title": "Current Officers",
                "description": (
                    "Members currently holding "
                    "chapter offices."
                ),
                "count": len(current_officers),
                "items": current_officers,
                "empty_message": (
                    "No current officers recorded."
                ),
            }
        )

    if can_view_citizenships:
        sections.append(
            {
                "title": "Current Citizens",
                "description": (
                    "Members currently associated "
                    "with this chapter through "
                    "their citizenship records."
                ),
                "count": len(current_citizens),
                "items": current_citizens,
                "empty_message": (
                    "No current citizens recorded."
                ),
            }
        )

    if can_view_officers:
        sections.append(
            {
                "title": "Former Officers",
                "description": (
                    "Historical chapter officer "
                    "appointments."
                ),
                "count": len(former_officers),
                "items": former_officers,
                "empty_message": (
                    "No former officers recorded."
                ),
            }
        )

    if can_view_citizenships:
        sections.append(
            {
                "title": "Former Citizens",
                "description": (
                    "Historical chapter "
                    "citizenship records."
                ),
                "count": len(former_citizens),
                "items": former_citizens,
                "empty_message": (
                    "No former citizens recorded."
                ),
            }
        )

    return render(
        request,
        "administration/organization_detail.html",
        {
            "title": "Chapters",
            "singular_title": "Chapter",
            "record": chapter,
            "description": (
                "Chapter information, current "
                "membership, leadership, "
                "and historical assignments."
            ),
            "manage_url": manage_url,
            "can_edit": can_edit,
            "edit_url": (
                f"{manage_url}?edit={chapter.pk}"
                if can_edit
                else ""
            ),
            "fields": fields,
            "sections": sections,
        },
    )


def can_view_households(user):
    """Return whether the user may view households."""
    return has_any_permission(
        user,
        (
            "organization.view_household",
            "organization.add_household",
            "organization.change_household",
        ),
    )


def can_edit_households(user):
    """Return whether the user may edit households."""
    return has_any_permission(
        user,
        ("organization.change_household",),
    )


HOUSEHOLD_TABS = (
    ("Households & Memberships", "organization:household_manage"),
    ("Leadership", "organization:household_leadership_manage"),
)


def household_audit_values(household):
    """Return the household fields stored in an audit record."""
    return {
        "name": household.name,
        "description": household.description,
        "is_assignable": household.is_assignable,
    }


@login_required
@require_http_methods(["GET", "POST"])
def household_manage(request):
    """Create, edit, or list households."""
    can_add = has_any_permission(
        request.user,
        ("organization.add_household",),
    )
    can_edit = can_edit_households(request.user)
    can_assign = has_any_permission(
        request.user,
        ("organization.add_householdmembership",),
    )
    can_end = has_any_permission(
        request.user,
        ("organization.change_householdmembership",),
    )
    can_view_assignments = has_any_permission(
        request.user,
        (
            "organization.view_householdmembership",
            "organization.add_householdmembership",
            "organization.change_householdmembership",
        ),
    )

    if not (can_view_households(request.user) or can_view_assignments):
        raise PermissionDenied

    manage_url = reverse("organization:household_manage")
    search = request.GET.get("search", "").strip()[:150]
    status = request.GET.get("status", "").strip()
    action = request.GET.get("action", "").strip()
    edit_id = request.GET.get("edit", "").strip()
    show_assignment_form = request.GET.get("assignment") == "create"

    form = None
    form_mode = None
    form_action = ""
    household = None
    old_value = None
    assignment_form = None

    if action == "create":
        if not can_add:
            raise PermissionDenied
        form_mode = "create"
        form_action = f"{manage_url}?action=create"

    elif edit_id:
        if not can_edit:
            raise PermissionDenied
        household = get_object_or_404(Household, pk=edit_id)
        form_mode = "edit"
        form_action = f"{manage_url}?edit={household.pk}"
        old_value = household_audit_values(household)

    if show_assignment_form and not can_assign:
        raise PermissionDenied

    if request.method == "POST" and request.POST.get("operation") == "assign":
        if not can_assign:
            raise PermissionDenied
        assignment_form = HouseholdMembershipForm(request.POST)
        show_assignment_form = True

        if assignment_form.is_valid():
            assignment = assignment_form.save(commit=False)
            assignment.changed_by = request.user
            try:
                with transaction.atomic():
                    assignment.save()
                    record_audit_event(
                        actor=request.user,
                        request=request,
                        action=AuditLog.Action.ASSIGN,
                        target_type=HouseholdMembership._meta.verbose_name,
                        target_id=assignment.pk,
                        target_label=str(assignment),
                        new_value={
                            "user_id": assignment.user_id,
                            "household_id": assignment.household_id,
                            "started_at": assignment.started_at.isoformat(),
                            "notes": assignment.notes,
                        },
                        source=AuditLog.Source.WEB_APP,
                        method=AuditLog.Method.MANUAL,
                    )
            except IntegrityError:
                if HouseholdMembership.objects.filter(
                    user=assignment.user,
                    household=assignment.household,
                    ended_at__isnull=True,
                ).exists():
                    assignment_form.add_error(
                        "user",
                        "This member already belongs to this household.",
                    )
                else:
                    raise
            else:
                messages.success(request, "Household membership recorded.")
                return _redirect_to_registry(request, manage_url)

    elif request.method == "POST" and request.POST.get("operation") == "end":
        if not can_end:
            raise PermissionDenied

        try:
            assignment_id = int(request.POST.get("assignment_id", ""))
        except (ValueError, TypeError):
            raise Http404("Household membership not found.") from None

        with transaction.atomic():
            assignment = get_object_or_404(
                HouseholdMembership.objects.select_for_update().select_related(
                    "user", "household",
                ),
                pk=assignment_id,
                ended_at__isnull=True,
            )
            today = timezone.localdate()

            if assignment.started_at > today:
                messages.error(
                    request,
                    "Cannot end a future-dated assignment. "
                    "Correct its start date first.",
                )
            else:
                assignment.ended_at = today
                assignment.changed_by = request.user
                assignment.save(update_fields=[
                    "ended_at", "changed_by", "updated_at",
                ])
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=AuditLog.Action.REMOVE,
                    target_type=HouseholdMembership._meta.verbose_name,
                    target_id=assignment.pk,
                    target_label=str(assignment),
                    old_value={"ended_at": None},
                    new_value={"ended_at": today.isoformat()},
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )
                messages.success(
                    request,
                    "Household membership ended. The history was preserved.",
                )

        return _redirect_to_registry(request, manage_url)

    elif request.method == "POST":
        if form_mode is None:
            raise PermissionDenied

        form = HouseholdForm(request.POST, instance=household)
        if form.is_valid():
            with transaction.atomic():
                saved_household = form.save()
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=(
                        AuditLog.Action.UPDATE
                        if household is not None
                        else AuditLog.Action.CREATE
                    ),
                    target_type="household",
                    target_id=saved_household.pk,
                    target_label=saved_household.name,
                    old_value=old_value,
                    new_value=household_audit_values(saved_household),
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )
            messages.success(
                request,
                (
                    "Household updated successfully."
                    if household is not None
                    else "Household created successfully."
                ),
            )
            return _redirect_to_registry(request, manage_url)

    elif form_mode:
        form = HouseholdForm(instance=household)

    if show_assignment_form and assignment_form is None:
        assignment_form = HouseholdMembershipForm()

    households = Household.objects.all()
    if search:
        households = households.filter(
            Q(name__icontains=search)
            | Q(description__icontains=search)
        )

    if status == "assignable":
        households = households.filter(is_assignable=True)
    elif status == "unavailable":
        households = households.filter(is_assignable=False)
    else:
        status = ""

    page = Paginator(
        households.order_by("name", "pk"),
        25,
    ).get_page(request.GET.get("page"))

    can_view_details = can_view_households(request.user)
    records = [
        {
            "id": item.pk,
            "name": item.name,
            "status_label": (
                "Accepting new members"
                if item.is_assignable
                else "Not accepting new members"
            ),
            "description": item.description,
            "detail_url": (
                reverse(
                    "organization:household_detail",
                    kwargs={"household_id": item.pk},
                )
                if can_view_details
                else ""
            ),
            "can_edit": can_edit,
            "edit_url": (
                f"{manage_url}?edit={item.pk}"
                if can_edit else ""
            ),
        }
        for item in page.object_list
    ]

    current_assignments = []
    assignment_history = []
    history_page = None

    if can_view_assignments:
        assignments = HouseholdMembership.objects.select_related(
            "user", "household",
        ).order_by("-started_at", "-pk")
        current = assignments.filter(ended_at__isnull=True)
        past = assignments.filter(ended_at__isnull=False)

        for assignment in current:
            current_assignments.append({
                "id": assignment.pk,
                "name": assignment.user.community_name,
                "details": assignment.household.name,
                "started_at": assignment.started_at,
                "ended_at": None,
            })

        history_page = Paginator(past, 25).get_page(
            request.GET.get("history_page")
        )
        for assignment in history_page.object_list:
            assignment_history.append({
                "id": assignment.pk,
                "name": assignment.user.community_name,
                "details": assignment.household.name,
                "started_at": assignment.started_at,
                "ended_at": assignment.ended_at,
            })

    query_parameters = request.GET.copy()
    for parameter in ("page", "history_page", "action", "edit", "assignment"):
        query_parameters.pop(parameter, None)

    return render_organization_register(
        request,
        {
            "title": "Households",
            "singular_title": "Household",
            "description": (
                "Manage EldVatten households and their "
                "availability for new members."
            ),
            "manage_url": manage_url,
            "create_url": f"{manage_url}?action=create",
            "can_add": can_add,
            "can_edit": can_edit,
            "form": form,
            "form_mode": form_mode,
            "form_action": form_action,
            "records": records,
            "page": page,
            "search": search,
            "status_filters": [
                {
                    "value": "assignable",
                    "label": "Available for assignments",
                    "selected": status == "assignable",
                },
                {
                    "value": "unavailable",
                    "label": "Not accepting new assignments",
                    "selected": status == "unavailable",
                },
            ],
            "filter_query": query_parameters.urlencode(),
            "tabs": [
                {
                    "title": label,
                    "url": reverse(route),
                    "active": route == "organization:household_manage",
                }
                for label, route in HOUSEHOLD_TABS
                if route in get_organization_accessible_routes(request.user)
            ],
            "assignment_title": "Household Membership",
            "assignment_list_title": "Household Members",
            "assignment_create_action": "Add Member",
            "assignment_form_title": "Add Household Member",
            "assignment_submit_label": "Add Member",
            "assignment_end_label": "End Membership",
            "assignment_current_title": "Current Members",
            "assignment_history_title": "Membership History",
            "assignment_secondary_heading": "Household",
            "assignment_empty_current": "No current household members recorded.",
            "assignment_empty_history": "No former household members recorded.",
            "assignment_form": assignment_form,
            "show_assignment_form": show_assignment_form,
            "can_assign": can_assign,
            "can_end": can_end,
            "can_view_assignments": can_view_assignments,
            "current_assignments": current_assignments,
            "assignment_history": assignment_history,
            "history_page": history_page,
        },
    )


@login_required
@require_http_methods(["GET"])
def household_detail(request, household_id):
    """Show one household and its members."""
    if not can_view_households(request.user):
        raise PermissionDenied

    household = get_object_or_404(Household, pk=household_id)
    manage_url = reverse("organization:household_manage")
    can_edit = can_edit_households(request.user)

    can_view_memberships = has_any_permission(
        request.user,
        (
            "organization.view_householdmembership",
            "organization.add_householdmembership",
            "organization.change_householdmembership",
        ),
    )
    can_view_leadership = has_any_permission(
        request.user,
        (
            "organization.view_householdleadership",
            "organization.add_householdleadership",
            "organization.change_householdleadership",
        ),
    )

    memberships = []
    if can_view_memberships:
        memberships = HouseholdMembership.objects.filter(
            household=household,
        ).select_related("user").order_by(
            "user__username", "-started_at",
        )

    leaderships = []
    if can_view_leadership:
        leaderships = HouseholdLeadership.objects.filter(
            household=household,
        ).select_related(
            "user", "leadership_type",
        ).order_by(
            "leadership_type__name", "user__username", "-started_at",
        )

    current_members = []
    former_members = []
    current_leaders = []
    former_leaders = []

    for record in memberships:
        item = {
            "name": record.user.community_name,
            "details": "Household member",
            "started_at": record.started_at,
            "ended_at": record.ended_at,
        }
        if record.ended_at is None:
            current_members.append(item)
        else:
            former_members.append(item)

    for record in leaderships:
        item = {
            "name": record.user.community_name,
            "details": record.leadership_type.name,
            "started_at": record.started_at,
            "ended_at": record.ended_at,
        }
        if record.ended_at is None:
            current_leaders.append(item)
        else:
            former_leaders.append(item)

    sections = []

    if can_view_leadership:
        sections.append(
            {
                "title": "Current Leadership",
                "description": "Current household leadership assignments.",
                "count": len(current_leaders),
                "items": current_leaders,
                "empty_message": "No current leaders recorded.",
            }
        )

    if can_view_memberships:
        sections.append(
            {
                "title": "Current Members",
                "description": "Current household memberships.",
                "count": len(current_members),
                "items": current_members,
                "empty_message": "No current members recorded.",
            }
        )

    if can_view_leadership:
        sections.append(
            {
                "title": "Former Leadership",
                "description": "Historical household leadership assignments.",
                "count": len(former_leaders),
                "items": former_leaders,
                "empty_message": "No former leaders recorded.",
            }
        )

    if can_view_memberships:
        sections.append(
            {
                "title": "Former Members",
                "description": "Historical household memberships.",
                "count": len(former_members),
                "items": former_members,
                "empty_message": "No former members recorded.",
            }
        )

    return render(
        request,
        "administration/organization_detail.html",
        {
            "title": "Households",
            "singular_title": "Household",
            "record": household,
            "description": (
                "Household information, current members, "
                "leadership, and historical assignments."
            ),
            "manage_url": manage_url,
            "can_edit": can_edit,
            "edit_url": (
                f"{manage_url}?edit={household.pk}"
                if can_edit else ""
            ),
            "fields": [
                {"label": "Name", "value": household.name},
                {
                    "label": "Description",
                    "value": household.description or "Not provided",
                },
                {
                    "label": "Available for New Assignments",
                    "value": "Yes" if household.is_assignable else "No",
                },
                {"label": "Created", "value": household.created_at},
                {"label": "Last Updated", "value": household.updated_at},
            ],
            "sections": sections,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def household_leadership_manage(request):
    # The existing definition/assignment view handles both leadership types
    # and their appointments. It does not require household membership.
    """Manage household leadership types and assignments."""
    options = {
        "model": HouseholdLeadershipType,
        "form_class": HouseholdLeadershipTypeForm,
        "assignment_model": HouseholdLeadership,
        "assignment_form_class": HouseholdLeadershipAssignmentForm,
        "route_name": "organization:household_leadership_manage",
        "title": "Household Leadership Types",
        "singular_title": "Household Leadership Type",
        "assignment_title": "Household Leadership Appointment",
        "assignment_fields": ("household", "leadership_type"),
        "assignment_labels": {
            "assignment_list_title": "Household Leaders",
            "assignment_create_action": "Appoint Leader",
            "assignment_form_title": "Appoint Household Leader",
            "assignment_submit_label": "Appoint Leader",
            "assignment_end_label": "End Appointment",
            "assignment_current_title": "Current Leaders",
            "assignment_history_title": "Leadership History",
            "assignment_primary_heading": "Leader",
            "assignment_secondary_heading": "Household / Position",
            "assignment_empty_current": "No current household leaders recorded.",
            "assignment_empty_history": "No former household leaders recorded.",
        },
        "tabs": HOUSEHOLD_TABS,
    }

    return organization_definition_manage(request, **options)


CURRENT_ASSIGNMENT_UNIQUE_FIELDS = {
    CitizenshipRecord: ("user",),
    UserSocialRank: ("user",),
    UserOffice: ("user", "office", "chapter"),
    GovernanceMembership: ("user", "governance_body"),
    OrderMembership: ("user", "order"),
    GroupMembership: ("user", "community_group"),
    HouseholdLeadership: ("user", "household", "leadership_type"),
}


# Citizenship classes and social ranks share the same management layout, but
# remain separate models with distinct assignment history and permissions.
def organization_definition_manage(
    request, *, model, form_class, assignment_model, assignment_form_class,
    route_name, title, singular_title, assignment_title,
    assignment_fields, tabs=None, detail_route=None, detail_kwarg=None,
    extra_definition_fields=(), assignment_labels=None,
):
    """Create or edit a shared organization definition."""
    model_name = model._meta.model_name
    assignment_name = assignment_model._meta.model_name
    can_add = has_any_permission(request.user, (f"organization.add_{model_name}",))
    can_edit = has_any_permission(request.user, (f"organization.change_{model_name}",))
    can_view = has_any_permission(request.user, (f"organization.view_{model_name}",))
    can_assign = has_any_permission(request.user, (f"organization.add_{assignment_name}",))
    can_end = has_any_permission(request.user, (f"organization.change_{assignment_name}",))
    can_view_assignments = has_any_permission(
        request.user,
        (
            f"organization.view_{assignment_name}",
            f"organization.add_{assignment_name}",
            f"organization.change_{assignment_name}",
        ),
    )
    if not (can_add or can_edit or can_view or can_view_assignments):
        raise PermissionDenied

    manage_url = reverse(route_name)
    search = request.GET.get("search", "").strip()[:150]
    status = request.GET.get("status", "").strip()
    action = request.GET.get("action", "").strip()
    edit_id = request.GET.get("edit", "").strip()
    show_assignment_form = request.GET.get("assignment") == "create"

    instance = None
    form = None
    form_mode = None
    form_action = ""
    old_values = None
    assignment_form = None

    if action == "create":
        if not can_add:
            raise PermissionDenied
        form_mode = "create"
        form_action = f"{manage_url}?action=create"
    elif edit_id:
        if not can_edit:
            raise PermissionDenied
        instance = get_object_or_404(model, pk=edit_id)
        old_values = {
            "name": instance.name,
            "description": instance.description,
            "is_assignable": instance.is_assignable,
            **{field: getattr(instance, field) for field in extra_definition_fields},
        }
        form_mode = "edit"
        form_action = f"{manage_url}?edit={instance.pk}"

    if show_assignment_form and not can_assign:
        raise PermissionDenied

    if request.method == "POST" and request.POST.get("operation") == "assign":
        if not can_assign:
            raise PermissionDenied
        assignment_form = assignment_form_class(request.POST)
        show_assignment_form = True
        if assignment_form.is_valid():
            assignment = assignment_form.save(commit=False)
            assignment.changed_by = request.user
            audit_values = {
                "user_id": assignment.user_id,
                "started_at": assignment.started_at.isoformat(),
                "notes": assignment.notes,
            }
            for field in assignment_fields:
                audit_values[f"{field}_id"] = getattr(assignment, f"{field}_id")

            try:
                with transaction.atomic():
                    assignment.save()
                    record_audit_event(
                        actor=request.user,
                        request=request,
                        action=AuditLog.Action.ASSIGN,
                        target_type=assignment_model._meta.verbose_name,
                        target_id=assignment.pk,
                        target_label=str(assignment),
                        new_value=audit_values,
                        source=AuditLog.Source.WEB_APP,
                        method=AuditLog.Method.MANUAL,
                    )
            except IntegrityError:
                conflict_fields = {
                    f"{field}_id": getattr(assignment, f"{field}_id")
                    for field in CURRENT_ASSIGNMENT_UNIQUE_FIELDS[assignment_model]
                }
                if assignment_model.objects.filter(
                    **conflict_fields,
                    ended_at__isnull=True,
                ).exists():
                    assignment_form.add_error(
                        "user",
                        "This member already has an active record for this "
                        "selection. End it before adding another.",
                    )
                else:
                    raise
            else:
                messages.success(request, f"{assignment_title} recorded.")
                return _redirect_to_registry(request, manage_url)

    elif request.method == "POST" and request.POST.get("operation") == "end":
        if not can_end:
            raise PermissionDenied
        try:
            assignment_id = int(request.POST.get("assignment_id", ""))
        except (ValueError, TypeError):
            raise Http404("Assignment not found.") from None

        with transaction.atomic():
            assignment = get_object_or_404(
                assignment_model.objects.select_for_update().select_related("user"),
                pk=assignment_id,
                ended_at__isnull=True,
            )
            today = timezone.localdate()
            if assignment.started_at > today:
                messages.error(
                    request,
                    "Cannot end a future-dated assignment. "
                    "Correct its start date first.",
                )
            else:
                assignment.ended_at = today
                assignment.changed_by = request.user
                assignment.save(
                    update_fields=["ended_at", "changed_by", "updated_at"]
                )
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=AuditLog.Action.REMOVE,
                    target_type=assignment_model._meta.verbose_name,
                    target_id=assignment.pk,
                    target_label=str(assignment),
                    old_value={"ended_at": None},
                    new_value={"ended_at": today.isoformat()},
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )
                messages.success(
                    request,
                    f"{assignment_title} ended. The history was preserved.",
                )
        return _redirect_to_registry(request, manage_url)

    elif request.method == "POST":
        if form_mode is None:
            raise PermissionDenied
        form = form_class(request.POST, instance=instance)
        if form.is_valid():
            with transaction.atomic():
                saved = form.save()
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=(
                        AuditLog.Action.UPDATE
                        if instance is not None
                        else AuditLog.Action.CREATE
                    ),
                    target_type=model._meta.verbose_name,
                    target_id=saved.pk,
                    target_label=saved.name,
                    old_value=old_values,
                    new_value={
                        "name": saved.name,
                        "description": saved.description,
                        "is_assignable": saved.is_assignable,
                        **{
                            field: getattr(saved, field)
                            for field in extra_definition_fields
                        },
                    },
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )
            messages.success(
                request,
                f"{singular_title} {'updated' if instance is not None else 'created'} successfully.",
            )
            return _redirect_to_registry(request, manage_url)

    elif form_mode:
        form = form_class(instance=instance)

    if show_assignment_form and assignment_form is None:
        assignment_form = assignment_form_class()

    definitions = model.objects.all()
    if search:
        definitions = definitions.filter(
            Q(name__icontains=search) | Q(description__icontains=search)
        )
    if status == "assignable":
        definitions = definitions.filter(is_assignable=True)
    elif status == "unavailable":
        definitions = definitions.filter(is_assignable=False)
    else:
        status = ""
    page = Paginator(definitions.order_by("name", "pk"), 25).get_page(
        request.GET.get("page")
    )
    records = [
        {
            "id": item.pk,
            "name": item.name,
            "status_label": "Available" if item.is_assignable else "Unavailable",
            "description": item.description,
            "detail_url": (
                reverse(detail_route, kwargs={detail_kwarg: item.pk})
                if detail_route and (can_view or can_edit or can_add)
                else ""
            ),
            "can_edit": can_edit,
            "edit_url": f"{manage_url}?edit={item.pk}" if can_edit else "",
        }
        for item in page.object_list
    ]

    current_assignments = []
    assignment_history = []
    if can_view_assignments:
        assignments = assignment_model.objects.select_related(
            "user", *assignment_fields,
        ).order_by("-started_at", "-pk")
        # Keep current assignments visible and bound the historical list.
        current = assignments.filter(ended_at__isnull=True)
        past = assignments.filter(ended_at__isnull=False)
        for assignment in current:
            current_assignments.append({
                "id": assignment.pk,
                "name": assignment.user.community_name,
                "details": " · ".join(str(value) for field in assignment_fields if (value := getattr(assignment, field)) is not None),
                "started_at": assignment.started_at,
                "ended_at": None,
            })
        history_page = Paginator(past, 25).get_page(request.GET.get("history_page"))
        for assignment in history_page.object_list:
            assignment_history.append({
                "id": assignment.pk,
                "name": assignment.user.community_name,
                "details": " · ".join(str(value) for field in assignment_fields if (value := getattr(assignment, field)) is not None),
                "started_at": assignment.started_at,
                "ended_at": assignment.ended_at,
            })
    else:
        history_page = None

    filters = request.GET.copy()
    for key in ("page", "history_page", "action", "edit", "assignment"):
        filters.pop(key, None)

    return render_organization_register(
        request,
        {
            "title": title,
            "singular_title": singular_title,
            "description": f"Manage {title.lower()}, eligibility, and historical records.",
            "manage_url": manage_url,
            "create_url": f"{manage_url}?action=create",
            "can_add": can_add,
            "can_edit": can_edit,
            "form": form,
            "form_mode": form_mode,
            "form_action": form_action,
            "records": records,
            "page": page,
            "search": search,
            "status_filters": [
                {"value": "assignable", "label": "Available", "selected": status == "assignable"},
                {"value": "unavailable", "label": "Unavailable", "selected": status == "unavailable"},
            ],
            "filter_query": filters.urlencode(),
            "tabs": [
                {"title": label, "url": reverse(url_name), "active": route_name == url_name}
                for label, url_name in (tabs or (
                    ("Citizenship", "organization:citizenship_manage"),
                    ("Social Ranks", "organization:social_rank_manage"),
                ))
                if url_name in get_organization_accessible_routes(request.user)
            ],
            "assignment_title": assignment_title,
            **(assignment_labels or {}),
            "assignment_form": assignment_form,
            "show_assignment_form": show_assignment_form,
            "can_assign": can_assign,
            "can_end": can_end,
            "can_view_assignments": can_view_assignments,
            "current_assignments": current_assignments,
            "assignment_history": assignment_history,
            "history_page": history_page,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def citizenship_manage(request):
    """Manage citizenship classes and assignments."""
    return organization_definition_manage(
        request,
        model=CitizenshipClass,
        form_class=CitizenshipClassForm,
        assignment_model=CitizenshipRecord,
        assignment_form_class=CitizenshipAssignmentForm,
        route_name="organization:citizenship_manage",
        title="Citizenship Classes",
        singular_title="Citizenship Class",
        assignment_title="Citizenship Assignment",
        assignment_fields=("citizenship_class", "chapter"),
        assignment_labels={
            "assignment_list_title": "Citizens",
            "assignment_create_action": "Add Citizen",
            "assignment_form_title": "Add Citizen",
            "assignment_submit_label": "Add Citizen",
            "assignment_end_label": "End Citizenship",
            "assignment_current_title": "Current Citizens",
            "assignment_history_title": "Citizenship History",
            "assignment_primary_heading": "Citizen",
            "assignment_secondary_heading": "Citizenship Class / Chapter",
            "assignment_empty_current": "No current citizens recorded.",
            "assignment_empty_history": "No former citizens recorded.",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def social_rank_manage(request):
    """Manage social ranks and assignments."""
    return organization_definition_manage(
        request,
        model=SocialRank,
        form_class=SocialRankForm,
        assignment_model=UserSocialRank,
        assignment_form_class=SocialRankAssignmentForm,
        route_name="organization:social_rank_manage",
        title="Social Ranks",
        singular_title="Social Rank",
        assignment_title="Social Rank Assignment",
        assignment_fields=("social_rank",),
        assignment_labels={
            "assignment_list_title": "Rank Holders",
            "assignment_create_action": "Assign Rank",
            "assignment_form_title": "Assign Rank",
            "assignment_submit_label": "Assign Rank",
            "assignment_end_label": "End Rank Holding",
            "assignment_current_title": "Current Rank Holders",
            "assignment_history_title": "Rank History",
            "assignment_secondary_heading": "Rank",
            "assignment_empty_current": "No current rank holders recorded.",
            "assignment_empty_history": "No former rank holders recorded.",
        },
    )


OFFICES_GOVERNANCE_TABS = (
    ("Offices", "organization:office_manage"),
    ("Governance", "organization:governance_manage"),
)


@login_required
@require_http_methods(["GET", "POST"])
def office_manage(request):
    """Manage offices and assignments."""
    return organization_definition_manage(
        request,
        model=Office,
        form_class=OfficeForm,
        assignment_model=UserOffice,
        assignment_form_class=OfficeAssignmentForm,
        route_name="organization:office_manage",
        title="Offices",
        singular_title="Office",
        assignment_title="Office Appointment",
        assignment_fields=("office", "chapter"),
        assignment_labels={
            "assignment_list_title": "Officeholders",
            "assignment_create_action": "Appoint Officer",
            "assignment_form_title": "Appoint Officer",
            "assignment_submit_label": "Appoint Officer",
            "assignment_end_label": "End Appointment",
            "assignment_current_title": "Current Officers",
            "assignment_history_title": "Appointment History",
            "assignment_primary_heading": "Officer",
            "assignment_secondary_heading": "Office / Chapter",
            "assignment_empty_current": "No current officers recorded.",
            "assignment_empty_history": "No past officer appointments recorded.",
        },
        tabs=OFFICES_GOVERNANCE_TABS,
    )


@login_required
@require_http_methods(["GET", "POST"])
def governance_manage(request):
    """Manage governance bodies."""
    return organization_definition_manage(
        request,
        model=GovernanceBody,
        form_class=GovernanceBodyForm,
        assignment_model=GovernanceMembership,
        assignment_form_class=GovernanceMembershipForm,
        route_name="organization:governance_manage",
        title="Governance Bodies",
        singular_title="Governance Body",
        assignment_title="Governance Membership",
        assignment_fields=("governance_body",),
        assignment_labels={
            "assignment_list_title": "Council Members",
            "assignment_create_action": "Add Member",
            "assignment_form_title": "Add Council Member",
            "assignment_submit_label": "Add Member",
            "assignment_end_label": "End Membership",
            "assignment_current_title": "Current Members",
            "assignment_history_title": "Membership History",
            "assignment_secondary_heading": "Governance Body",
            "assignment_empty_current": "No current council members recorded.",
            "assignment_empty_history": "No former council members recorded.",
        },
        tabs=OFFICES_GOVERNANCE_TABS,
        detail_route="organization:governance_detail",
        detail_kwarg="body_id",
    )


@login_required
@require_http_methods(["GET"])
def governance_detail(request, body_id):
    """Show one governance body and its members."""
    can_view = has_any_permission(
        request.user,
        (
            "organization.view_governancebody",
            "organization.add_governancebody",
            "organization.change_governancebody",
        ),
    )
    if not can_view:
        raise PermissionDenied

    body = get_object_or_404(GovernanceBody, pk=body_id)
    can_edit = has_any_permission(
        request.user, ("organization.change_governancebody",),
    )
    can_view_memberships = has_any_permission(
        request.user,
        (
            "organization.view_governancemembership",
            "organization.add_governancemembership",
            "organization.change_governancemembership",
        ),
    )
    manage_url = reverse("organization:governance_manage")
    sections = []

    if can_view_memberships:
        memberships = GovernanceMembership.objects.filter(
            governance_body=body,
        ).select_related("user").order_by("user__username", "-started_at")
        current = []
        former = []
        for membership in memberships:
            item = {
                "name": membership.user.community_name,
                "details": "Governance member",
                "started_at": membership.started_at,
                "ended_at": membership.ended_at,
            }
            if membership.ended_at is None:
                current.append(item)
            else:
                former.append(item)
        sections = [
            {
                "title": "Current Members",
                "description": "Members currently serving on this governance body.",
                "count": len(current),
                "items": current,
                "empty_message": "No current members recorded.",
            },
            {
                "title": "Former Members",
                "description": "Historical governance memberships.",
                "count": len(former),
                "items": former,
                "empty_message": "No former members recorded.",
            },
        ]

    return render(
        request,
        "administration/organization_detail.html",
        {
            "title": "Governance Bodies",
            "singular_title": "Governance Body",
            "record": body,
            "description": "Governance body information and membership history.",
            "manage_url": manage_url,
            "can_edit": can_edit,
            "edit_url": f"{manage_url}?edit={body.pk}" if can_edit else "",
            "fields": [
                {"label": "Name", "value": body.name},
                {"label": "Description", "value": body.description or "Not provided"},
                {
                    "label": "Available for New Assignments",
                    "value": "Yes" if body.is_assignable else "No",
                },
                {"label": "Created", "value": body.created_at},
                {"label": "Last Updated", "value": body.updated_at},
            ],
            "sections": sections,
        },
    )


ORDERS_TABS = (
    ("Orders", "organization:order_manage"),
    ("Order Ranks", "organization:order_rank_manage"),
)


@login_required
@require_http_methods(["GET", "POST"])
def order_manage(request):
    """Manage Orders."""
    return organization_definition_manage(
        request,
        model=Order,
        form_class=OrderForm,
        assignment_model=OrderMembership,
        assignment_form_class=OrderMembershipForm,
        route_name="organization:order_manage",
        title="Orders",
        singular_title="Order",
        assignment_title="Order Membership",
        assignment_fields=("order", "order_rank"),
        assignment_labels={
            "assignment_list_title": "Order Members",
            "assignment_create_action": "Add Member",
            "assignment_form_title": "Add Order Member",
            "assignment_submit_label": "Add Member",
            "assignment_end_label": "End Membership",
            "assignment_current_title": "Current Members",
            "assignment_history_title": "Membership History",
            "assignment_secondary_heading": "Order / Rank",
            "assignment_empty_current": "No current order members recorded.",
            "assignment_empty_history": "No former order members recorded.",
        },
        tabs=ORDERS_TABS,
        detail_route="organization:order_detail",
        detail_kwarg="order_id",
        extra_definition_fields=("uses_ranks",),
    )


@login_required
@require_http_methods(["GET", "POST"])
def order_rank_manage(request):
    """Manage ranks within an Order."""
    can_add = has_any_permission(request.user, ("organization.add_orderrank",))
    can_edit = has_any_permission(request.user, ("organization.change_orderrank",))
    can_view = has_any_permission(request.user, ("organization.view_orderrank",))
    if not (can_view or can_add or can_edit):
        raise PermissionDenied

    manage_url = reverse("organization:order_rank_manage")
    search = request.GET.get("search", "").strip()[:150]
    status = request.GET.get("status", "").strip()
    action = request.GET.get("action", "").strip()
    edit_id = request.GET.get("edit", "").strip()
    instance = None
    old_values = None
    form = None
    form_mode = None
    form_action = ""

    if action == "create":
        if not can_add:
            raise PermissionDenied
        form_mode = "create"
        form_action = f"{manage_url}?action=create"
    elif edit_id:
        if not can_edit:
            raise PermissionDenied
        instance = get_object_or_404(OrderRank, pk=edit_id)
        old_values = {
            "name": instance.name,
            "rank_order": instance.rank_order,
            "is_assignable": instance.is_assignable,
        }
        form_mode = "edit"
        form_action = f"{manage_url}?edit={instance.pk}"

    if request.method == "POST":
        if form_mode is None:
            raise PermissionDenied
        form = OrderRankForm(request.POST, instance=instance)
        if form.is_valid():
            with transaction.atomic():
                saved = form.save()
                record_audit_event(
                    actor=request.user,
                    request=request,
                    action=(
                        AuditLog.Action.UPDATE
                        if instance is not None
                        else AuditLog.Action.CREATE
                    ),
                    target_type="Order rank",
                    target_id=saved.pk,
                    target_label=saved.name,
                    old_value=old_values,
                    new_value={
                        "name": saved.name,
                        "rank_order": saved.rank_order,
                        "is_assignable": saved.is_assignable,
                    },
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )
            messages.success(request, "Order rank saved successfully.")
            return _redirect_to_registry(request, manage_url)
    elif form_mode:
        form = OrderRankForm(instance=instance)

    ranks = OrderRank.objects.all()
    if search:
        ranks = ranks.filter(name__icontains=search)
    if status == "assignable":
        ranks = ranks.filter(is_assignable=True)
    elif status == "unavailable":
        ranks = ranks.filter(is_assignable=False)
    else:
        status = ""

    page = Paginator(
        ranks.order_by("rank_order", "name", "pk"), 25,
    ).get_page(request.GET.get("page"))
    records = [
        {
            "id": rank.pk,
            "name": rank.name,
            "status_label": (
                "Available" if rank.is_assignable
                else "Unavailable"
            ),
            "description": f"Display order: {rank.rank_order}",
            "detail_url": "",
            "can_edit": can_edit,
            "edit_url": f"{manage_url}?edit={rank.pk}" if can_edit else "",
        }
        for rank in page.object_list
    ]
    query_parameters = request.GET.copy()
    for key in ("page", "action", "edit"):
        query_parameters.pop(key, None)

    return render_organization_register(
        request,
        {
            "title": "Order Ranks",
            "singular_title": "Order Rank",
            "description": "Manage the ranks used by EldVatten's ranked Orders.",
            "manage_url": manage_url,
            "create_url": f"{manage_url}?action=create",
            "can_add": can_add,
            "can_edit": can_edit,
            "form": form,
            "form_mode": form_mode,
            "form_action": form_action,
            "records": records,
            "page": page,
            "search": search,
            "status_filters": [
                {"value": "assignable", "label": "Available", "selected": status == "assignable"},
                {"value": "unavailable", "label": "Unavailable", "selected": status == "unavailable"},
            ],
            "filter_query": query_parameters.urlencode(),
            "tabs": [
                {"title": title, "url": reverse(route), "active": route == "organization:order_rank_manage"}
                for title, route in ORDERS_TABS
                if route in get_organization_accessible_routes(request.user)
            ],
        },
    )


@login_required
@require_http_methods(["GET"])
def order_detail(request, order_id):
    """Show one Order and its members."""
    can_view = has_any_permission(
        request.user,
        ("organization.view_order", "organization.add_order", "organization.change_order"),
    )
    if not can_view:
        raise PermissionDenied

    order = get_object_or_404(Order, pk=order_id)
    can_edit = has_any_permission(request.user, ("organization.change_order",))
    can_view_memberships = has_any_permission(
        request.user,
        (
            "organization.view_ordermembership",
            "organization.add_ordermembership",
            "organization.change_ordermembership",
        ),
    )
    manage_url = reverse("organization:order_manage")
    sections = []
    if can_view_memberships:
        memberships = OrderMembership.objects.filter(order=order).select_related(
            "user", "order_rank",
        ).order_by("user__username", "-started_at")
        current = []
        former = []
        for membership in memberships:
            item = {
                "name": membership.user.community_name,
                "details": (
                    membership.order_rank.name if membership.order_rank_id
                    else "Order member"
                ),
                "started_at": membership.started_at,
                "ended_at": membership.ended_at,
            }
            if membership.ended_at is None:
                current.append(item)
            else:
                former.append(item)
        sections = [
            {
                "title": "Current Members",
                "description": "Members currently belonging to this Order.",
                "count": len(current),
                "items": current,
                "empty_message": "No current members recorded.",
            },
            {
                "title": "Former Members",
                "description": "Historical Order memberships.",
                "count": len(former),
                "items": former,
                "empty_message": "No former members recorded.",
            },
        ]

    return render(
        request,
        "administration/organization_detail.html",
        {
            "title": "Orders",
            "singular_title": "Order",
            "record": order,
            "description": "Order information, membership, ranks, and history.",
            "manage_url": manage_url,
            "can_edit": can_edit,
            "edit_url": f"{manage_url}?edit={order.pk}" if can_edit else "",
            "fields": [
                {"label": "Name", "value": order.name},
                {"label": "Description", "value": order.description or "Not provided"},
                {"label": "Uses Ranks", "value": "Yes" if order.uses_ranks else "No"},
                {
                    "label": "Available for New Assignments",
                    "value": "Yes" if order.is_assignable else "No",
                },
                {"label": "Created", "value": order.created_at},
                {"label": "Last Updated", "value": order.updated_at},
            ],
            "sections": sections,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def community_group_manage(request):
    """Manage community groups."""
    return organization_definition_manage(
        request,
        model=CommunityGroup,
        form_class=CommunityGroupForm,
        assignment_model=GroupMembership,
        assignment_form_class=GroupMembershipForm,
        route_name="organization:community_group_manage",
        title="Community Groups",
        singular_title="Community Group",
        assignment_title="Group Membership",
        assignment_fields=("community_group",),
        assignment_labels={
            "assignment_list_title": "Members",
            "assignment_secondary_heading": "Group",
            "assignment_create_action": "New Member",
            "assignment_form_title": "Add Member",
            "assignment_current_title": "Current Members",
            "assignment_history_title": "Membership History",
            "assignment_submit_label": "Add Member",
            "assignment_end_label": "End Membership",
            "assignment_empty_current": "No current members recorded.",
            "assignment_empty_history": "No former members recorded.",
        },
        tabs=(("Community Groups", "organization:community_group_manage"),),
        detail_route="organization:community_group_detail",
        detail_kwarg="group_id",
    )


@login_required
@require_http_methods(["GET"])
def community_group_detail(request, group_id):
    """Show one community group and its members."""
    if not has_any_permission(
        request.user,
        (
            "organization.view_communitygroup",
            "organization.add_communitygroup",
            "organization.change_communitygroup",
        ),
    ):
        raise PermissionDenied

    group = get_object_or_404(CommunityGroup, pk=group_id)
    can_edit = has_any_permission(
        request.user, ("organization.change_communitygroup",),
    )
    can_view_memberships = has_any_permission(
        request.user,
        (
            "organization.view_groupmembership",
            "organization.add_groupmembership",
            "organization.change_groupmembership",
        ),
    )

    sections = []
    if can_view_memberships:
        memberships = GroupMembership.objects.filter(
            community_group=group,
        ).select_related("user").order_by("user__username", "-started_at")
        current = []
        former = []
        for membership in memberships:
            item = {
                "name": membership.user.community_name,
                "details": "Community group member",
                "started_at": membership.started_at,
                "ended_at": membership.ended_at,
            }
            if membership.ended_at is None:
                current.append(item)
            else:
                former.append(item)
        sections = [
            {
                "title": "Current Members",
                "description": "Members currently belonging to this group.",
                "count": len(current),
                "items": current,
                "empty_message": "No current members recorded.",
            },
            {
                "title": "Former Members",
                "description": "Historical group memberships.",
                "count": len(former),
                "items": former,
                "empty_message": "No former members recorded.",
            },
        ]

    manage_url = reverse("organization:community_group_manage")
    return render(
        request,
        "administration/organization_detail.html",
        {
            "title": "Community Groups",
            "singular_title": "Community Group",
            "record": group,
            "description": "Community group information, membership, and history.",
            "manage_url": manage_url,
            "can_edit": can_edit,
            "edit_url": f"{manage_url}?edit={group.pk}" if can_edit else "",
            "fields": [
                {"label": "Name", "value": group.name},
                {"label": "Description", "value": group.description or "Not provided"},
                {
                    "label": "Available for New Assignments",
                    "value": "Yes" if group.is_assignable else "No",
                },
                {"label": "Created", "value": group.created_at},
                {"label": "Last Updated", "value": group.updated_at},
            ],
            "sections": sections,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def sponsorship_manage(request):
    # Sponsorships are assignments without a definition model. Use the shared
    # Organization management template with its definition section hidden.
    """Manage initiate sponsorships."""
    can_assign = has_any_permission(
        request.user, ("organization.add_initiatesponsorship",),
    )
    can_end = has_any_permission(
        request.user, ("organization.change_initiatesponsorship",),
    )
    can_view = has_any_permission(
        request.user, ("organization.view_initiatesponsorship",),
    )
    if not (can_view or can_assign or can_end):
        raise PermissionDenied

    manage_url = reverse("organization:sponsorship_manage")
    show_assignment_form = request.GET.get("assignment") == "create"
    if show_assignment_form and not can_assign:
        raise PermissionDenied

    assignment_form = None

    if request.method == "POST":
        operation = request.POST.get("operation")

        if operation == "assign":
            if not can_assign:
                raise PermissionDenied
            show_assignment_form = True
            assignment_form = InitiateSponsorshipForm(request.POST)

            if assignment_form.is_valid():
                assignment = assignment_form.save(commit=False)
                assignment.changed_by = request.user
                try:
                    with transaction.atomic():
                        assignment.save()
                        record_audit_event(
                            actor=request.user,
                            request=request,
                            action=AuditLog.Action.ASSIGN,
                            target_type=InitiateSponsorship._meta.verbose_name,
                            target_id=assignment.pk,
                            target_label=str(assignment),
                            new_value={
                                "initiate_id": assignment.initiate_id,
                                "sponsor_id": assignment.sponsor_id,
                                "sponsor_type": assignment.sponsor_type,
                                "started_at": assignment.started_at.isoformat(),
                                "notes": assignment.notes,
                            },
                            source=AuditLog.Source.WEB_APP,
                            method=AuditLog.Method.MANUAL,
                        )
                except IntegrityError:
                    # Two administrators may submit at the same time. Turn a
                    # conflicting active sponsor into a useful form error.
                    if InitiateSponsorship.objects.filter(
                        initiate=assignment.initiate,
                        sponsor_type=assignment.sponsor_type,
                        ended_at__isnull=True,
                    ).exists():
                        assignment_form.add_error(
                            "sponsor_type",
                            "This initiate already has an active sponsor of "
                            "this type. End it before adding another.",
                        )
                    else:
                        raise
                else:
                    messages.success(request, "Sponsorship recorded.")
                    return _redirect_to_registry(request, manage_url)

        elif operation == "end":
            if not can_end:
                raise PermissionDenied
            try:
                sponsorship_id = int(request.POST.get("assignment_id", ""))
            except (ValueError, TypeError):
                raise Http404("Sponsorship not found.") from None
            with transaction.atomic():
                sponsorship = get_object_or_404(
                    InitiateSponsorship.objects.select_for_update()
                    .select_related("initiate", "sponsor"),
                    pk=sponsorship_id,
                    ended_at__isnull=True,
                )
                today = timezone.localdate()
                if sponsorship.started_at > today:
                    messages.error(
                        request,
                        "Cannot end a future-dated sponsorship before its "
                        "start date.",
                    )
                else:
                    sponsorship.ended_at = today
                    sponsorship.changed_by = request.user
                    sponsorship.save(
                        update_fields=["ended_at", "changed_by", "updated_at"],
                    )
                    record_audit_event(
                        actor=request.user,
                        request=request,
                        action=AuditLog.Action.REMOVE,
                        target_type=InitiateSponsorship._meta.verbose_name,
                        target_id=sponsorship.pk,
                        target_label=str(sponsorship),
                        old_value={"ended_at": None},
                        new_value={"ended_at": today.isoformat()},
                        source=AuditLog.Source.WEB_APP,
                        method=AuditLog.Method.MANUAL,
                    )
                    messages.success(
                        request,
                        "Sponsorship ended. Its history was preserved.",
                    )
            return _redirect_to_registry(request, manage_url)

        else:
            raise PermissionDenied

    if show_assignment_form and assignment_form is None:
        assignment_form = InitiateSponsorshipForm()

    search = request.GET.get("search", "").strip()[:150]
    sponsor_type = request.GET.get("type", "").strip()
    allowed_types = {choice for choice, _ in InitiateSponsorship.SponsorType.choices}
    if sponsor_type not in allowed_types:
        sponsor_type = ""

    sponsorships = InitiateSponsorship.objects.select_related(
        "initiate", "sponsor",
    )
    if search:
        sponsorships = sponsorships.filter(
            Q(initiate__username__icontains=search)
            | Q(initiate__display_name__icontains=search)
            | Q(initiate__eldvatten_name__icontains=search)
            | Q(sponsor__username__icontains=search)
            | Q(sponsor__display_name__icontains=search)
            | Q(sponsor__eldvatten_name__icontains=search)
        )
    if sponsor_type:
        sponsorships = sponsorships.filter(sponsor_type=sponsor_type)

    sponsorships = sponsorships.order_by("-started_at", "-pk")
    current_page = Paginator(
        sponsorships.filter(ended_at__isnull=True), 25,
    ).get_page(request.GET.get("current_page"))
    history_page = Paginator(
        sponsorships.filter(ended_at__isnull=False), 25,
    ).get_page(request.GET.get("history_page"))

    def display_record(record):
        return {
            "id": record.pk,
            "initiate": record.initiate.community_name,
            "sponsor": record.sponsor.community_name,
            "sponsor_type": record.get_sponsor_type_display(),
            "name": record.initiate.community_name,
            "extra_values": (
                record.sponsor.community_name,
                record.get_sponsor_type_display(),
            ),
            "started_at": record.started_at,
            "ended_at": record.ended_at,
        }

    current_sponsorships = [
        display_record(record) for record in current_page.object_list
    ]
    sponsorship_history = [
        display_record(record) for record in history_page.object_list
    ]

    filters = request.GET.copy()
    for key in ("current_page", "history_page", "assignment"):
        filters.pop(key, None)

    return render_organization_register(
        request,
        {
            "_registry_sponsorship_source": sponsorships,
            "title": "Initiate Sponsorships",
            "description": (
                "Record primary and secondary sponsors, manage active "
                "sponsorships, and review sponsorship history."
            ),
            "manage_url": manage_url,
            "assignments_only": True,
            "assignment_title": "Sponsorship",
            "assignment_primary_heading": "Initiate",
            "assignment_extra_headers": ("Sponsor", "Type"),
            "assignment_create_action": "Assign Sponsor",
            "assignment_form_title": "Assign Sponsor",
            "assignment_submit_label": "Assign Sponsor",
            "assignment_end_label": "End Sponsorship",
            "assignment_current_title": "Current Sponsorships",
            "assignment_history_title": "Sponsorship History",
            "can_assign": can_assign,
            "can_end": can_end,
            "can_view_assignments": True,
            "assignment_form": assignment_form,
            "show_assignment_form": show_assignment_form,
            "search": search,
            "search_field_label": "Initiate or sponsor",
            "search_placeholder": "Search by name or username",
            "selected_type": sponsor_type,
            "sponsor_types": [
                {
                    "value": value,
                    "label": label,
                    "selected": value == sponsor_type,
                }
                for value, label in InitiateSponsorship.SponsorType.choices
            ],
            "status_filter_name": "type",
            "status_filter_label": "Sponsor type",
            "status_filter_default": "All types",
            "status_filters": [
                {
                    "value": value,
                    "label": label,
                    "selected": value == sponsor_type,
                }
                for value, label in InitiateSponsorship.SponsorType.choices
            ],
            "current_page": current_page,
            "history_page": history_page,
            "current_sponsorships": current_sponsorships,
            "sponsorship_history": sponsorship_history,
            "current_assignments": current_sponsorships,
            "assignment_history": sponsorship_history,
            "filter_query": filters.urlencode(),
        },
    )