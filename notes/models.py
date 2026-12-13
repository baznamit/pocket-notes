import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual

_NON_WHITESPACE_PATTERN = r"\S"
MAX_BODY_LENGTH = 100_000


class Note(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notes",
    )
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["owner", "-updated_at"], name="notes_owner_updated_idx"
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(title__regex=_NON_WHITESPACE_PATTERN),
                name="notes_title_trimmed_nonempty",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(Length("body"), MAX_BODY_LENGTH),
                name="notes_body_max_length",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="notes_version_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.title is not None:
            self.title = self.title.strip()
            if not re.search(_NON_WHITESPACE_PATTERN, self.title):
                raise ValidationError({"title": "This field cannot be blank."})

    def __str__(self):
        return self.title
