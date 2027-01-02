"""Choose the desktop or phone shell from the request user agent."""

def is_mobile_request(request):
    """Return whether the user agent should receive the phone shell."""
    user_agent = request.META.get(
        "HTTP_USER_AGENT",
        "",
    ).lower()

    mobile_markers = (
        "android",
        "iphone",
        "ipod",
        "ipad",
        "mobile",
    )

    return any(
        marker in user_agent
        for marker in mobile_markers
    )


def get_app_template(
    request,
    *,
    desktop_template,
    mobile_template,
):
    """
    Return the phone template for a mobile user agent.

    Other requests receive the desktop template.
    """
    if is_mobile_request(request):
        return mobile_template

    return desktop_template


def mobile_app(request):
    """Expose the phone-shell flag to templates."""
    return {
        "is_mobile_app": is_mobile_request(request),
    }
