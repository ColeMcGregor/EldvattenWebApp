"""Template tags for administration navigation."""


from django import template

from administration.permissions import can_access_administration


register = template.Library()


@register.simple_tag
def has_administration_access(user):
    """Return whether the user may see administration navigation."""
    return can_access_administration(user)
