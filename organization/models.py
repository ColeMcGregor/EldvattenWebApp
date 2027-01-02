"""Organization records and membership history."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q


class CitizenshipClass(models.Model):
    """A citizenship class that may be assigned to members."""
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Citizenship class"
        verbose_name_plural = "Citizenship classes"

    def __str__(self):
        return self.name


class SocialRank(models.Model):
    """A social rank that may be assigned to members."""
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class Office(models.Model):
    """An office that may be assigned to members."""
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class ChapterStatus(models.Model):
    """A status that may be assigned to a chapter."""
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    allows_new_citizens = models.BooleanField(default=True)
    is_selectable = models.BooleanField(
        default=True,
        verbose_name="Selectable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Chapter status"
        verbose_name_plural = "Chapter statuses"

    def __str__(self):
        return self.name


class Chapter(models.Model):
    """A geographic or organizational chapter."""
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    status = models.ForeignKey(
        ChapterStatus,
        on_delete=models.PROTECT,
        related_name="chapters",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class Household(models.Model):
    """A household that members may join."""
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class GovernanceBody(models.Model):
    """A governance body that members may join."""
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Governance body"
        verbose_name_plural = "Governance bodies"

    def __str__(self):
        return self.name


class Order(models.Model):
    """An Order that members may join."""
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    uses_ranks = models.BooleanField(default=False)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class OrderRank(models.Model):
    """A rank within an Order."""
    name = models.CharField(max_length=100, unique=True)
    rank_order = models.PositiveIntegerField(default=0)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["rank_order", "name"]

    def __str__(self):
        return self.name


class CommunityGroup(models.Model):
    """A community group used for membership and targeting."""
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class HouseholdLeadershipType(models.Model):
    """A named leadership role within a household."""
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_assignable = models.BooleanField(
        default=True,
        verbose_name="Assignable",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


def assignment_date_constraint(name):
    """Require an assignment end date to fall on or after its start date."""
    return models.CheckConstraint(
        condition=(
            Q(ended_at__isnull=True)
            | Q(ended_at__gte=F("started_at"))
        ),
        name=name,
    )


class HistoricalAssignment(models.Model):
    """Shared start, end, and audit fields for a dated assignment."""
    started_at = models.DateField()
    ended_at = models.DateField(blank=True, null=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()

        if (
            self.started_at is not None
            and self.ended_at is not None
            and self.ended_at < self.started_at
        ):
            raise ValidationError({
                "ended_at": "The end date cannot be before the start date.",
            })


class CitizenshipRecord(HistoricalAssignment):
    """A dated citizenship-class assignment for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="citizenship_records",
    )
    citizenship_class = models.ForeignKey(
        CitizenshipClass,
        on_delete=models.PROTECT,
        related_name="citizenship_records",
    )
    chapter = models.ForeignKey(
        Chapter,
        on_delete=models.PROTECT,
        related_name="citizenship_records",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(ended_at__isnull=True),
                name="one_current_citizenship_per_user",
            ),
            assignment_date_constraint("valid_citizenship_record_dates"),
        ]

    def __str__(self):
        return (
            f"{self.user} - "
            f"{self.citizenship_class} - "
            f"{self.chapter}"
        )


class UserSocialRank(HistoricalAssignment):
    """A dated social-rank assignment for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="social_rank_records",
    )
    social_rank = models.ForeignKey(
        SocialRank,
        on_delete=models.PROTECT,
        related_name="user_records",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(ended_at__isnull=True),
                name="one_current_social_rank_per_user",
            ),
            assignment_date_constraint("valid_user_social_rank_dates"),
        ]

    def __str__(self):
        return f"{self.user} - {self.social_rank}"


class UserOffice(HistoricalAssignment):
    """A dated office assignment for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="office_records",
    )
    office = models.ForeignKey(
        Office,
        on_delete=models.PROTECT,
        related_name="user_records",
    )
    chapter = models.ForeignKey(
        Chapter,
        on_delete=models.PROTECT,
        related_name="office_records",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "office", "chapter"],
                condition=Q(ended_at__isnull=True),
                name="unique_current_user_office",
            ),
            assignment_date_constraint("valid_user_office_dates"),
        ]

    def __str__(self):
        return (
            f"{self.user} - "
            f"{self.office} - "
            f"{self.chapter}"
        )


class HouseholdMembership(HistoricalAssignment):
    """A dated household membership for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="household_memberships",
    )
    household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        related_name="memberships",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "household"],
                condition=Q(ended_at__isnull=True),
                name="unique_current_household_membership",
            ),
            assignment_date_constraint("valid_household_membership_dates"),
        ]

    def __str__(self):
        return f"{self.user} - {self.household}"


class HouseholdLeadership(HistoricalAssignment):
    """A dated household leadership assignment."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="household_leadership_records",
    )
    household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        related_name="leadership_records",
    )
    leadership_type = models.ForeignKey(
        HouseholdLeadershipType,
        on_delete=models.PROTECT,
        related_name="leadership_records",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "household",
                    "leadership_type",
                ],
                condition=Q(ended_at__isnull=True),
                name="unique_current_household_leadership",
            ),
            assignment_date_constraint("valid_household_leadership_dates"),
        ]

    def __str__(self):
        return (
            f"{self.user} - "
            f"{self.leadership_type} - "
            f"{self.household}"
        )


class GovernanceMembership(HistoricalAssignment):
    """A dated governance-body membership for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="governance_memberships",
    )
    governance_body = models.ForeignKey(
        GovernanceBody,
        on_delete=models.PROTECT,
        related_name="memberships",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "governance_body"],
                condition=Q(ended_at__isnull=True),
                name="unique_current_governance_membership",
            ),
            assignment_date_constraint("valid_governance_membership_dates"),
        ]

    def __str__(self):
        return f"{self.user} - {self.governance_body}"


class OrderMembership(HistoricalAssignment):
    """A dated Order membership for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="order_memberships",
    )
    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name="memberships",
    )
    order_rank = models.ForeignKey(
        OrderRank,
        on_delete=models.PROTECT,
        related_name="memberships",
        blank=True,
        null=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "order"],
                condition=Q(ended_at__isnull=True),
                name="unique_current_order_membership",
            ),
            assignment_date_constraint("valid_order_membership_dates"),
        ]

    def clean(self):
        super().clean()

        if self.order.uses_ranks and not self.order_rank:
            raise ValidationError(
                {
                    "order_rank": (
                        "A rank is required for this Order."
                    )
                }
            )

        if (
            not self.order.uses_ranks
            and self.order_rank
        ):
            raise ValidationError(
                {
                    "order_rank": (
                        "This Order does not use ranks."
                    )
                }
            )

    def __str__(self):
        if self.order_rank:
            return (
                f"{self.user} - "
                f"{self.order} - "
                f"{self.order_rank}"
            )

        return f"{self.user} - {self.order}"


class GroupMembership(HistoricalAssignment):
    """A dated community-group membership for one member."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="community_group_memberships",
    )
    community_group = models.ForeignKey(
        CommunityGroup,
        on_delete=models.PROTECT,
        related_name="memberships",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "community_group"],
                condition=Q(ended_at__isnull=True),
                name="unique_current_group_membership",
            ),
            assignment_date_constraint("valid_group_membership_dates"),
        ]

    def __str__(self):
        return f"{self.user} - {self.community_group}"


class InitiateSponsorship(HistoricalAssignment):
    """A dated sponsorship of an initiate by another member."""
    class SponsorType(models.TextChoices):
        PRIMARY = "PRIMARY", "Primary"
        SECONDARY = "SECONDARY", "Secondary"

    initiate = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="initiate_sponsorships",
    )
    sponsor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sponsorships_given",
    )
    sponsor_type = models.CharField(
        max_length=20,
        choices=SponsorType.choices,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(
                    initiate=F("sponsor")
                ),
                name="prevent_self_sponsorship",
            ),
            models.UniqueConstraint(
                fields=[
                    "initiate",
                    "sponsor_type",
                ],
                condition=Q(
                    ended_at__isnull=True
                ),
                name="one_current_sponsor_per_type",
            ),
            assignment_date_constraint("valid_initiate_sponsorship_dates"),
        ]

    def __str__(self):
        return (
            f"{self.initiate} - "
            f"{self.get_sponsor_type_display()}: "
            f"{self.sponsor}"
        )