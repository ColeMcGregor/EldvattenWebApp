"""Administration reporting queries."""


from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from accounts.models import AccountStatus
from actions.models import Action, ActionAssignment
from events.models import Event
from organization.models import (
    Chapter,
    CitizenshipRecord,
    GovernanceMembership,
    GroupMembership,
    Household,
    HouseholdLeadership,
    HouseholdMembership,
    InitiateSponsorship,
    OrderMembership,
    UserOffice,
    UserSocialRank,
)
from voting.models import Vote


User = get_user_model()


@login_required
@require_GET
def reporting_dashboard(request):
    """Show administration counts for members, organization, and activity."""
    user = request.user

    if not (
        user.is_active
        and user.is_staff
        and user.is_superuser
    ):
        raise PermissionDenied

    now = timezone.now()

    accounts = User.objects.aggregate(
        total=Count("pk"),
        pending=Count(
            "pk",
            filter=Q(account_status=AccountStatus.PENDING),
        ),
        members=Count(
            "pk",
            filter=Q(account_status=AccountStatus.MEMBER),
        ),
        active_members=Count(
            "pk",
            filter=Q(
                account_status=AccountStatus.MEMBER,
                is_active=True,
            ),
        ),
        suspended=Count(
            "pk",
            filter=Q(account_status=AccountStatus.SUSPENDED),
        ),
        rejected=Count(
            "pk",
            filter=Q(account_status=AccountStatus.REJECTED),
        ),
        disabled=Count(
            "pk",
            filter=Q(account_status=AccountStatus.DISABLED),
        ),
        inactive=Count(
            "pk",
            filter=Q(is_active=False),
        ),
    )

    events = Event.objects.aggregate(
        upcoming=Count(
            "pk",
            filter=Q(
                status=Event.Status.ACTIVE,
                start_at__gt=now,
            ),
        ),
        ongoing=Count(
            "pk",
            filter=Q(
                status=Event.Status.ACTIVE,
                start_at__lte=now,
                end_at__gte=now,
            ),
        ),
        past=Count(
            "pk",
            filter=Q(
                status=Event.Status.ACTIVE,
                end_at__lt=now,
            ),
        ),
        cancelled=Count(
            "pk",
            filter=Q(status=Event.Status.CANCELLED),
        ),
    )

    assignments = ActionAssignment.objects.aggregate(
        active=Count(
            "pk",
            filter=Q(is_active=True),
        ),
        completed=Count(
            "pk",
            filter=Q(
                is_active=True,
                status=ActionAssignment.Status.COMPLETED,
            ),
        ),
        overdue=Count(
            "pk",
            filter=(
                Q(
                    is_active=True,
                    action__deadline__lt=now,
                )
                & ~Q(
                    status=ActionAssignment.Status.COMPLETED,
                )
            ),
        ),
    )

    votes = Vote.objects.aggregate(
        draft=Count(
            "pk",
            filter=Q(status=Vote.Status.DRAFT),
        ),
        open=Count(
            "pk",
            filter=Q(status=Vote.Status.OPEN),
        ),
        closed=Count(
            "pk",
            filter=Q(status=Vote.Status.CLOSED),
        ),
    )

    sections = [
        {
            "title": "Accounts",
            "metrics": [
                ("Total accounts", accounts["total"]),
                ("Pending approval", accounts["pending"]),
                ("Approved members", accounts["members"]),
                ("Active approved members", accounts["active_members"]),
                ("Suspended", accounts["suspended"]),
                ("Rejected", accounts["rejected"]),
                ("Disabled", accounts["disabled"]),
                ("Inactive accounts", accounts["inactive"]),
            ],
        },
        {
            "title": "Organization",
            "metrics": [
                (
                    "Chapters",
                    Chapter.objects.count(),
                ),
                (
                    "Households",
                    Household.objects.count(),
                ),
                (
                    "Current citizenship records",
                    CitizenshipRecord.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current social rank records",
                    UserSocialRank.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current household memberships",
                    HouseholdMembership.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current household leadership appointments",
                    HouseholdLeadership.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current office appointments",
                    UserOffice.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current governance memberships",
                    GovernanceMembership.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current Order memberships",
                    OrderMembership.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current community group memberships",
                    GroupMembership.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
                (
                    "Current sponsorships",
                    InitiateSponsorship.objects.filter(
                        ended_at__isnull=True,
                    ).count(),
                ),
            ],
        },
        {
            "title": "Events",
            "metrics": [
                ("Upcoming active events", events["upcoming"]),
                ("Events currently underway", events["ongoing"]),
                ("Past active events", events["past"]),
                ("Cancelled events", events["cancelled"]),
            ],
        },
        {
            "title": "Actions",
            "metrics": [
                ("Total actions", Action.objects.count()),
                ("Active assignments", assignments["active"]),
                (
                    "Completed active assignments",
                    assignments["completed"],
                ),
                (
                    "Overdue incomplete assignments",
                    assignments["overdue"],
                ),
            ],
        },
        {
            "title": "Voting",
            "metrics": [
                ("Draft votes", votes["draft"]),
                ("Open votes", votes["open"]),
                ("Closed votes", votes["closed"]),
            ],
        },
    ]

    return render(
        request,
        "administration/reporting.html",
        {
            "sections": sections,
            "generated_at": now,
        },
    )
