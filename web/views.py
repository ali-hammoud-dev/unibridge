from bson import ObjectId
from bson.errors import InvalidId
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from pymongo.errors import DuplicateKeyError, PyMongoError

from sync.engine import APPS, ENTITIES, SyncAlreadyRunning, SyncEngine
from sync.mappings import save_first_settings
from sync.models import DataQualityError, RecordLink, SourceSystem, SyncRun

from .forms import campus_model, record_form_class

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


def cell(record, path):
    for part in path.split("."):
        record = getattr(record, part, None)
        if record is None:
            return ""
    return record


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
    count = run.counts.get
    rows = [
        (title, count(f"{key}_a", 0), count(f"{key}_b", 0))
        for title, key in [("Records read", "read"), ("New records added", "new_in"),
                           ("Records updated", "updated_in"), ("Records deleted", "deleted_in"),
                           ("Records rejected", "rejected")]
    ]
    conflicts = [
        {**conflict, "values": [(key, old, conflict["new_values"].get(key, ""))
                                for key, old in conflict["old_values"].items()]}
        for conflict in run.conflicts
    ]
    return render(request, "web/run_detail.html", {"run": run, "rows": rows, "conflicts": conflicts})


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
        "campus": campus, "entity": entity, "entities": ENTITIES, "query": query, "page": page,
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
