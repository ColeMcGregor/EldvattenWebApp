"""Member directory listing and profile lookup."""


from django.db.models import (
    CharField,
    F,
    Q,
    Value,
)
from django.db.models.functions import (
    Coalesce,
    Concat,
    NullIf,
    Trim,
)

from messaging.models import UserBlock
from organization.models import (
    Chapter,
    CommunityGroup,
    GovernanceBody,
    Household,
    Order,
)

from .models import AccountStatus, User


DIRECTORY_SEARCH_MAX_LENGTH = 100
DIRECTORY_SEARCH_MAX_TERMS = 8


DIRECTORY_GROUPS = (
    (
        "chapter",
        "Chapters",
        Chapter,
        "citizenship_records",
        "citizenship_records",
        "chapter_id",
    ),
    (
        "household",
        "Households",
        Household,
        "memberships",
        "household_memberships",
        "household_id",
    ),
    (
        "group",
        "Groups",
        CommunityGroup,
        "memberships",
        "community_group_memberships",
        "community_group_id",
    ),
    (
        "order",
        "Orders",
        Order,
        "memberships",
        "order_memberships",
        "order_id",
    ),
    (
        "governance",
        "Governance Bodies",
        GovernanceBody,
        "memberships",
        "governance_memberships",
        "governance_body_id",
    ),
)


def can_access_directory(user):
    """Return whether the account may open the member directory."""
    return (
        user.is_authenticated
        and user.is_active
        and user.account_status == AccountStatus.MEMBER
    )


def visible_directory_members(user):
    """Return members the account is allowed to see in the directory."""
    if not can_access_directory(user):
        return User.objects.none()

    blocked_by_viewer = UserBlock.objects.filter(
        blocker=user,
    ).values_list("blocked_id", flat=True)

    blocking_viewer = UserBlock.objects.filter(
        blocked=user,
    ).values_list("blocker_id", flat=True)

    personal_name = Trim(
        Concat(
            F("first_name"),
            Value(" "),
            F("last_name"),
            output_field=CharField(),
        )
    )

    community_name = Coalesce(
        NullIf(Trim(F("eldvatten_name")), Value("")),
        NullIf(Trim(F("display_name")), Value("")),
        NullIf(personal_name, Value("")),
        F("username"),
        output_field=CharField(),
    )

    return (
        User.objects
        .filter(
            account_status=AccountStatus.MEMBER,
            is_active=True,
        )
        .exclude(pk__in=blocked_by_viewer)
        .exclude(pk__in=blocking_viewer)
        .annotate(
            directory_sort_name=community_name,
        )
        .order_by(
            "directory_sort_name",
            "username",
            "pk",
        )
    )


def allowed_directory_groups(user):
    """Return the directory group filters this account may use."""
    if not can_access_directory(user):
        return []

    groups = []

    for key, title, model, _, _, _ in DIRECTORY_GROUPS:
        choices = [
            {
                "value": f"{key}:{record.pk}",
                "label": record.name,
            }
            for record in model.objects.order_by("name")
        ]

        groups.append({
            "key": key,
            "title": title,
            "choices": choices,
        })

    return groups


def filter_directory_members(members, *, search="", group=""):
    """Narrow a directory queryset by search text and group."""
    search_terms = (
        search.strip()[:DIRECTORY_SEARCH_MAX_LENGTH]
        .split()[:DIRECTORY_SEARCH_MAX_TERMS]
    )

    for word in search_terms:
        members = members.filter(
            Q(eldvatten_name__icontains=word)
            | Q(display_name__icontains=word)
            | Q(username__icontains=word)
            | Q(first_name__icontains=word)
            | Q(last_name__icontains=word)
        )

    if group:
        group_type, group_id = group.split(":", 1)

        for key, _, _, _, member_relation, member_key in DIRECTORY_GROUPS:
            if key == group_type:
                members = members.filter(**{
                    f"{member_relation}__{member_key}": int(group_id),
                    f"{member_relation}__ended_at__isnull": True,
                }).distinct()
                break

    return members
