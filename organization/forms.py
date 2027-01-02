"""Forms for organization records and assignments."""

from django import forms
from django.forms.models import ModelChoiceIterator
from django.utils import timezone

from .models import (
    Chapter,
    ChapterStatus,
    CitizenshipClass,
    CitizenshipRecord,
    Household,
    HouseholdMembership,
    HouseholdLeadership,
    HouseholdLeadershipType,
    Office,
    UserOffice,
    GovernanceBody,
    GovernanceMembership,
    CommunityGroup,
    GroupMembership,
    SocialRank,
    Order,
    OrderRank,
    OrderMembership,
    UserSocialRank,
    InitiateSponsorship,
)


def member_choice_label(user):
    """Return the community name used in member choice lists."""
    return f"{user.community_name} (@{user.username})"


class CommunityNameChoiceIterator(ModelChoiceIterator):
    """Iterate member choices labeled with community names."""
    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)

        users = sorted(
            self.queryset,
            key=lambda user: (
                user.community_name.casefold(),
                user.username.casefold(),
            ),
        )

        for user in users:
            yield self.choice(user)


def configure_member_choices(field):
    """Label and order a member choice field by community name."""
    field.label_from_instance = member_choice_label
    field.iterator = CommunityNameChoiceIterator
    field.widget.choices = field.choices


class ChapterForm(forms.ModelForm):
    """Create or edit a chapter."""
    class Meta:
        model = Chapter
        fields = ("name", "description", "status")
        widgets = {
            "name": forms.TextInput(
                attrs={"placeholder": "Chapter name"}
            ),
            "description": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Chapter description",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        statuses = ChapterStatus.objects.filter(
            is_selectable=True,
        )

        if self.instance.pk and self.instance.status_id:
            statuses = statuses | ChapterStatus.objects.filter(
                pk=self.instance.status_id,
            )

        self.fields["status"].queryset = (
            statuses.distinct().order_by("name")
        )

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class ChapterStatusForm(forms.ModelForm):
    """Create or edit a chapter status."""
    class Meta:
        model = ChapterStatus
        fields = (
            "name",
            "description",
            "is_selectable",
            "allows_new_citizens",
        )
        labels = {
            "is_selectable": "Available for New Chapter Assignments",
            "allows_new_citizens": "Allows New Citizens",
        }
        help_texts = {
            "is_selectable": (
                "Disabling this prevents new chapter assignments to this "
                "status. Existing chapters retain it."
            ),
            "allows_new_citizens": (
                "Whether existing chapters with this status may receive "
                "new citizenship assignments."
            ),
        }
        widgets = {
            "name": forms.TextInput(
                attrs={"placeholder": "Chapter status name"}
            ),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class HouseholdForm(forms.ModelForm):
    """Create or edit a household."""
    class Meta:
        model = Household
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "name": forms.TextInput(
                attrs={"placeholder": "Household name"}
            ),
            "description": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Household description",
                }
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class HouseholdMembershipForm(forms.ModelForm):
    """Assign a member to a household."""
    class Meta:
        model = HouseholdMembership
        fields = (
            "user",
            "household",
            "started_at",
            "notes",
        )
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        configure_member_choices(
            self.fields["user"]
        )

        self.fields["household"].queryset = (
            Household.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()
        user = values.get("user")
        household = values.get("household")

        if (
            user
            and household
            and HouseholdMembership.objects.filter(
                user=user,
                household=household,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "user",
                "This member already belongs to this household.",
            )

        return values


class HouseholdLeadershipTypeForm(forms.ModelForm):
    """Create or edit a household leadership type."""
    class Meta:
        model = HouseholdLeadershipType
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Appointments",
        }
        widgets = {
            "name": forms.TextInput(
                attrs={"placeholder": "Leadership position name"}
            ),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class HouseholdLeadershipAssignmentForm(forms.ModelForm):
    """Assign household leadership."""
    class Meta:
        model = HouseholdLeadership
        fields = (
            "user",
            "household",
            "leadership_type",
            "started_at",
            "notes",
        )
        labels = {
            "user": "Appointee",
            "household": "Household",
            "leadership_type": "Leadership position",
            "started_at": "Start date",
        }
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        configure_member_choices(self.fields["user"])
        self.fields["household"].queryset = (
            Household.objects.filter(is_assignable=True).order_by("name")
        )
        self.fields["leadership_type"].queryset = (
            HouseholdLeadershipType.objects.filter(
                is_assignable=True
            ).order_by("name")
        )
        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()
        user = values.get("user")
        household = values.get("household")
        leadership_type = values.get("leadership_type")

        # Household membership is deliberately independent of leadership.
        if (
            user
            and household
            and leadership_type
            and HouseholdLeadership.objects.filter(
                user=user,
                household=household,
                leadership_type=leadership_type,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "user",
                "This person already holds this leadership position "
                "in this household.",
            )

        return values


class CitizenshipClassForm(forms.ModelForm):
    """Create or edit a citizenship class."""
    class Meta:
        model = CitizenshipClass
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 3}
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class SocialRankForm(forms.ModelForm):
    """Create or edit a social rank."""
    class Meta:
        model = SocialRank
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 3}
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class CitizenshipAssignmentForm(forms.ModelForm):
    """Assign a citizenship class to a member."""
    class Meta:
        model = CitizenshipRecord
        fields = (
            "user",
            "citizenship_class",
            "chapter",
            "started_at",
            "notes",
        )
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["citizenship_class"].queryset = (
            CitizenshipClass.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        self.fields["chapter"].queryset = (
            Chapter.objects.filter(
                status__allows_new_citizens=True,
            ).order_by("name")
        )

        self.fields["started_at"].initial = timezone.localdate()

        configure_member_choices(
            self.fields["user"]
        )

    def clean(self):
        values = super().clean()
        user = values.get("user")

        if user and CitizenshipRecord.objects.filter(
            user=user,
            ended_at__isnull=True,
        ).exists():
            self.add_error(
                "user",
                "End this member's current citizenship record first.",
            )

        return values


class SocialRankAssignmentForm(forms.ModelForm):
    """Assign a social rank to a member."""
    class Meta:
        model = UserSocialRank
        fields = (
            "user",
            "social_rank",
            "started_at",
            "notes",
        )
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["social_rank"].queryset = (
            SocialRank.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        self.fields["started_at"].initial = timezone.localdate()

        configure_member_choices(
            self.fields["user"]
        )

    def clean(self):
        values = super().clean()
        user = values.get("user")

        if user and UserSocialRank.objects.filter(
            user=user,
            ended_at__isnull=True,
        ).exists():
            self.add_error(
                "user",
                "End this member's current social rank first.",
            )

        return values


class OfficeForm(forms.ModelForm):
    """Create or edit an office."""
    class Meta:
        model = Office
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 3}
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class GovernanceBodyForm(forms.ModelForm):
    """Create or edit a governance body."""
    class Meta:
        model = GovernanceBody
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 3}
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class OfficeAssignmentForm(forms.ModelForm):
    """Assign an office to a member."""
    class Meta:
        model = UserOffice
        fields = (
            "user",
            "office",
            "chapter",
            "started_at",
            "notes",
        )
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["office"].queryset = (
            Office.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        self.fields["chapter"].queryset = (
            Chapter.objects.filter(
                status__is_selectable=True,
            ).order_by("name")
        )

        configure_member_choices(
            self.fields["user"]
        )

        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()

        user = values.get("user")
        office = values.get("office")
        chapter = values.get("chapter")

        if (
            user
            and office
            and chapter
            and UserOffice.objects.filter(
                user=user,
                office=office,
                chapter=chapter,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "user",
                "This member already holds this office in this chapter.",
            )

        return values


class GovernanceMembershipForm(forms.ModelForm):
    """Assign a member to a governance body."""
    class Meta:
        model = GovernanceMembership
        fields = (
            "user",
            "governance_body",
            "started_at",
            "notes",
        )
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["governance_body"].queryset = (
            GovernanceBody.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        configure_member_choices(
            self.fields["user"]
        )

        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()

        user = values.get("user")
        body = values.get("governance_body")

        if (
            user
            and body
            and GovernanceMembership.objects.filter(
                user=user,
                governance_body=body,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "user",
                "This member already belongs to this governance body.",
            )

        return values


class OrderForm(forms.ModelForm):
    """Create or edit an Order."""
    class Meta:
        model = Order
        fields = (
            "name",
            "description",
            "uses_ranks",
            "is_assignable",
        )
        labels = {
            "uses_ranks": "Uses Order Ranks",
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "description": forms.Textarea(
                attrs={"rows": 3}
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean(self):
        values = super().clean()

        if (
            self.instance.pk
            and values.get("uses_ranks") is not None
            and values["uses_ranks"] != self.instance.uses_ranks
            and OrderMembership.objects.filter(
                order=self.instance,
            ).exists()
        ):
            self.add_error(
                "uses_ranks",
                "An Order's rank structure cannot be changed "
                "after memberships have been recorded.",
            )

        return values


class OrderRankForm(forms.ModelForm):
    """Create or edit an Order rank."""
    class Meta:
        model = OrderRank
        fields = (
            "name",
            "rank_order",
            "is_assignable",
        )
        labels = {
            "rank_order": "Display Order",
            "is_assignable": "Available for New Assignments",
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class OrderMembershipForm(forms.ModelForm):
    """Assign a member to an Order."""
    class Meta:
        model = OrderMembership
        fields = (
            "user",
            "order",
            "order_rank",
            "started_at",
            "notes",
        )
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        configure_member_choices(
            self.fields["user"]
        )

        self.fields["order"].queryset = (
            Order.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        self.fields["order_rank"].queryset = (
            OrderRank.objects.filter(
                is_assignable=True,
            ).order_by(
                "rank_order",
                "name",
            )
        )

        self.fields["order_rank"].required = False
        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()

        user = values.get("user")
        order = values.get("order")
        rank = values.get("order_rank")

        if order:
            if order.uses_ranks and not rank:
                self.add_error(
                    "order_rank",
                    "This Order requires an Order rank.",
                )
            elif not order.uses_ranks and rank:
                self.add_error(
                    "order_rank",
                    "This Order does not use ranks.",
                )

        if (
            user
            and order
            and OrderMembership.objects.filter(
                user=user,
                order=order,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "user",
                "End this member's current membership in this Order first.",
            )

        return values


class CommunityGroupForm(forms.ModelForm):
    """Create or edit a community group."""
    class Meta:
        model = CommunityGroup
        fields = (
            "name",
            "description",
            "is_assignable",
        )
        labels = {
            "is_assignable": "Available for New Assignments",
        }
        widgets = {
            "name": forms.TextInput(
                attrs={"placeholder": "Group name"}
            ),
            "description": forms.Textarea(
                attrs={"rows": 3}
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class GroupMembershipForm(forms.ModelForm):
    """Assign a member to a community group."""
    class Meta:
        model = GroupMembership
        fields = (
            "user",
            "community_group",
            "started_at",
            "notes",
        )
        labels = {
            "user": "Member",
            "started_at": "Start date",
        }
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={"rows": 2}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        configure_member_choices(
            self.fields["user"]
        )

        self.fields["community_group"].queryset = (
            CommunityGroup.objects.filter(
                is_assignable=True,
            ).order_by("name")
        )

        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()

        user = values.get("user")
        group = values.get("community_group")

        if (
            user
            and group
            and GroupMembership.objects.filter(
                user=user,
                community_group=group,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "user",
                "This member already belongs to this community group.",
            )

        return values


class InitiateSponsorshipForm(forms.ModelForm):
    """Record an initiate sponsorship."""
    class Meta:
        model = InitiateSponsorship
        fields = (
            "initiate",
            "sponsor",
            "sponsor_type",
            "started_at",
            "notes",
        )
        labels = {
            "initiate": "Initiate",
            "sponsor": "Sponsor",
            "sponsor_type": "Sponsor type",
            "started_at": "Start date",
        }
        widgets = {
            "started_at": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        configure_member_choices(self.fields["initiate"])
        configure_member_choices(self.fields["sponsor"])
        self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        values = super().clean()
        initiate = values.get("initiate")
        sponsor = values.get("sponsor")
        sponsor_type = values.get("sponsor_type")

        if initiate and sponsor and initiate.pk == sponsor.pk:
            self.add_error(
                "sponsor",
                "An initiate cannot sponsor themselves.",
            )

        if (
            initiate
            and sponsor_type
            and InitiateSponsorship.objects.filter(
                initiate=initiate,
                sponsor_type=sponsor_type,
                ended_at__isnull=True,
            ).exists()
        ):
            self.add_error(
                "sponsor_type",
                "This initiate already has an active sponsor of this type. "
                "End that sponsorship before recording another.",
            )

        return values

