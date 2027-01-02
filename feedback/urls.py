"""Bug report routes."""


from django.urls import path

from . import views


app_name = "feedback"

urlpatterns = [
    path(
        "report/",
        views.report_bug,
        name="report_bug",
    ),
    path(
        "received/",
        views.report_received,
        name="report_received",
    ),
    path(
        "reports/",
        views.my_reports,
        name="my_reports",
    ),
    path(
        "reports/<int:report_id>/",
        views.my_report_detail,
        name="my_report_detail",
    ),
]
