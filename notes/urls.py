from django.urls import path

from notes import views

urlpatterns = [
    path("", views.note_list, name="note_list"),
    path("export/", views.note_export, name="note_export"),
    path("new/", views.note_create, name="note_create"),
    path("<uuid:pk>/", views.note_detail, name="note_detail"),
    path("<uuid:pk>/edit/", views.note_edit, name="note_edit"),
    path("<uuid:pk>/delete/", views.note_delete, name="note_delete"),
]
