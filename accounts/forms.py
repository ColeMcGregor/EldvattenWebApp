"""Forms for registration, sign-in, profile settings, and password changes."""


from pathlib import Path

from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
    UserCreationForm,
)
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import UploadedFile

from .models import AccountStatus, User, get_time_zone_choices
from .services import (
    can_reset_password,
    get_allowed_account_statuses,
)


class TimeZoneFormMixin:
    """Optional time zone choice that keeps the current value if omitted."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["time_zone"] = forms.ChoiceField(
            label="Time Zone",
            choices=get_time_zone_choices(),
            initial=self.instance.time_zone,
            required=False,
            widget=forms.Select(
                attrs={
                    "class": "form-input",
                }
            ),
        )

    def clean_time_zone(self):
        return (
            self.cleaned_data.get("time_zone")
            or self.instance.time_zone
        )


class RegistrationForm(TimeZoneFormMixin, UserCreationForm):
    """Collect a new account's username, password, and time zone."""
    class Meta:
        model = User
        fields = (
            "username",
            "display_name",
            "email",
            "time_zone",
        )
        widgets = {
            "username": forms.TextInput(
                attrs={
                    "class": "form-input",
                    "autocomplete": "username",
                }
            ),
            "display_name": forms.TextInput(
                attrs={
                    "class": "form-input",
                    "autocomplete": "name",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "class": "form-input",
                    "autocomplete": "email",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["email"].required = True

        self.fields["password1"].widget.attrs.update(
            {
                "class": "form-input",
                "autocomplete": "new-password",
            }
        )

        self.fields["password2"].widget.attrs.update(
            {
                "class": "form-input",
                "autocomplete": "new-password",
            }
        )


class LoginForm(AuthenticationForm):
    """Authenticate an account with username and password."""
    username = forms.CharField(
        widget=forms.TextInput(
            attrs={
                "class": "form-input",
                "autocomplete": "username",
            }
        )
    )

    password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-input",
                "autocomplete": "current-password",
            }
        ),
    )

    def full_clean(self):
        super().full_clean()

        described_by = []

        if self.non_field_errors():
            described_by.append("login-errors")

        for field_name in ("username", "password"):
            field_described_by = list(described_by)

            if self[field_name].errors:
                field_described_by.append(
                    f"{field_name}-errors"
                )

            if field_described_by:
                self.fields[field_name].widget.attrs.update(
                    {
                        "aria-invalid": "true",
                        "aria-describedby": " ".join(
                            field_described_by
                        ),
                    }
                )


class AccountSettingsForm(TimeZoneFormMixin, forms.ModelForm):
    """Edit an account's names, email, time zone, and profile image."""
    remove_profile_image = forms.BooleanField(
        required=False,
    )

    class Meta:
        model = User

        fields = (
            "display_name",
            "eldvatten_name",
            "time_zone",
            "profile_image",
        )

        widgets = {
            "display_name": forms.TextInput(
                attrs={
                    "class": "form-input",
                    "autocomplete": "name",
                }
            ),
            "eldvatten_name": forms.TextInput(
                attrs={
                    "class": "form-input",
                    "autocomplete": "nickname",
                }
            ),
            "profile_image": forms.FileInput(
                attrs={
                    "class": "form-input",
                    "accept": "image/png,image/jpeg",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["eldvatten_name"].widget.attrs[
            "aria-describedby"
        ] = "eldvatten-name-help"
        self.fields["time_zone"].widget.attrs[
            "aria-describedby"
        ] = "time-zone-help"
        self.fields["profile_image"].widget.attrs[
            "aria-describedby"
        ] = "profile-image-help"

    def full_clean(self):
        super().full_clean()

        for field_name in self.fields:
            if not self[field_name].errors:
                continue

            described_by = self.fields[field_name].widget.attrs.get(
                "aria-describedby",
                "",
            )
            error_id = f"{field_name}-errors"
            self.fields[field_name].widget.attrs.update(
                {
                    "aria-invalid": "true",
                    "aria-describedby": (
                        f"{described_by} {error_id}".strip()
                    ),
                }
            )

    def clean_eldvatten_name(self):
        return self.cleaned_data["eldvatten_name"].strip()

    def clean_profile_image(self):
        image = self.cleaned_data.get("profile_image")

        if not isinstance(image, UploadedFile):
            return image

        if image.size > 5 * 1024 * 1024:
            raise forms.ValidationError(
                "Profile images must be 5 MB or smaller."
            )

        image_format = image.image.format
        extension = Path(image.name).suffix.lower()

        allowed_extensions = {
            "PNG": {".png"},
            "JPEG": {".jpg", ".jpeg"},
        }

        if extension not in allowed_extensions.get(
            image_format,
            set(),
        ):
            raise forms.ValidationError(
                "Upload a valid PNG or JPEG image."
            )

        if image.image.width * image.image.height > 24_000_000:
            raise forms.ValidationError(
                "Profile images cannot exceed 24 megapixels."
            )

        return image

    def clean(self):
        cleaned_data = super().clean()

        if (
            cleaned_data.get("remove_profile_image")
            and self.files.get("profile_image")
        ):
            self.add_error(
                "profile_image",
                "Choose either a new image or removal.",
            )

        return cleaned_data


class UserPasswordChangeForm(PasswordChangeForm):
    """Change the signed-in account's password."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["old_password"].widget.attrs.update(
            {
                "class": "form-input",
                "autocomplete": "current-password",
            }
        )

        self.fields["new_password1"].widget.attrs.update(
            {
                "class": "form-input",
                "autocomplete": "new-password",
            }
        )

        self.fields["new_password2"].widget.attrs.update(
            {
                "class": "form-input",
                "autocomplete": "new-password",
            }
        )


class UserPasswordResetForm(PasswordResetForm):
    """Start a password reset without revealing whether the email exists."""
    email = forms.EmailField(
        label="Email",
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "class": "form-input",
                "autocomplete": "email",
            }
        ),
    )

    def get_users(self, email):
        return (
            user
            for user in super().get_users(email)
            if can_reset_password(user)
        )


class UserSetPasswordForm(SetPasswordForm):
    """Set a recovered password after a valid reset token."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field_name in ("new_password1", "new_password2"):
            self.fields[field_name].widget.attrs.update(
                {
                    "class": "form-input",
                    "autocomplete": "new-password",
                }
            )


class AccountStatusForm(forms.ModelForm):
    """Change an account's membership status."""
    class Meta:
        model = User

        fields = (
            "account_status",
        )

        widgets = {
            "account_status": forms.Select(
                attrs={
                    "class": "form-input",
                }
            ),
        }

    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)

        allowed_statuses = get_allowed_account_statuses(
            actor=actor,
            account=self.instance,
        )

        self.fields["account_status"].choices = [
            (status, AccountStatus(status).label)
            for status in allowed_statuses
        ]


class AccountActivationForm(forms.ModelForm):
    """Activate or deactivate an account."""
    class Meta:
        model = User

        fields = (
            "is_active",
        )

        widgets = {
            "is_active": forms.CheckboxInput(),
        }


class AccountGroupForm(forms.Form):
    """Replace the groups assigned to an account."""
    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.none(),
        required=False,
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-input",
                "size": "8",
            }
        ),
    )

    def __init__(
        self,
        *args,
        instance=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        self.fields["groups"].queryset = (
            Group.objects.order_by("name")
        )

        if instance is not None:
            self.initial["groups"] = list(
                instance.groups.values_list(
                    "pk",
                    flat=True,
                )
            )
