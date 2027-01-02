"""Administration section definitions and route access."""


from django.urls import reverse

from .permissions import has_any_permission


# A management route is accessible when the user has any of the
# definition or assignment permissions already accepted by its view.
# Keep this list in sync with organization.views authorization checks.
ORGANIZATION_MANAGEMENT_ROUTES = {
    "organization:chapter_manage": ("chapter",),
    "organization:chapter_status_manage": ("chapterstatus",),
    "organization:household_manage": (
        "household", "householdmembership",
    ),
    "organization:household_leadership_manage": (
        "householdleadershiptype", "householdleadership",
    ),
    "organization:citizenship_manage": (
        "citizenshipclass", "citizenshiprecord",
    ),
    "organization:social_rank_manage": (
        "socialrank", "usersocialrank",
    ),
    "organization:office_manage": ("office", "useroffice"),
    "organization:governance_manage": (
        "governancebody", "governancemembership",
    ),
    "organization:order_manage": ("order", "ordermembership"),
    "organization:order_rank_manage": ("orderrank",),
    "organization:community_group_manage": (
        "communitygroup", "groupmembership",
    ),
    "organization:sponsorship_manage": ("initiatesponsorship",),
}


ORGANIZATION_MANAGEMENT_AREAS = (
    {
        "title": "Chapters",
        "description": (
            "Chapter details, status, citizens, and chapter officers."
        ),
        "routes": (
            "organization:chapter_manage",
            "organization:chapter_status_manage",
        ),
    },
    {
        "title": "Households",
        "description": (
            "Households, their members, and household leadership."
        ),
        "routes": (
            "organization:household_manage",
            "organization:household_leadership_manage",
        ),
    },
    {
        "title": "Citizenship & Ranks",
        "description": (
            "Citizenship classes, citizenship history, and social ranks."
        ),
        "routes": (
            "organization:citizenship_manage",
            "organization:social_rank_manage",
        ),
    },
    {
        "title": "Offices & Governance",
        "description": (
            "Officer appointments, governance bodies, and council membership."
        ),
        "routes": (
            "organization:office_manage",
            "organization:governance_manage",
        ),
    },
    {
        "title": "Orders",
        "description": (
            "Orders of Merit, Krig Grisar, and Order membership and ranks."
        ),
        "routes": (
            "organization:order_manage",
            "organization:order_rank_manage",
        ),
    },
    {
        "title": "Initiate Sponsorships",
        "description": (
            "Primary and secondary sponsors, current appointments, "
            "and sponsorship history."
        ),
        "routes": ("organization:sponsorship_manage",),
    },
    {
        "title": "Community Groups",
        "description": (
            "Community groups and their membership assignments."
        ),
        "routes": ("organization:community_group_manage",),
    },
)


def get_organization_accessible_routes(user):
    """Return organization management routes this user may open."""
    if not user.is_authenticated or not user.is_active:
        return set()

    accessible = set()

    for route_name, model_names in ORGANIZATION_MANAGEMENT_ROUTES.items():
        permissions = (
            f"organization.{operation}_{model_name}"
            for model_name in model_names
            for operation in ("view", "add", "change")
        )

        if has_any_permission(user, permissions):
            accessible.add(route_name)

    return accessible


def get_organization_management_areas(user):
    """Return the organization areas shown in administration."""
    accessible_routes = get_organization_accessible_routes(user)
    areas = []

    for area in ORGANIZATION_MANAGEMENT_AREAS:
        route_name = next(
            (
                route
                for route in area["routes"]
                if route in accessible_routes
            ),
            None,
        )

        if route_name:
            areas.append({
                "title": area["title"],
                "description": area["description"],
                "url": reverse(route_name),
            })

    return areas


ADMINISTRATION_SECTIONS = (
    {
        "slug": "accounts",
        "title": "Accounts & Members",
        "description": "Account approvals, access, and roles",
        "permissions": (
            "accounts.approve_membership",
            "accounts.change_user",
        ),
    },
    {
        "slug": "tavern",
        "title": "The Tavern",
        "description": "Boards, reports, and moderation",
        "permissions": (
            "community.manage_forum_categories",
            "community.manage_forum_boards",
            "community.moderate_forum",
            "community.view_archived_forum_content",
            "community.hard_delete_forum_content",
        ),
    },
    {
        "slug": "events",
        "title": "Events",
        "description": "Create and manage events",
        "permissions": (
            "events.add_event",
            "events.change_event",
            "events.delete_event",
            "events.record_attendance",
        ),
    },
    {
        "slug": "voting",
        "title": "Voting",
        "description": "Votes, eligibility, and results",
        "permissions": (
            "voting.add_vote",
            "voting.change_vote",
            "voting.delete_vote",
        ),
    },
    {
        "slug": "actions",
        "title": "Actions",
        "description": "Assignments and deadlines",
        "permissions": (
            "actions.add_action",
            "actions.change_action",
            "actions.delete_action",
        ),
    },
    {
        "slug": "announcements",
        "title": "Announcements",
        "description": "Notices and acknowledgments",
        # No permissions listed: superusers only, matching
        # announcements.services.user_can_publish_announcements.
        "permissions": (),
    },
    {
        "slug": "resources",
        "title": "Resources",
        "description": "Files, links, and visibility",
        "permissions": (
            "resources.manage_resources",
        ),
    },
    {
        "slug": "organization",
        "title": "Organization",
        "description": "Chapters, offices, and households",
    },
    {
        "slug": "system",
        "title": "Audit & System",
        "description": (
            "Audit history, bug reports, message reports, and "
            "system administration"
        ),
        "permissions": (
            "audit.view_auditlog",
        ),
    },
)


def get_administration_sections(user):
    """Return the administration sections this user may open."""
    sections = []

    for section in ADMINISTRATION_SECTIONS:
        if section["slug"] == "organization":
            allowed = bool(get_organization_accessible_routes(user))
        else:
            allowed = has_any_permission(
                user,
                section.get("permissions", ()),
            )

        sections.append({
            **section,
            "allowed": allowed,
        })

    return sections


def get_section_links(user, section_slug):
    """Return the links for one administration section."""
    if not user.is_authenticated or not user.is_active:
        return []

    section = next(
        (
            section
            for section in get_administration_sections(user)
            if section["slug"] == section_slug
        ),
        None,
    )

    if section is None or not section["allowed"]:
        return []

    links = []

    def allowed(*permissions):
        return has_any_permission(user, permissions)

    if section_slug == "accounts":
        if allowed(
            "accounts.approve_membership",
            "accounts.change_user",
        ):
            links.append({
                "title": "Manage Accounts & Members",
                "description": (
                    "Review registrations, approve membership, "
                    "and manage account access and roles."
                ),
                "url": reverse(
                    "administration:account_list"
                ),
            })

    elif section_slug == "tavern":
        links.append({
            "title": "The Tavern",
            "description": (
                "Open the forum and access available "
                "moderation controls."
            ),
            "url": reverse("community:forum_index"),
        })

    elif section_slug == "events":
        links.append({
            "title": "Events",
            "description": (
                "View events and available management "
                "controls."
            ),
            "url": reverse("events:event_list"),
        })

        if allowed("events.add_event"):
            links.append({
                "title": "Create Event",
                "description": "Create a new event.",
                "url": reverse("events:event_create"),
            })

    elif section_slug == "voting":
        if allowed("voting.view_vote"):
            links.append({
                "title": "Manage Votes",
                "description": (
                    "View votes and their management controls."
                ),
                "url": reverse(
                    "voting:vote_manage_list"
                ),
            })

        if allowed("voting.add_vote"):
            links.append({
                "title": "Create Vote",
                "description": "Create a new vote.",
                "url": reverse("voting:vote_create"),
            })

    elif section_slug == "actions":
        if allowed("actions.view_action"):
            links.append({
                "title": "Manage Actions",
                "description": (
                    "View assignments and action "
                    "management controls."
                ),
                "url": reverse("actions:manage_list"),
            })

        if (
            user.is_superuser
            or (
                user.has_perm("actions.add_action")
                and user.has_perm("actions.view_action")
            )
        ):
            links.append({
                "title": "Create Action",
                "description": (
                    "Create a new action."
                ),
                "url": reverse("actions:create"),
            })

    elif section_slug == "announcements":
        links.append({
            "title": "Manage Announcements",
            "description": (
                "Review acknowledgments and deactivate "
                "or reactivate announcements."
            ),
            "url": reverse("announcements:manage_list"),
        })
        links.append({
            "title": "Publish Announcement",
            "description": "Publish a new announcement.",
            "url": reverse("announcements:create"),
        })

    elif section_slug == "resources":
        if allowed("resources.manage_resources"):
            links.append({
                "title": "Manage Resources",
                "description": (
                    "Manage files, links, and visibility."
                ),
                "url": reverse("resources:manage_list"),
            })

    elif section_slug == "organization":
        links.append({
            "title": "Manage Organization",
            "description": (
                "Manage chapters, households, citizenship, "
                "social ranks, offices, Orders, governance "
                "bodies, sponsorships, and community groups."
            ),
            "url": reverse("organization:index"),
        })

    elif section_slug == "system":
        if allowed("audit.view_auditlog"):
            links.append({
                "title": "Audit Logs",
                "description": (
                    "Search, filter, and inspect recorded "
                    "administrative activity."
                ),
                "url": reverse(
                    "administration:audit_log_list"
                ),
            })

        if user.is_staff and user.is_superuser:
            links.append({
                "title": "Administrative Reporting",
                "description": (
                    "Counts for accounts, organization, events, "
                    "actions, and voting."
                ),
                "url": reverse(
                    "administration:reporting_dashboard"
                ),
            })

            links.append({
                "title": "Bug Reports",
                "description": (
                    "Review submitted bug reports, "
                    "investigate issues, and update their status."
                ),
                "url": reverse(
                    "administration:bug_report_list"
                ),
            })

            links.append({
                "title": "Message Reports",
                "description": (
                    "Review reported direct messages "
                    "and record the outcome."
                ),
                "url": reverse(
                    "administration:message_report_list"
                ),
            })

            links.append({
                "title": "Django Admin",
                "description": (
                    "Open technical site administration."
                ),
                "url": reverse("admin:index"),
            })

    return links
