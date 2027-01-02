from django import forms

from .models import NotificationPreference


class NotificationPreferenceForm(forms.ModelForm):
    class Meta:
        model = NotificationPreference

        fields = [
            "push_enabled",
            "message_push",
            "action_push",
            "vote_push",
            "event_push",
            "community_push",
            "account_push",
            "system_push",
        ]

        labels = {
            "push_enabled":
                "Push notifications",
            "message_push":
                "Messages",
            "action_push":
                "Actions",
            "vote_push":
                "Votes",
            "event_push":
                "Events",
            "community_push":
                "Community",
            "account_push":
                "Account",
            "system_push":
                "System",
        }

        widgets = {
            "push_enabled": forms.CheckboxInput(
                attrs={
                    "aria-label": "Push Notifications",
                },
            ),
            "message_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "Messages",
                },
            ),
            "action_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "Actions",
                },
            ),
            "vote_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "Votes",
                },
            ),
            "event_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "Events",
                },
            ),
            "community_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "Community",
                },
            ),
            "account_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "Account",
                },
            ),
            "system_push": forms.CheckboxInput(
                attrs={
                    "aria-label": "System",
                },
            ),
        }