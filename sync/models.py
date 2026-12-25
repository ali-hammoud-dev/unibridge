"""The five sync control collections. They are stored in the Campus A database."""
from django.db import models
from django_mongodb_backend.fields import ObjectIdField

CAMPUSES = [("A", "Campus A"), ("B", "Campus B")]


class SourceSystem(models.Model):
    """One record per campus database, with the time of its last good sync."""

    name = models.CharField(max_length=80)
    campus = models.CharField(max_length=1, choices=CAMPUSES, unique=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "source_system"

    def __str__(self):
        return self.name


class FieldMapping(models.Model):
    """One rule: Campus A field <-> Campus B field."""

    entity = models.CharField(max_length=20)
    position = models.IntegerField()
    field_a = models.CharField(max_length=80)
    field_b = models.CharField(max_length=80)
    transform_rule = models.CharField(max_length=20)
    params = models.JSONField(default=dict)
    is_required = models.BooleanField(default=False)

    class Meta:
        db_table = "field_mapping"
        ordering = ["entity", "position"]


class SyncRun(models.Model):
    """One record per sync."""

    trigger = models.CharField(
        max_length=10, choices=[("manual", "Manual"), ("weekly", "Weekly")], default="manual"
    )
    started_at = models.DateTimeField(db_index=True)
    finished_at = models.DateTimeField(null=True)
    status = models.CharField(
        max_length=10,
        choices=[("running", "Running"), ("completed", "Completed"), ("failed", "Failed")],
    )
    message = models.TextField(blank=True)
    counts = models.JSONField(default=dict)
    changes = models.JSONField(default=list)  # what was copied, and from where
    conflicts = models.JSONField(default=list)  # the old values that were replaced

    class Meta:
        db_table = "sync_run"
        ordering = ["-started_at"]
        constraints = [
            # The database itself makes sure that only one sync runs at a time.
            models.UniqueConstraint(
                fields=["status"], name="one_running_sync", condition=models.Q(status="running")
            )
        ]


class DataQualityError(models.Model):
    """A record that was rejected or that a person must check."""

    run = models.ForeignKey(SyncRun, models.CASCADE)
    source = models.ForeignKey(SourceSystem, models.CASCADE)
    entity = models.CharField(max_length=20)
    record_id = ObjectIdField()
    other_id = ObjectIdField(null=True)  # only for possible duplicates (Campus B record)
    label = models.CharField(max_length=300)
    error_type = models.CharField(
        max_length=20,
        choices=[("rejected", "Rejected"), ("possible_duplicate", "Possible duplicate")],
    )
    field_name = models.CharField(max_length=80)
    raw_value = models.TextField(blank=True)
    reason = models.TextField()
    status = models.CharField(
        max_length=10,
        default="open",
        choices=[("open", "Open"), ("fixed", "Fixed"), ("different", "Different people")],
    )

    class Meta:
        db_table = "data_quality_error"
        ordering = ["entity", "label"]


class RecordLink(models.Model):
    """Links one Campus A record to the same record in Campus B."""

    entity = models.CharField(max_length=20)
    id_in_a = ObjectIdField()
    id_in_b = ObjectIdField()
    match_score = models.FloatField(default=100)
    last_synced_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "record_link"
        constraints = [
            models.UniqueConstraint(fields=["entity", "id_in_a"], name="link_once_a"),
            models.UniqueConstraint(fields=["entity", "id_in_b"], name="link_once_b"),
        ]
