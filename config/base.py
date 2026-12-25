"""Shared parts of every university record in both campuses."""
from django.db import models
from django.utils import timezone


def now_ms():
    """Current UTC time. MongoDB stores milliseconds, so cut the rest."""
    now = timezone.now()
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


class CampusRecord(models.Model):
    updated_at = models.DateTimeField(default=now_ms, db_index=True, editable=False)
    is_deleted = models.BooleanField(default=False, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        # The sync uses updated_at to find the newest change.
        self.updated_at = now_ms()
        super().save(*args, **kwargs)

    def soft_delete(self):
        """Mark as deleted, so the sync can send the delete to the other campus."""
        self.is_deleted = True
        self.save()


def unique_when_active(name, *fields, **extra):
    """Unique only among records that are not deleted."""
    return models.UniqueConstraint(
        fields=fields, name=name, condition=models.Q(is_deleted=False, **extra)
    )
