from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from notes.forms import NoteForm
from notes.models import Note


@login_required
@never_cache
def home(request):
    return render(request, "notes/home.html")


@never_cache
@login_required
@require_GET
def note_list(request):
    notes = Note.objects.filter(owner=request.user).order_by("-updated_at", "-id")
    return render(request, "notes/note_list.html", {"notes": notes})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def note_create(request):
    form = NoteForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        note = form.save(commit=False)
        note.owner = request.user
        note.save()
        messages.success(request, "Note created.")
        return redirect("note_detail", pk=note.pk)

    return render(request, "notes/note_form.html", {"form": form, "is_new": True})


@never_cache
@login_required
@require_GET
def note_detail(request, pk):
    note = get_object_or_404(Note.objects.filter(owner=request.user), pk=pk)
    return render(request, "notes/note_detail.html", {"note": note})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def note_edit(request, pk):
    note = get_object_or_404(Note.objects.filter(owner=request.user), pk=pk)
    form = NoteForm(
        request.POST if request.method == "POST" else None,
        instance=note,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Note saved.")
        return redirect("note_detail", pk=note.pk)

    return render(
        request,
        "notes/note_form.html",
        {"form": form, "is_new": False, "note": note},
    )


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def note_delete(request, pk):
    note = get_object_or_404(Note.objects.filter(owner=request.user), pk=pk)
    if request.method == "POST":
        note.delete()
        messages.success(request, "Note deleted.")
        return redirect("note_list")

    return render(request, "notes/note_confirm_delete.html", {"note": note})


def health(request):
    return HttpResponse("ok", content_type="text/plain")
