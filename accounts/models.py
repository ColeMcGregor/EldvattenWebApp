
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.files.storage import FileSystemStorage
from django.db import models


class AccountStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    MEMBER = "MEMBER", "Member"
    REJECTED = "REJECTED", "Rejected"
    SUSPENDED = "SUSPENDED", "Suspended"
    DISABLED = "DISABLED", "Disabled"


def profile_image_storage():
    return FileSystemStorage(
        location=settings.PRIVATE_MEDIA_ROOT,
    )


def profile_image_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()

    return (
        f"profile_images/{instance.pk}/"
        f"{uuid4().hex}{extension}"
    )


class User(AbstractUser):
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

    push_prompt_seen = models.BooleanField(
        default=False,
    )

    @property
    def community_name(self):
        return (
            self.eldvatten_name.strip()
            or self.display_name.strip()
            or self.get_full_name().strip()
            or self.username
        )

    class Meta:
        permissions = [
            ("approve_membership", "Can approve membership"),
        ]


class PasswordResetThrottle(models.Model):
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
