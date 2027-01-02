"""Permission checks for administration pages."""


def has_any_permission(user, permissions):
    """Return whether an active member has any of the named permissions."""
    if (
        not user.is_authenticated
        or not user.is_active
        or not user.has_member_access
    ):
        return False

    if user.is_superuser:
        return True

    return any(
        user.has_perm(permission)
        for permission in permissions
    )


def has_permission_prefix(user, prefixes):
    """Return whether an active member has a permission under any prefix."""
    if (
        not user.is_authenticated
        or not user.is_active
        or not user.has_member_access
    ):
        return False

    if user.is_superuser:
        return True

    return any(
        permission.startswith(prefix)
        for permission in user.get_all_permissions()
        for prefix in prefixes
    )


def can_access_administration(user):
    """Return whether the user may open the administration area."""
    if (
        not user.is_authenticated
        or not user.is_active
        or not user.has_member_access
    ):
        return False

    if user.is_superuser or user.is_staff:
        return True

    from .sections import get_administration_sections

    return any(
        section["allowed"]
        for section in get_administration_sections(user)
    )
