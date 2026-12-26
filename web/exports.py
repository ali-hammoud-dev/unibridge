"""CSV and Excel files. Reading only: nothing is saved in the databases.

A file is a list of sheets: (title, column names, rows). A CSV file has one sheet.
"""
import csv
import io
from datetime import datetime

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from sync.models import SyncRun

from .forms import campus_model

TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# A spreadsheet can run a text that starts with one of these as a formula.
FORMULA_STARTS = tuple("=+-@\t\r\n＝＋－＠")

EXPORT_COLUMNS = {
    ("A", "student"): [("First name", "first_name"), ("Last name", "last_name"), ("Email", "email"),
                       ("Birth date", "birth_date"), ("Phone", "profile.phone"),
                       ("Address", "profile.address"), ("Nationality", "profile.nationality"),
                       ("Department", "dept.dept_code")],
    ("B", "student"): [("Full name", "full_name"), ("Email", "email"), ("Birth date", "birth_date"),
                       ("Phone", "contact.phone"), ("Address", "contact.address"),
                       ("Nationality", "contact.nationality"), ("Department", "dept.code")],
    ("A", "enrollment"): [("Student", "student"), ("Student email", "student.email"),
                          ("Course", "course.course_code"), ("Title", "course.title"),
                          ("Credits", "course.credits"), ("Semester", "semester"), ("Grade", "grade")],
    ("B", "enrollment"): [("Student", "student"), ("Student email", "student.email"),
                          ("Course", "course.code"), ("Title", "course.name"),
                          ("Credits", "course.credits"), ("Semester", "semester"), ("Grade", "grade")],
}
COUNT_COLUMNS = [
    (f"{title} {campus.upper()}", f"{key}_{campus}")
    for title, key in [("Read from", "read"), ("Added to", "new_in"), ("Updated in", "updated_in"),
                       ("Deleted in", "deleted_in"), ("Rejected from", "rejected")]
    for campus in ("a", "b")
] + [("Conflicts", "conflicts"), ("Students linked", "students_linked"), ("Possible duplicates", "to_check")]


# ------------------------------------------------------------------- sheets


def cell(record, path):
    for part in path.split("."):
        record = getattr(record, part, None)
        if record is None:
            return ""
    return record


def record_sheet(campus, entity):
    """All active records of one campus, in the format of that campus."""
    model = campus_model(campus, entity)
    related = [field.name for field in model._meta.fields if field.many_to_one]
    records = model.objects.filter(is_deleted=False).select_related(*related)
    columns = EXPORT_COLUMNS[campus, entity]
    return (
        f"Campus {campus} {entity}s",
        [title for title, _ in columns] + ["Last change"],
        [[cell(record, path) for _, path in columns] + [record.updated_at] for record in records],
    )


def run_values(run):
    return [run.started_at, run.finished_at, run.get_trigger_display(), run.get_status_display(),
            *(run.counts.get(key, 0) for _, key in COUNT_COLUMNS), run.message]


RUN_TITLES = ["Started", "Finished", "Started by", "Status",
              *(title for title, _ in COUNT_COLUMNS), "Message"]


def history_sheet():
    runs = SyncRun.objects.defer("changes", "conflicts")
    return "Sync history", RUN_TITLES, [run_values(run) for run in runs]


def run_sheets(run):
    """The report of one sync: its numbers, its changes and its conflicts."""
    return [
        ("Summary", ["", "Value"], [list(row) for row in zip(RUN_TITLES, run_values(run))]),
        ("Changes", ["Change", "Type", "Record", "From campus", "To campus"],
         [[c["action"].capitalize(), c["entity"].capitalize(), c["label"], c["from"], c["to"]]
          for c in run.changes]),
        ("Conflicts", ["Type", "Record", "Winner", "Field", "Old value", "New value"],
         [[c["entity"].capitalize(), c["label"], c["winner"], field, old, c["new_values"].get(field, "")]
          for c in run.conflicts for field, old in c["old_values"].items()]),
    ]


def run_table(run):
    """The changes and conflicts of one sync in one table, because CSV has no sheets."""
    _, (_, _, changes), (_, _, conflicts) = run_sheets(run)
    rows = [[*change, "", "", ""] for change in changes]
    for entity, label, winner, field, old, new in conflicts:
        rows.append(["Conflict", entity, label, winner, "B" if winner == "A" else "A", field, old, new])
    return ("Sync report", ["Change", "Type", "Record", "From campus", "To campus",
                            "Field", "Old value", "New value"], rows)


# ------------------------------------------------------------------- files


def plain(value):
    """A value that both file types can hold. Times are in local time."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return timezone.localtime(value).replace(tzinfo=None, microsecond=0)
    if isinstance(value, (int, float)):
        return value
    return ILLEGAL_CHARACTERS_RE.sub("", str(value))


def is_formula(value):
    return isinstance(value, str) and (
        value.startswith(FORMULA_STARTS) or value.lstrip().startswith(FORMULA_STARTS)
    )


def csv_value(value):
    """CSV has no cell types. A ' in front makes a spreadsheet read a formula as text."""
    value = plain(value)
    return f"'{value}" if is_formula(value) else value


def csv_bytes(sheet):
    _, titles, rows = sheet
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(titles)
    writer.writerows([csv_value(value) for value in row] for row in rows)
    return text.getvalue().encode("utf-8-sig")  # Excel needs the mark to read all letters


def xlsx_bytes(sheets):
    book = Workbook()
    book.remove(book.active)
    for title, titles, rows in sheets:
        sheet = book.create_sheet(title)
        sheet.append(titles)
        for column in sheet[1]:
            column.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for y, row in enumerate(rows, start=2):
            for x, value in enumerate(row, start=1):
                target = sheet.cell(y, x)
                value = target.value = plain(value)
                if isinstance(value, datetime):
                    target.number_format = "yyyy-mm-dd hh:mm:ss"
                elif is_formula(value):
                    target.data_type = "s"  # save as text, also when it starts with =
                    target.quotePrefix = True  # stay text if a person edits the cell
        for x, name in enumerate(titles, start=1):
            longest = max([len(name), *(len(str(plain(row[x - 1]))) for row in rows)])
            sheet.column_dimensions[get_column_letter(x)].width = min(longest + 2, 60)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def file_response(data, name, extension):
    filename = f"{name}_{timezone.localdate():%Y-%m-%d}.{extension}"
    return HttpResponse(data, content_type=TYPES[extension], headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    })
