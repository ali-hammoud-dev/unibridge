from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from pymongo.errors import DuplicateKeyError, PyMongoError

from sync.engine import APPS, ENTITIES, SyncAlreadyRunning, SyncEngine
from sync.mappings import save_first_settings
from sync.models import DataQualityError, RecordLink, SourceSystem, SyncRun

from .dashboard import active_records, open_problems, sync_changes, table_rows
from .exports import (
    EXPORT_COLUMNS, TYPES, cell, csv_bytes, file_response, history_sheet, record_sheet, run_sheets,
    run_table, xlsx_bytes,
)
from .forms import campus_model, record_form_class
from .transcripts import build_transcript, transcript_pdf

# (column title, field) for each list page
COLUMNS = {
    ("A", "department"): [("Code", "dept_code"), ("Name", "dept_name")],
    ("B", "department"): [("Code", "code"), ("Title", "title")],
    ("A", "instructor"): [("First name", "first_name"), ("Last name", "last_name"),
                          ("Email", "email"), ("Department", "dept.dept_code")],
    ("B", "instructor"): [("Full name", "full_name"), ("Email", "email"), ("Department", "dept.code")],
    ("A", "course"): [("Code", "course_code"), ("Title", "title"), ("Credits", "credits"),
                      ("Department", "dept.dept_code"), ("Instructor", "instructor")],
    ("B", "course"): [("Code", "code"), ("Name", "name"), ("Credits", "credits"),
                      ("Department", "dept.code"), ("Instructor", "instructor")],
    ("A", "student"): [("First name", "first_name"), ("Last name", "last_name"), ("Email", "email"),
                       ("Birth date", "birth_date"), ("Phone", "profile.phone"),
                       ("Department", "dept.dept_code")],
    ("B", "student"): [("Full name", "full_name"), ("Email", "email"), ("Birth date", "birth_date"),
                       ("Phone", "contact.phone"), ("Department", "dept.code")],
    ("A", "enrollment"): [("Student", "student"), ("Course", "course.course_code"),
                          ("Semester", "semester"), ("Grade", "grade")],
    ("B", "enrollment"): [("Student", "student"), ("Course", "course.code"),
                          ("Semester", "semester"), ("Grade", "grade")],
}
SEARCH = {
    ("A", "department"): ["dept_code", "dept_name"], ("B", "department"): ["code", "title"],
    ("A", "instructor"): ["first_name", "last_name", "email"],
    ("B", "instructor"): ["full_name", "email"],
    ("A", "course"): ["course_code", "title"], ("B", "course"): ["code", "name"],
    ("A", "student"): ["first_name", "last_name", "email"], ("B", "student"): ["full_name", "email"],
    ("A", "enrollment"): ["semester", "student__first_name", "student__last_name", "course__course_code"],
    ("B", "enrollment"): ["semester", "student__full_name", "course__code"],
}
# Records that point to this one. They must be deleted first.
CHILDREN = {
    "department": [("instructor", "dept"), ("course", "dept"), ("student", "dept")],
    "instructor": [("course", "instructor")],
    "course": [("enrollment", "course")],
    "student": [("enrollment", "student")],
    "enrollment": [],
}


def object_id(text):
    try:
        return ObjectId(text)
    except InvalidId:
        raise Http404("This record does not exist.") from None


# -------------------------------------------------------------------- sync


def home(request):
    save_first_settings()
    campuses = [
        {
            "campus": campus,
            "rows": [(entity, campus_model(campus, entity).objects.filter(is_deleted=False).count())
                     for entity in ENTITIES],
        }
        for campus in APPS
    ]
    return render(request, "web/home.html", {
        "campuses": campuses,
        "last_sync": SourceSystem.objects.get(campus="A").last_sync_at,
        "last_run": SyncRun.objects.first(),
        "open_problems": DataQualityError.objects.filter(status="open").count(),
    })


def dashboard(request):
    save_first_settings()
    charts = [
        {"name": "records", "title": "Active records per campus", "first_column": "Records",
         "note": "Records in each campus database now.", "data": active_records()},
        {"name": "problems", "title": "Open problems by type", "first_column": "Type",
         "note": "Found by the last sync. A record with two wrong fields counts as two problems.",
         "data": open_problems(), "empty": "No open problems."},
        {"name": "changes", "title": "Changes per sync", "first_column": "Sync",
         "note": "Records changed in both campuses by each of the last syncs, oldest first.",
         "data": sync_changes(), "empty": "No syncs yet. Press Sync now to start one."},
    ]
    for chart in charts:
        chart["data_id"] = f"{chart['name']}-data"
        chart["rows"] = table_rows(chart["data"])
    return render(request, "web/dashboard.html", {"charts": charts})


def count_rows(counts):
    """(title, Campus A, Campus B) for the table with the results of a sync."""
    return [
        (title, counts.get(f"{key}_a", 0), counts.get(f"{key}_b", 0))
        for title, key in [("Records read", "read"), ("New records added", "new_in"),
                           ("Records updated", "updated_in"), ("Records deleted", "deleted_in"),
                           ("Records rejected", "rejected")]
    ]


def with_values(conflicts):
    """Add (field, old value, new value) rows to each conflict."""
    return [
        {**conflict, "values": [(key, old, conflict["new_values"].get(key, ""))
                                for key, old in conflict["old_values"].items()]}
        for conflict in conflicts
    ]


def sync_preview(request):
    """Show what a sync would do. The dry run of the engine saves nothing."""
    engine = SyncEngine(dry_run=True).run()
    return render(request, "web/preview.html", {
        "counts": engine.counts,
        "rows": count_rows(engine.counts),
        "groups": [(title, [change for change in engine.changes if change["action"] == action])
                   for title, action in [("Would be added", "new"), ("Would be updated", "updated"),
                                         ("Would be deleted", "deleted")]],
        # One record can have several wrong fields, so count records and not rows.
        "rejected_count": engine.counts["rejected_a"] + engine.counts["rejected_b"],
        "rejected": [p for p in engine.problems if p["error_type"] == "rejected"],
        "duplicates": [p for p in engine.problems if p["error_type"] == "possible_duplicate"],
        "conflicts": with_values(engine.conflicts),
    })


@require_POST
def sync_now(request):
    try:
        engine = SyncEngine(trigger="manual").run()
    except SyncAlreadyRunning as exc:
        messages.warning(request, str(exc))
        return redirect("home")
    except (PyMongoError, DatabaseError) as exc:
        messages.error(request, f"The sync failed. Are both databases running? {str(exc)[:200]}")
        return redirect("home")
    messages.success(request, "Sync completed.")
    return redirect("run_detail", run_id=str(engine.sync_run.pk))


def history(request):
    page = Paginator(SyncRun.objects.all(), 20).get_page(request.GET.get("page"))
    for run in page:
        run.copied = {
            side: sum(run.counts.get(f"{key}_in_{side}", 0) for key in ("new", "updated", "deleted"))
            for side in ("a", "b")
        }
    return render(request, "web/history.html", {"page": page})


def run_detail(request, run_id):
    run = get_object_or_404(SyncRun, pk=object_id(run_id))
    return render(request, "web/run_detail.html", {
        "run": run, "rows": count_rows(run.counts), "conflicts": with_values(run.conflicts),
    })


def problems(request):
    rows = list(DataQualityError.objects.filter(status="open").select_related("source"))
    rejected = [row for row in rows if row.error_type == "rejected"]
    duplicates = []
    for row in rows:
        if row.error_type == "possible_duplicate":
            duplicates.append({
                "problem": row,
                "a": campus_model("A", "student").objects.filter(pk=row.record_id).first(),
                "b": campus_model("B", "student").objects.filter(pk=row.other_id).first(),
            })
    return render(request, "web/problems.html", {"rejected": rejected, "duplicates": duplicates})


@require_POST
def decide(request, problem_id):
    """A person says if two similar students are the same person."""
    problem = get_object_or_404(
        DataQualityError, pk=object_id(problem_id), error_type="possible_duplicate", status="open"
    )
    if request.POST.get("answer") == "same":
        taken = RecordLink.objects.filter(entity="student").filter(
            Q(id_in_a=problem.record_id) | Q(id_in_b=problem.other_id)
        )
        if taken.exists():
            messages.error(request, "One of these students is already linked. Run a sync to refresh the list.")
            return redirect("problems")
        RecordLink.objects.create(
            entity="student", id_in_a=problem.record_id, id_in_b=problem.other_id, match_score=100
        )
        problem.status = "fixed"
        messages.success(request, "Saved as the same person. The next sync will merge the two records.")
    else:
        problem.status = "different"
        messages.success(request, "Saved as two different people. The next sync will copy both.")
    problem.save()
    return redirect("problems")


# ------------------------------------------------------------------ export


def export_records(request, campus, entity, extension):
    sheet = record_sheet(campus, entity)
    data = csv_bytes(sheet) if extension == "csv" else xlsx_bytes([sheet])
    return file_response(data, f"campus_{campus.lower()}_{entity}s", extension)


def export_history(request, extension):
    if extension not in TYPES:
        raise Http404("This file type does not exist.")
    sheet = history_sheet()
    data = csv_bytes(sheet) if extension == "csv" else xlsx_bytes([sheet])
    return file_response(data, "sync_history", extension)


def export_run(request, run_id, extension):
    if extension not in TYPES:
        raise Http404("This file type does not exist.")
    run = get_object_or_404(SyncRun, pk=object_id(run_id))
    data = csv_bytes(run_table(run)) if extension == "csv" else xlsx_bytes(run_sheets(run))
    return file_response(data, f"sync_report_{timezone.localtime(run.started_at):%Y%m%d_%H%M%S}", extension)


# -------------------------------------------------------------- transcript


def student_transcript(campus, record_id):
    save_first_settings()  # the grade scale is in field_mapping
    student = get_object_or_404(campus_model(campus, "student"), pk=object_id(record_id), is_deleted=False)
    return build_transcript(campus, student)


def transcript(request, campus, record_id):
    return render(request, "web/transcript.html", {
        "campus": campus, "record_id": record_id, "t": student_transcript(campus, record_id),
    })


def transcript_download(request, campus, record_id):
    data = transcript_pdf(student_transcript(campus, record_id))
    return HttpResponse(data, content_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="transcript_{record_id}.pdf"',
        "Cache-Control": "no-store",
    })


# ----------------------------------------------------------------- records


def record_list(request, campus, entity):
    records = campus_model(campus, entity).objects.filter(is_deleted=False)
    query = request.GET.get("q", "").strip()
    for word in query.split():
        condition = Q()
        for field in SEARCH[campus, entity]:
            condition |= Q(**{f"{field}__icontains": word})
        records = records.filter(condition)
    related = [f.name for f in records.model._meta.fields if f.many_to_one]
    if related:
        records = records.select_related(*related)
    page = Paginator(records, 25).get_page(request.GET.get("page"))
    columns = COLUMNS[campus, entity]
    return render(request, "web/record_list.html", {
        "campus": campus, "entity": entity, "entities": ENTITIES, "can_export": (campus, entity) in EXPORT_COLUMNS,
        "query": query, "page": page,
        "titles": [title for title, _ in columns],
        "rows": [(str(record.pk), [cell(record, path) for _, path in columns], record.updated_at)
                 for record in page],
    })


def record_form(request, campus, entity, record_id=None):
    save_first_settings()
    record = None
    if record_id:
        record = get_object_or_404(
            campus_model(campus, entity), pk=object_id(record_id), is_deleted=False
        )
    form = record_form_class(campus, entity)(request.POST or None, instance=record)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except (IntegrityError, DuplicateKeyError):
            form.add_error(None, f"Another {entity} already uses this value.")
        else:
            messages.success(request, f"Saved in Campus {campus}. The next sync will copy it to the other campus.")
            return redirect("record_list", campus=campus, entity=entity)
    return render(request, "web/record_form.html", {
        "campus": campus, "entity": entity, "form": form, "record": record, "record_id": record_id,
    })


def record_delete(request, campus, entity, record_id):
    record = get_object_or_404(
        campus_model(campus, entity), pk=object_id(record_id), is_deleted=False
    )
    in_use = [
        (child, count) for child, field in CHILDREN[entity]
        if (count := campus_model(campus, child).objects.filter(
            is_deleted=False, **{field: record}).count())
    ]
    if request.method == "POST" and not in_use:
        record.soft_delete()
        messages.success(request, f"Deleted from Campus {campus}. The next sync will delete it in the other campus.")
        return redirect("record_list", campus=campus, entity=entity)
    return render(request, "web/record_delete.html", {
        "campus": campus, "entity": entity, "record": record, "record_id": record_id, "in_use": in_use,
    })
