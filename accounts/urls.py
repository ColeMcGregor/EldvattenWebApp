"""Account, profile, and directory routes."""


from django.contrib.auth import views as auth_views
from django.urls import path

from . import views


urlpatterns = [
    path(
        "register/",
        views.register,
        name="register",
    ),
    path(
        "notification-setup/",
        views.notification_setup,
        name="notification_setup",
    ),
    path(
        "status/",
        views.account_status,
        name="account_status",
    ),
    path(
        "my-eldvatten/",
        views.my_eldvatten,
        name="my_eldvatten",
    ),
    path(
        "my-eldvatten/settings/account/",
        views.my_eldvatten_account_update,
        name="my_eldvatten_account_update",
    ),
    path(
        "my-eldvatten/settings/password/",
        views.my_eldvatten_password_change,
        name="my_eldvatten_password_change",
    ),
    path(
        "profile-image/<int:member_id>/",
        views.profile_image,
        name="profile_image",
    ),
    path(
        "login/",
        views.user_login,
        name="login",
    ),
    path(
        "logout/",
        views.user_logout,
        name="logout",
    ),
    path(
        "password-reset/",
        views.UserPasswordResetView.as_view(),
        name="password_reset",
    ),
    path(
        "password-reset/sent/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html",
        ),
        name="password_reset_done",
    ),
    path(
        "password-reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html",
        ),
        name="password_reset_complete",
    ),
    path(
        "password-reset/<uidb64>/<token>/",
        views.UserPasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
]


directory_urlpatterns = [
    path(
        "",
        views.directory_index,
        name="index",
    ),
]
