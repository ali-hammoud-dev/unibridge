"""The numbers for the dashboard charts. Reading only: nothing is saved here."""
from collections import Counter, defaultdict

from django.utils import timezone

from sync.engine import APPS, ENTITIES
from sync.models import DataQualityError, SyncRun

from .forms import campus_model

LAST_SYNCS = 15  # more columns than this are hard to read
ACTIONS = [("New", "new_in"), ("Updated", "updated_in"), ("Deleted", "deleted_in")]


def active_records():
    """How many records that are not deleted each campus has."""
    return {
        "labels": [f"{entity.capitalize()}s" for entity in ENTITIES],
        "series": [
            {"name": f"Campus {campus}",
             "values": [campus_model(campus, entity).objects.filter(is_deleted=False).count()
                        for entity in ENTITIES]}
            for campus in APPS
        ],
    }


def open_problems():
    """Open problems by type, most common first. Deleted records are left out."""
    rows = list(DataQualityError.objects.filter(status="open").select_related("source"))
    wanted = defaultdict(set)
    for row in rows:
        wanted[row.source.campus, row.entity].add(row.record_id)
        if row.other_id:  # the Campus B student of a possible duplicate
            wanted["B", row.entity].add(row.other_id)
    active = {
        key: set(campus_model(*key).objects.filter(
            pk__in=list(ids), is_deleted=False).values_list("pk", flat=True))
        for key, ids in wanted.items()
    }
    counts = Counter(
        f"{row.get_error_type_display()} ({row.entity})" for row in rows
        if row.record_id in active[row.source.campus, row.entity]
        and (not row.other_id or row.other_id in active["B", row.entity])
    )
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return {
        "labels": [name for name, _ in ranked],
        "series": [{"name": "Open problems", "values": [count for _, count in ranked]}],
    }


def sync_changes():
    """Records changed in both campuses by each of the last syncs, oldest first."""
    runs = list(SyncRun.objects.exclude(status="running").only(
        "started_at", "status", "counts")[:LAST_SYNCS])[::-1]
    return {
        "labels": [
            f"{timezone.localtime(run.started_at):%d %b %H:%M}"
            + (" (failed)" if run.status == "failed" else "")
            for run in runs
        ],
        "series": [
            {"name": name,
             "values": [run.counts.get(f"{key}_a", 0) + run.counts.get(f"{key}_b", 0) for run in runs]}
            for name, key in ACTIONS
        ],
    }


def table_rows(chart):
    """The same numbers as rows, for the table under each chart."""
    return list(zip(chart["labels"], zip(*(series["values"] for series in chart["series"]))))
