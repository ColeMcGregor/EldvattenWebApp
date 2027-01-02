"""Bug report submission and member report views."""


from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .forms import BugReportForm
from .models import BugReport
from .rate_limiting import SubmissionRateLimitExceeded
from .services import create_bug_report


@require_http_methods(["GET", "POST"])
def report_bug(request):
    """Accept a bug report, subject to the submission limits."""
    if request.method == "POST":
        form = BugReportForm(request.POST)

        if form.is_valid():
            report = form.save(
                commit=False
            )

            try:
                create_bug_report(
                    report=report,
                    request=request,
                )

            except SubmissionRateLimitExceeded as error:
                response = HttpResponse(
                    (
                        "You have reached the bug report "
                        "submission limit. Please try again later."
                    ),
                    status=429,
                )

                response["Retry-After"] = str(
                    error.retry_after
                )

                return response

            return redirect(
                "feedback:report_received",
            )

    else:
        form = BugReportForm(
            initial={
                "contact_email": (
                    request.user.email
                    if request.user.is_authenticated
                    else ""
                ),
                "page_url": request.GET.get(
                    "page",
                    "",
                ),
            },
        )

    return render(
        request,
        "feedback/report_form.html",
        {
            "form": form,
        },
    )


def report_received(request):
    """Confirm that a bug report was received."""
    return render(
        request,
        "feedback/report_received.html",
    )


@login_required
@require_GET
@never_cache
def my_reports(request):
    """Show the signed-in account's own bug reports."""
    reports = BugReport.objects.filter(
        reporter=request.user,
    ).order_by(
        "-created_at",
        "-pk",
    )

    paginator = Paginator(reports, 20)
    page = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "feedback/my_reports.html",
        {
            "page": page,
            "reports": page.object_list,
        },
    )


@login_required
@require_GET
@never_cache
def my_report_detail(request, report_id):
    """Show one of the signed-in account's bug reports."""
    report = get_object_or_404(
        BugReport.objects.filter(reporter=request.user),
        pk=report_id,
    )

    return render(
        request,
        "feedback/my_report_detail.html",
        {
            "report": report,
        },
    )
