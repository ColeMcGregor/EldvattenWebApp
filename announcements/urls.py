"""Announcement list, detail, and management routes."""


from django.urls import path

from . import views


app_name = "announcements"


urlpatterns = [
    path(
        "",
        views.announcement_list,
        name="list",
    ),
    path(
        "create/",
        views.announcement_create,
        name="create",
    ),
    path(
        "manage/",
        views.announcement_manage_list,
        name="manage_list",
    ),
    path(
        "manage/<int:announcement_id>/",
        views.announcement_manage_detail,
        name="manage_detail",
    ),
    path(
        "manage/<int:announcement_id>/deactivate/",
        views.announcement_deactivate,
        name="deactivate",
    ),
    path(
        "manage/<int:announcement_id>/reactivate/",
        views.announcement_reactivate,
        name="reactivate",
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
