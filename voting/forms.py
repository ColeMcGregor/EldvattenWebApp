"""Forms for creating votes and casting ballots."""


from django import forms
from django.db.models import CharField, F, Value
from django.db.models.functions import Coalesce, Concat, NullIf, Trim
from django.forms import inlineformset_factory

from .models import (
    Vote,
    VoteComment,
    VoteEligibilityTarget,
    VoteOption,
)


def community_user_label(user):
    """Return the community name used in member choice lists."""
    name = user.community_name

    if name == user.username:
        return f"@{user.username}"

    return f"{name} (@{user.username})"


def order_users_by_community_name(queryset):
    """Sort member choices by community name."""
    return queryset.annotate(
        community_sort_name=Coalesce(
            NullIf(
                Trim(F("eldvatten_name")),
                Value(""),
            ),
            NullIf(
                Trim(F("display_name")),
                Value(""),
            ),
            NullIf(
                Trim(
                    Concat(
                        F("first_name"),
                        Value(" "),
                        F("last_name"),
                        output_field=CharField(),
                    )
                ),
                Value(""),
            ),
            F("username"),
            output_field=CharField(),
        )
    ).order_by(
        "community_sort_name",
        "username",
        "pk",
    )


class VoteBallotForm(forms.Form):
    """Collect a member's ballot choices."""
    option = forms.ModelChoiceField(
        queryset=VoteOption.objects.none(),
        empty_label=None,
        widget=forms.RadioSelect,
    )

    comment = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
            }
        ),
    )

    def __init__(
        self,
        *args,
        vote,
        existing_option=None,
        existing_comment="",
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        self.vote = vote

        self.fields["option"].queryset = vote.options.all()

        if existing_option is not None:
            self.fields["option"].initial = existing_option

        if existing_comment:
            self.fields["comment"].initial = existing_comment


class VoteForm(forms.ModelForm):
    """Create or edit a vote's rules, schedule, and visibility."""
    class Meta:
        model = Vote
        fields = [
            "title",
            "description",
            "approval_rule",
            "is_anonymous",
            "requires_quorum",
            "quorum_numerator",
            "quorum_denominator",
            "requires_all_responses",
            "opens_at",
            "closes_at",
        ]

        widgets = {
            "description": forms.Textarea(
                attrs={
                    "rows": 6,
                }
            ),
            "opens_at": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                },
                format="%Y-%m-%dT%H:%M",
            ),
            "closes_at": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                },
                format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["opens_at"].input_formats = [
            "%Y-%m-%dT%H:%M",
        ]

        self.fields["closes_at"].input_formats = [
            "%Y-%m-%dT%H:%M",
        ]

        if (
            self.instance.pk
            and self.instance.status != Vote.Status.DRAFT
        ):
            self.fields["is_anonymous"].disabled = True


class VoteOptionForm(forms.ModelForm):
    """Create or edit one ballot option."""
    class Meta:
        model = VoteOption
        fields = [
            "label",
            "sort_order",
        ]


class VoteEligibilityTargetForm(forms.ModelForm):
    """Choose one person or group eligible to vote."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        user_field = self.fields["user"]
        user_field.label_from_instance = community_user_label
        user_field.queryset = order_users_by_community_name(
            user_field.queryset
        )

    class Meta:
        model = VoteEligibilityTarget
        fields = [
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
        ]


class VoteCommentForm(forms.ModelForm):
    """Collect a comment on a vote."""
    class Meta:
        model = VoteComment
        fields = [
            "body",
        ]

        widgets = {
            "body": forms.Textarea(
                attrs={
                    "rows": 4,
                }
            ),
        }


VoteOptionFormSet = inlineformset_factory(
    Vote,
    VoteOption,
    form=VoteOptionForm,
    extra=2,
    can_delete=True,
)


VoteEligibilityTargetFormSet = inlineformset_factory(
    Vote,
    VoteEligibilityTarget,
    form=VoteEligibilityTargetForm,
    extra=1,
    can_delete=True,
)
