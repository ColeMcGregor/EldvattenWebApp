"""Forms for publishing and editing announcements."""

from django import forms
from django.forms import inlineformset_factory

from accounts.models import AccountStatus, User

from .models import Announcement, AnnouncementTarget


class AnnouncementForm(forms.ModelForm):
    """Collect an announcement's title, message, and audience."""
    class Meta:
        model = Announcement
        fields = ("title", "body", "audience")
        widgets = {
            "title": forms.TextInput(),
            "body": forms.Textarea(attrs={"rows": 6}),
            "audience": forms.Select(),
        }


class AnnouncementTargetForm(forms.ModelForm):
    """Choose one person or organization group for a targeted announcement."""
    class Meta:
        model = AnnouncementTarget
        fields = AnnouncementTarget.SELECTOR_FIELDS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.objects.filter(
            is_active=True,
            account_status=AccountStatus.MEMBER,
        ).order_by("username")


AnnouncementTargetFormSet = inlineformset_factory(
    Announcement,
    AnnouncementTarget,
    form=AnnouncementTargetForm,
    extra=1,
    can_delete=True,
)


def target_rows_from_formset(formset):
    """Convert validated target forms to data for the publishing service."""
    if not formset.is_valid():
        raise ValueError("The target formset must be valid first.")

    rows = []
    for form in formset.forms:
        data = form.cleaned_data
        if not data or data.get("DELETE"):
            continue

        row = {
            field: data.get(field)
            for field in AnnouncementTarget.SELECTOR_FIELDS
        }
        if any(value is not None for value in row.values()):
            rows.append(row)

    return rows
