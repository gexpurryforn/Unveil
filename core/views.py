from django.contrib.auth.decorators import login_required
from django.http import HttpResponse


def healthz(request):
    return HttpResponse("ok")


@login_required
def dashboard(request):
    # Placeholder until Task 6 replaces this with the real dashboard.
    return HttpResponse("dashboard")
