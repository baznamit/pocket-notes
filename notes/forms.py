from django import forms

from notes.models import MAX_BODY_LENGTH, Note


class NoteForm(forms.ModelForm):
    body = forms.CharField(
        required=False,
        max_length=MAX_BODY_LENGTH,
        strip=False,
        widget=forms.Textarea(attrs={"rows": 14}),
    )

    class Meta:
        model = Note
        fields = ("title", "body")


class NoteEditForm(NoteForm):
    expected_version = forms.IntegerField(
        min_value=1,
        widget=forms.HiddenInput,
    )


class NoteDeleteForm(forms.Form):
    expected_version = forms.IntegerField(
        min_value=1,
        widget=forms.HiddenInput,
    )
