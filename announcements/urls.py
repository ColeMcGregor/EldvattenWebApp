
from django.urls import path

from . import views


app_name = "announcements"


urlpatterns = [
    path(
        "create/",
        views.announcement_create,
        name="create",
    ),
    path(
        "<int:announcement_id>/",
        views.announcement_detail,
        name="detail",
    ),
    path(
        "<int:announcement_id>/acknowledge/",
        views.announcement_acknowledge,
        name="acknowledge",
    ),
]
