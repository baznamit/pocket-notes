from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache


@login_required
@never_cache
def home(request):
    return render(request, "notes/home.html")


def health(request):
    return HttpResponse("ok", content_type="text/plain")
