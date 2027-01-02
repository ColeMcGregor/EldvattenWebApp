
"""Root URL routes for the EldVatten application."""

from django.conf import settings
from django.contrib import admin
from django.http import FileResponse
from django.urls import include, path
from accounts.urls import directory_urlpatterns


def service_worker(request):
    """Serve the push service worker from the site root."""
    service_worker_path = (
        settings.BASE_DIR
        / "static"
        / "js"
        / "notifications"
        / "service-worker.js"
    )

    response = FileResponse(
        open(service_worker_path, "rb"),
        content_type="application/javascript",
    )

    response["Cache-Control"] = "no-cache"

    return response


urlpatterns = [
    path("service-worker.js", service_worker, name="service_worker"),
    path("admin/", admin.site.urls),
    path(
        "administration/",
        include("administration.urls"),
    ),
    path(
        "organization/",
        include("organization.urls"),
    ),
    path("accounts/", include("accounts.urls")),
    path("actions/", include("actions.urls")),
    path("events/", include("events.urls")),
    path("community/", include("community.urls")),
    path("messages/", include("messaging.urls")),
    path("votes/", include("voting.urls")),
    path("notifications/", include("notifications.urls")),
    path("resources/", include("resources.urls")),
    path("announcements/", include("announcements.urls")),
    path(
    "directory/",
        include(
            (
                directory_urlpatterns,
                "directory",
            ),
            namespace="directory",
        ),
    ),
    path("feedback/", include("feedback.urls")),
    path("", include("core.urls")),
]
