"""User accounts, membership status, and password-reset throttles."""


from functools import cache
from pathlib import Path
from uuid import uuid4
from zoneinfo import available_timezones

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models


DEFAULT_TIME_ZONE = "America/New_York"

COMMON_TIME_ZONES = (
    ("America/New_York", "Eastern Time (New York)"),
    ("America/Chicago", "Central Time (Chicago)"),
    ("America/Denver", "Mountain Time (Denver)"),
    ("America/Phoenix", "Arizona Time (Phoenix)"),
    ("America/Los_Angeles", "Pacific Time (Los Angeles)"),
    ("America/Anchorage", "Alaska Time (Anchorage)"),
    ("Pacific/Honolulu", "Hawaii Time (Honolulu)"),
)

TIME_ZONE_REGIONS = (
    "Africa",
    "America",
    "Antarctica",
    "Arctic",
    "Asia",
    "Atlantic",
    "Australia",
    "Europe",
    "Indian",
    "Pacific",
)


@cache
def get_time_zone_names():
    """Return the time zone names members may choose."""
    return frozenset(
        name
        for name in available_timezones()
        if name == "UTC" or name.split("/")[0] in TIME_ZONE_REGIONS
    )


def get_time_zone_label(name):
    """Return a readable label for a time zone name."""
    for zone, label in COMMON_TIME_ZONES:
        if zone == name:
            return label

    return name.replace("_", " ").replace("/", " / ")


@cache
def get_time_zone_choices():
    """Return grouped time zone choices for the settings form."""
    common_names = {name for name, _ in COMMON_TIME_ZONES}
    choices = [("United States", list(COMMON_TIME_ZONES))]

    for region in TIME_ZONE_REGIONS:
        region_choices = [
            (name, get_time_zone_label(name))
            for name in sorted(get_time_zone_names())
            if name.startswith(f"{region}/")
            and name not in common_names
        ]

        if region_choices:
            choices.append((region, region_choices))

    choices.append(("Other", [("UTC", "UTC")]))

    return choices


def validate_time_zone(value):
    """Reject a time zone name that members are not allowed to choose."""
    if value not in get_time_zone_names():
        raise ValidationError("Select a valid time zone.")


class AccountStatus(models.TextChoices):
    """Membership status values that control sign-in and community access."""

    PENDING = "PENDING", "Pending"
    MEMBER = "MEMBER", "Member"
    REJECTED = "REJECTED", "Rejected"
    SUSPENDED = "SUSPENDED", "Suspended"
    DISABLED = "DISABLED", "Disabled"


# Statuses that keep limited access to their own account while
# community content is closed to them.
LIMITED_ACCESS_STATUSES = (
    AccountStatus.PENDING,
    AccountStatus.SUSPENDED,
)

# Rejected accounts can read membership notices, but not bug-report updates.
ACCOUNT_NOTICE_STATUSES = LIMITED_ACCESS_STATUSES + (
    AccountStatus.REJECTED,
)

# Superusers are exempt so the site owner cannot be locked out.
MEMBER_ACCESS_FILTER = models.Q(account_status=AccountStatus.MEMBER) | models.Q(
    is_superuser=True,
)


def profile_image_storage():
    """Store profile images outside the public media directory."""
    return FileSystemStorage(
        location=settings.PRIVATE_MEDIA_ROOT,
    )


def profile_image_upload_path(instance, filename):
    """Return a private path that does not reuse the uploaded file name."""
    extension = Path(filename).suffix.lower()

    return (
        f"profile_images/{instance.pk}/"
        f"{uuid4().hex}{extension}"
    )


class User(AbstractUser):
    """An EldVatten account, including membership status and profile names."""

    display_name = models.CharField(
        max_length=150,
        blank=True,
    )

    eldvatten_name = models.CharField(
        max_length=150,
        blank=True,
    )

    profile_image = models.ImageField(
        upload_to=profile_image_upload_path,
        storage=profile_image_storage,
        blank=True,
    )

    account_status = models.CharField(
        max_length=20,
        choices=AccountStatus.choices,
        default=AccountStatus.PENDING,
    )

    time_zone = models.CharField(
        max_length=64,
        default=DEFAULT_TIME_ZONE,
        validators=[validate_time_zone],
    )

    push_prompt_seen = models.BooleanField(
        default=False,
    )

    @property
    def community_name(self):
        """Return the name other members see for this account."""
        return (
            self.eldvatten_name.strip()
            or self.display_name.strip()
            or self.get_full_name().strip()
            or self.username
        )

    @property
    def has_member_access(self):
        """Return whether this account may use member community features."""
        return self.is_superuser or self.account_status == AccountStatus.MEMBER

    @property
    def has_account_access(self):
        """Return whether this account may use its limited account pages."""
        return (
            self.has_member_access
            or self.account_status in LIMITED_ACCESS_STATUSES
        )

    @property
    def can_view_account_notices(self):
        """Return whether this account may read its membership notices."""
        return (
            self.has_member_access
            or self.account_status in ACCOUNT_NOTICE_STATUSES
        )

    @property
    def can_sign_in(self):
        """Return whether this account is allowed to sign in."""
        return self.is_superuser or self.account_status != AccountStatus.DISABLED

    class Meta:
        permissions = [
            ("approve_membership", "Can approve membership"),
        ]


class PasswordResetThrottle(models.Model):
    """A password-reset request count for one hashed email address or IP."""

    # Keyed hash of an IP or email address; raw values are not stored.
    identifier = models.CharField(
        max_length=64,
        unique=True,
    )

    request_count = models.PositiveIntegerField(
        default=0,
    )

    window_started_at = models.DateTimeField(
        db_index=True,
    )

    def __str__(self):
        return f"Password reset quota ({self.pk})"
