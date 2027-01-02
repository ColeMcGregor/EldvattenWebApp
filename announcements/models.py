"""Announcement records and member acknowledgments."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from organization.models import (
    Chapter,
    CitizenshipClass,
    CommunityGroup,
    GovernanceBody,
    Household,
    HouseholdLeadershipType,
    Office,
    Order,
    OrderRank,
    SocialRank,
)


class Announcement(models.Model):
    """An official notice published to all members or to selected targets."""
    class Audience(models.TextChoices):
        ALL_MEMBERS = "ALL_MEMBERS", "All approved members"
        TARGETED = "TARGETED", "Selected members or groups"

    title = models.CharField(max_length=200)
    body = models.TextField()
    audience = models.CharField(
        max_length=20,
        choices=Audience.choices,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="announcements_published",
    )
    is_active = models.BooleanField(default=True)
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-published_at", "-id"]

    def clean(self):
        super().clean()
        self.title = (self.title or "").strip()
        self.body = (self.body or "").strip()

        errors = {}
        if not self.title:
            errors["title"] = "An announcement title is required."
        if not self.body:
            errors["body"] = "An announcement message is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.title


class AnnouncementTarget(models.Model):
    # Targets use AND within a row; separate rows are OR alternatives.
    # An empty target set is valid only for an ALL_MEMBERS announcement.
    """One person or organization group included in a targeted announcement."""
    SELECTOR_FIELDS = (
        "user",
        "citizenship_class",
        "social_rank",
        "office",
        "chapter",
        "household",
        "governance_body",
        "order",
        "order_rank",
        "community_group",
        "household_leadership_type",
    )

    announcement = models.ForeignKey(
        Announcement,
        on_delete=models.CASCADE,
        related_name="targets",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    citizenship_class = models.ForeignKey(
        CitizenshipClass,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    social_rank = models.ForeignKey(
        SocialRank,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    office = models.ForeignKey(
        Office,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    chapter = models.ForeignKey(
        Chapter,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    governance_body = models.ForeignKey(
        GovernanceBody,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    order_rank = models.ForeignKey(
        OrderRank,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    community_group = models.ForeignKey(
        CommunityGroup,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )
    household_leadership_type = models.ForeignKey(
        HouseholdLeadershipType,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(user__isnull=False)
                    | Q(citizenship_class__isnull=False)
                    | Q(social_rank__isnull=False)
                    | Q(office__isnull=False)
                    | Q(chapter__isnull=False)
                    | Q(household__isnull=False)
                    | Q(governance_body__isnull=False)
                    | Q(order__isnull=False)
                    | Q(order_rank__isnull=False)
                    | Q(community_group__isnull=False)
                    | Q(household_leadership_type__isnull=False)
                ),
                name="announcement_target_has_selector",
            ),
            models.CheckConstraint(
                condition=(
                    Q(user__isnull=True)
                    | (
                        Q(citizenship_class__isnull=True)
                        & Q(social_rank__isnull=True)
                        & Q(office__isnull=True)
                        & Q(chapter__isnull=True)
                        & Q(household__isnull=True)
                        & Q(governance_body__isnull=True)
                        & Q(order__isnull=True)
                        & Q(order_rank__isnull=True)
                        & Q(community_group__isnull=True)
                        & Q(household_leadership_type__isnull=True)
                    )
                ),
                name="announcement_target_user_exclusive",
            ),
        ]

    def clean(self):
        super().clean()
        values = [getattr(self, f"{field}_id") for field in self.SELECTOR_FIELDS]

        if not any(value is not None for value in values):
            raise ValidationError(
                "An announcement target must contain at least one selector."
            )

        if self.user_id is not None and any(
            value is not None for value in values[1:]
        ):
            raise ValidationError(
                "A specific member cannot be combined with group selectors."
            )

    def __str__(self):
        return f"Target for announcement {self.announcement_id}"


class AnnouncementRecipient(models.Model):
    """One recipient of an announcement and their acknowledgement state."""
    announcement = models.ForeignKey(
        Announcement,
        on_delete=models.CASCADE,
        related_name="recipients",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="announcement_recipients",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(blank=True, null=True)
    # Step 4 will populate this when creating the existing Notification record.
    notification = models.ForeignKey(
        "notifications.Notification",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["announcement", "user"],
                name="unique_announcement_recipient",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "acknowledged_at"],
                name="announcement_pending_idx",
            ),
        ]

    def __str__(self):
        return f"{self.user} - {self.announcement}"
