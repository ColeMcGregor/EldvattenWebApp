"""Action list, detail, and management views."""


from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, CharField, Count, F, IntegerField, Q, Value, When
from django.db.models.functions import Coalesce, Concat, NullIf, Trim
from django.forms import inlineformset_factory
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import AccountStatus
from audit.models import AuditLog
from audit.services import record_audit_event
from community.services import get_accessible_threads, user_can_access_thread

from .forms import ActionForm, ActionTargetForm
from .models import Action, ActionAssignment, ActionTarget
from .services import notify_action_updated, sync_action_assignments


ActionTargetFormSet = inlineformset_factory(
    Action,
    ActionTarget,
    form=ActionTargetForm,
    extra=1,
    can_delete=True,
)


def is_member(user):
    """Return whether the user is an active member."""
    return (
        user.is_authenticated
        and user.is_active
        and user.account_status == AccountStatus.MEMBER
    )


def action_values(action):
    """Return the action fields stored in an audit record."""
    return {
        "title": action.title,
        "instructions": action.instructions,
        "external_url": action.external_url,
        "deadline": action.deadline.isoformat() if action.deadline else None,
        "is_required": action.is_required,
        "created_by_id": action.created_by_id,
        "linked_thread_ids": sorted(
            action.linked_threads.values_list("id", flat=True)
        ),
    }


def target_values(target):
    """Return the target fields stored in an audit record."""
    return {
        "action_id": target.action_id,
        "user_id": target.user_id,
        "citizenship_class_id": target.citizenship_class_id,
        "social_rank_id": target.social_rank_id,
        "office_id": target.office_id,
        "chapter_id": target.chapter_id,
        "household_id": target.household_id,
        "governance_body_id": target.governance_body_id,
        "order_id": target.order_id,
        "order_rank_id": target.order_rank_id,
        "community_group_id": target.community_group_id,
        "household_leadership_type_id": target.household_leadership_type_id,
    }


def assignment_values(assignment):
    """Return the assignment fields stored in an audit record."""
    return {
        "action_id": assignment.action_id,
        "user_id": assignment.user_id,
        "status": assignment.status,
        "is_active": assignment.is_active,
        "assigned_at": (
            assignment.assigned_at.isoformat()
            if assignment.assigned_at else None
        ),
        "unassigned_at": (
            assignment.unassigned_at.isoformat()
            if assignment.unassigned_at else None
        ),
        "opened_at": (
            assignment.opened_at.isoformat()
            if assignment.opened_at else None
        ),
        "completed_at": (
            assignment.completed_at.isoformat()
            if assignment.completed_at else None
        ),
    }


def action_form_for_user(user, *args, **kwargs):
    """Return an action form limited to what this user may edit."""
    form = ActionForm(*args, **kwargs)
    form.fields["linked_threads"].queryset = get_accessible_threads(user)
    return form


def record_target_changes(*, action, request, old_values):
    """Audit added and removed action targets."""
    current_targets = {
        target.pk: target
        for target in action.targets.all()
    }

    for target_id, target in current_targets.items():
        old_value = old_values.get(target_id)
        new_value = target_values(target)

        if old_value is None:
            record_audit_event(
                action=AuditLog.Action.CREATE,
                target_type="ActionTarget",
                target_id=target_id,
                target_label=str(target),
                actor=request.user,
                request=request,
                old_value=None,
                new_value=new_value,
                effective_at=target.created_at,
                source=AuditLog.Source.WEB_APP,
                method=AuditLog.Method.MANUAL,
            )
        elif old_value != new_value:
            record_audit_event(
                action=AuditLog.Action.UPDATE,
                target_type="ActionTarget",
                target_id=target_id,
                target_label=str(target),
                actor=request.user,
                request=request,
                old_value=old_value,
                new_value=new_value,
                source=AuditLog.Source.WEB_APP,
                method=AuditLog.Method.MANUAL,
            )

    for target_id, old_value in old_values.items():
        if target_id in current_targets:
            continue

        record_audit_event(
            action=AuditLog.Action.DELETE,
            target_type="ActionTarget",
            target_id=target_id,
            target_label=f"Target for {action}",
            actor=request.user,
            request=request,
            old_value=old_value,
            new_value=None,
            source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
        )


@login_required
def action_list(request):
    """Show the member's assigned actions."""
    if not is_member(request.user):
        raise PermissionDenied

    assignments = (
        ActionAssignment.objects
        .filter(user=request.user, is_active=True)
        .select_related("action", "action__created_by")
    )

    outstanding_assignments = list(
        assignments
        .exclude(status=ActionAssignment.Status.COMPLETED)
        .order_by(
            F("action__deadline").asc(nulls_last=True),
            "-assigned_at",
        )
    )
    completed_assignments = list(
        assignments
        .filter(status=ActionAssignment.Status.COMPLETED)
        .order_by("-completed_at", "-assigned_at")
    )

    return render(
        request,
        "actions/action_list.html",
        {
            "assignments": outstanding_assignments + completed_assignments,
            "outstanding_assignments": outstanding_assignments,
            "completed_assignments": completed_assignments,
        },
    )


@login_required
@transaction.atomic
def action_detail(request, action_id):
    """Show one assigned action and the member's progress."""
    if not is_member(request.user):
        raise PermissionDenied

    assignment = get_object_or_404(
        ActionAssignment.objects
        .select_for_update()
        .select_related("action", "action__created_by")
        .prefetch_related("action__linked_threads"),
        action_id=action_id,
        user=request.user,
        is_active=True,
    )

    if assignment.status == ActionAssignment.Status.NOT_STARTED:
        old_value = assignment_values(assignment)
        assignment.mark_opened()

        record_audit_event(
            action=AuditLog.Action.UPDATE,
            target_type="ActionAssignment",
            target_id=assignment.id,
            target_label=str(assignment),
            actor=request.user,
            request=request,
            old_value=old_value,
            new_value=assignment_values(assignment),
            effective_at=assignment.opened_at,
            source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
            notes="Member opened assigned action.",
        )

    visible_linked_threads = [
        thread
        for thread in assignment.action.linked_threads.all()
        if user_can_access_thread(request.user, thread)
    ]

    return render(
        request,
        "actions/action_detail.html",
        {
            "action": assignment.action,
            "assignment": assignment,
            "visible_linked_threads": visible_linked_threads,
        },
    )


@login_required
@permission_required(
    ("actions.add_action", "actions.view_action"),
    raise_exception=True,
)
@transaction.atomic
def action_create(request):
    """Create an action and assign it to the resolved targets."""
    action = Action(created_by=request.user)
    post_data = request.POST if request.method == "POST" else None
    form = action_form_for_user(
        request.user,
        post_data,
        instance=action,
    )
    target_formset = ActionTargetFormSet(
        post_data,
        instance=action,
    )

    if request.method == "POST":
        form_is_valid = form.is_valid()
        targets_are_valid = target_formset.is_valid()

        if form_is_valid and targets_are_valid:
            action = form.save(commit=False)
            action.created_by = request.user
            action.save()
            form.save_m2m()

            target_formset.instance = action
            target_formset.save()

            record_audit_event(
                action=AuditLog.Action.CREATE,
                target_type="Action",
                target_id=action.id,
                target_label=str(action),
                actor=request.user,
                request=request,
                old_value=None,
                new_value=action_values(action),
                effective_at=action.created_at,
                source=AuditLog.Source.WEB_APP,
                method=AuditLog.Method.MANUAL,
            )
            record_target_changes(
                action=action,
                request=request,
                old_values={},
            )

            activated_assignments, _ = sync_action_assignments(
                action,
                actor=request.user,
                request=request,
                source=AuditLog.Source.WEB_APP,
                method=AuditLog.Method.MANUAL,
            )

            messages.success(
                request,
                "Action created. "
                f"{len(activated_assignments)} assignment(s) activated.",
            )
            return redirect("actions:manage_detail", action_id=action.id)

    return render(
        request,
        "actions/action_form.html",
        {
            "form": form,
            "target_formset": target_formset,
            "page_title": "Create Action",
            "editing": False,
        },
    )


@login_required
@permission_required(
    ("actions.change_action", "actions.view_action"),
    raise_exception=True,
)
@transaction.atomic
def action_edit(request, action_id):
    """Edit an action and resync its assignments."""
    action = get_object_or_404(Action, id=action_id)
    old_action_value = action_values(action)
    old_target_values = {
        target.id: target_values(target)
        for target in action.targets.all()
    }

    previously_linked_thread_ids = set(
        action.linked_threads.values_list("id", flat=True)
    )

    post_data = request.POST if request.method == "POST" else None
    form = action_form_for_user(
        request.user,
        post_data,
        instance=action,
    )
    target_formset = ActionTargetFormSet(
        post_data,
        instance=action,
    )

    if request.method == "POST":
        form_is_valid = form.is_valid()
        targets_are_valid = target_formset.is_valid()

        if form_is_valid and targets_are_valid:
            accessible_thread_ids = set(
                form.fields["linked_threads"].queryset.values_list(
                    "id", flat=True
                )
            )
            hidden_thread_ids = (
                previously_linked_thread_ids - accessible_thread_ids
            )

            form.save()
            if hidden_thread_ids:
                action.linked_threads.add(*hidden_thread_ids)

            target_formset.save()
            action.refresh_from_db()
            new_action_value = action_values(action)

            if old_action_value != new_action_value:
                record_audit_event(
                    action=AuditLog.Action.UPDATE,
                    target_type="Action",
                    target_id=action.id,
                    target_label=str(action),
                    actor=request.user,
                    request=request,
                    old_value=old_action_value,
                    new_value=new_action_value,
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )

            record_target_changes(
                action=action,
                request=request,
                old_values=old_target_values,
            )

            activated_assignments, deactivated_assignments = (
                sync_action_assignments(
                    action,
                    actor=request.user,
                    request=request,
                    source=AuditLog.Source.WEB_APP,
                    method=AuditLog.Method.MANUAL,
                )
            )

            newly_assigned_user_ids = {
                assignment.user_id
                for assignment in activated_assignments
            }

            notify_action_updated(
                action,
                old_value=old_action_value,
                new_value=new_action_value,
                exclude_user_ids=newly_assigned_user_ids,
            )

            messages.success(
                request,
                "Action updated. "
                f"{len(activated_assignments)} assignment(s) activated and "
                f"{len(deactivated_assignments)} assignment(s) deactivated.",
            )
            return redirect("actions:manage_detail", action_id=action.id)

    return render(
        request,
        "actions/action_form.html",
        {
            "form": form,
            "target_formset": target_formset,
            "page_title": "Edit Action",
            "editing": True,
        },
    )


@login_required
@permission_required("actions.view_action", raise_exception=True)
def action_manage_detail(request, action_id):
    """Show one action for management, including assignments."""
    action = get_object_or_404(
        Action.objects
        .select_related("created_by")
        .prefetch_related("targets", "linked_threads"),
        id=action_id,
    )

    status_order = Case(
        When(status=ActionAssignment.Status.NOT_STARTED, then=Value(0)),
        When(status=ActionAssignment.Status.OPENED, then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    assignments = (
        action.assignments
        .select_related("user")
        .annotate(
            status_order=status_order,
            community_sort_name=Coalesce(
                NullIf(Trim(F("user__eldvatten_name")), Value("")),
                NullIf(Trim(F("user__display_name")), Value("")),
                NullIf(
                    Trim(
                        Concat(
                            F("user__first_name"),
                            Value(" "),
                            F("user__last_name"),
                            output_field=CharField(),
                        )
                    ),
                    Value(""),
                ),
                F("user__username"),
                output_field=CharField(),
            ),
        )
        .order_by(
            "-is_active",
            "status_order",
            "community_sort_name",
            "user__username",
            "pk",
        )
    )

    visible_linked_threads = [
        thread
        for thread in action.linked_threads.all()
        if user_can_access_thread(request.user, thread)
    ]

    return render(
        request,
        "actions/action_manage_detail.html",
        {
            "action": action,
            "targets": action.targets.all(),
            "assignments": assignments,
            "visible_linked_threads": visible_linked_threads,
        },
    )


@login_required
@permission_required("actions.view_action", raise_exception=True)
def action_manage_list(request):
    """Show the actions this user may manage."""
    actions = (
        Action.objects
        .select_related("created_by")
        .annotate(
            active_assignment_count=Count(
                "assignments",
                filter=Q(assignments__is_active=True),
                distinct=True,
            )
        )
        .prefetch_related("targets", "assignments")
        .all()
    )

    return render(
        request,
        "actions/action_manage_list.html",
        {"actions": actions},
    )


@login_required
@require_POST
@transaction.atomic
def action_complete(request, action_id):
    """Mark the member's assignment complete."""
    if not is_member(request.user):
        raise PermissionDenied

    assignment = get_object_or_404(
        ActionAssignment.objects.select_for_update(),
        action_id=action_id,
        user=request.user,
        is_active=True,
    )

    if assignment.status != ActionAssignment.Status.COMPLETED:
        old_value = assignment_values(assignment)
        assignment.mark_completed()

        record_audit_event(
            action=AuditLog.Action.UPDATE,
            target_type="ActionAssignment",
            target_id=assignment.id,
            target_label=str(assignment),
            actor=request.user,
            request=request,
            old_value=old_value,
            new_value=assignment_values(assignment),
            effective_at=assignment.completed_at,
            source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
            notes="Member completed assigned action.",
        )

    messages.success(request, "Action marked complete.")
    return redirect("actions:detail", action_id=action_id)


@login_required
@permission_required(
    ("actions.change_action", "actions.view_action"),
    raise_exception=True,
)
@require_POST
@transaction.atomic
def action_resolve_assignments(request, action_id):
    """Preview the members an action's targets would assign."""
    action = get_object_or_404(Action, id=action_id)
    activated_assignments, deactivated_assignments = sync_action_assignments(
        action,
        actor=request.user,
        request=request,
        source=AuditLog.Source.WEB_APP,
        method=AuditLog.Method.MANUAL,
    )

    messages.success(
        request,
        f"{len(activated_assignments)} assignment(s) activated and "
        f"{len(deactivated_assignments)} assignment(s) deactivated.",
    )
    return redirect("actions:manage_detail", action_id=action.id)


@login_required
@permission_required(
    ("actions.delete_action", "actions.view_action"),
    raise_exception=True,
)
@transaction.atomic
def action_delete(request, action_id):
    """Delete an action and its assignments."""
    action = get_object_or_404(Action, id=action_id)

    if request.method == "POST":
        old_value = action_values(action)
        target_id = action.id
        target_label = str(action)

        record_audit_event(
            action=AuditLog.Action.DELETE,
            target_type="Action",
            target_id=target_id,
            target_label=target_label,
            actor=request.user,
            request=request,
            old_value=old_value,
            new_value=None,
            source=AuditLog.Source.WEB_APP,
            method=AuditLog.Method.MANUAL,
        )

        action.delete()
        messages.success(request, "Action deleted.")
        return redirect("actions:manage_list")

    return render(
        request,
        "actions/action_confirm_delete.html",
        {"action": action},
    )
