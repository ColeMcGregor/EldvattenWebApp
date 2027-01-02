"""Form for account push preferences."""

from django import forms

from .models import NotificationPreference


class NotificationPreferenceForm(forms.ModelForm):
    """Edit which EldVatten updates may send push alerts."""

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
                    "aria-labelledby": "push-enabled-label",
                    "aria-describedby": "push-enabled-help",
                },
            ),
            "message_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "message-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
            "action_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "action-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
            "vote_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "vote-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
            "event_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "event-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
            "community_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "community-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
            "account_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "account-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
            "system_push": forms.CheckboxInput(
                attrs={
                    "aria-labelledby": "system-push-label",
                    "aria-describedby": "notification-preference-reason",
                },
            ),
        }