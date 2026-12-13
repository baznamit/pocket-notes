from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from notes.forms import NoteDeleteForm, NoteEditForm, NoteForm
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
@require_GET
def note_export(request):
    utc = timezone.get_fixed_timezone(0)
    exported_at = timezone.now().astimezone(utc)
    notes = Note.objects.filter(owner=request.user).order_by("-updated_at", "-id")
    exported_notes = [
        {
            "id": str(note["id"]),
            "title": note["title"],
            "body": note["body"],
            "created_at": note["created_at"]
            .astimezone(utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "updated_at": note["updated_at"]
            .astimezone(utc)
            .isoformat()
            .replace("+00:00", "Z"),
        }
        for note in notes.values("id", "title", "body", "created_at", "updated_at")
    ]
    response = JsonResponse(
        {
            "format": "pocket-notes-export",
            "format_version": 1,
            "exported_at": exported_at.isoformat().replace("+00:00", "Z"),
            "notes": exported_notes,
        },
        json_dumps_params={"ensure_ascii": False},
        content_type="application/json; charset=utf-8",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="pocket-notes-{exported_at:%Y-%m-%d}.json"'
    )
    return response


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
    form = NoteEditForm(
        request.POST if request.method == "POST" else None,
        instance=note,
        initial={"expected_version": note.version},
    )
    if request.method == "POST" and form.is_valid():
        updated = Note.objects.filter(
            pk=note.pk,
            owner=request.user,
            version=form.cleaned_data["expected_version"],
        ).update(
            title=form.cleaned_data["title"],
            body=form.cleaned_data["body"],
            version=F("version") + 1,
            updated_at=timezone.now(),
        )
        if updated == 1:
            messages.success(request, "Note saved.")
            return redirect("note_detail", pk=note.pk)

        if not Note.objects.filter(owner=request.user, pk=note.pk).exists():
            raise Http404

        form.add_error(
            None,
            "This note changed after you opened it. Your draft is still here; "
            "copy it before loading the latest saved version.",
        )
        return render(
            request,
            "notes/note_form.html",
            {"form": form, "is_new": False, "note": note, "conflict": True},
            status=409,
        )

    return render(
        request,
        "notes/note_form.html",
        {"form": form, "is_new": False, "note": note},
        status=400 if "expected_version" in form.errors else 200,
    )


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def note_delete(request, pk):
    owner_notes = Note.objects.filter(owner=request.user)
    if request.method == "GET":
        note = get_object_or_404(owner_notes, pk=pk)
        form = NoteDeleteForm(initial={"expected_version": note.version})
        return render(
            request,
            "notes/note_confirm_delete.html",
            {"note": note, "form": form},
        )

    form = NoteDeleteForm(request.POST)
    form_is_valid = form.is_valid()
    conflict = False
    status_code = 200
    with transaction.atomic():
        note = get_object_or_404(owner_notes.select_for_update(), pk=pk)
        if not form_is_valid:
            status_code = 400
        elif note.version != form.cleaned_data["expected_version"]:
            form.add_error(
                None,
                "This note changed after the confirmation page was opened. "
                "Nothing was deleted; reload the latest confirmation page.",
            )
            conflict = True
            status_code = 409
        else:
            note.delete()

    if not form_is_valid or conflict:
        return render(
            request,
            "notes/note_confirm_delete.html",
            {"note": note, "form": form, "conflict": conflict},
            status=status_code,
        )

    messages.success(request, "Note deleted.")
    return redirect("note_list")


def health(request):
    return HttpResponse("ok", content_type="text/plain")
