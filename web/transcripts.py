"""One transcript with the courses of both campuses. Reading only: nothing is saved here."""
import io
import re
from datetime import datetime, timezone as dt_timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from sync.engine import APPS, OTHER
from sync.models import FieldMapping, RecordLink
from sync.rules import RULES, RuleError, is_blank

from .forms import campus_model

SEASONS = {"spring": 1, "summer": 2, "fall": 3}
FIRST = datetime.min.replace(tzinfo=dt_timezone.utc)


def linked_ids(entity, campus, ids):
    """{ID in this campus: ID in the other campus}, from record_link."""
    here, there = f"id_in_{campus.lower()}", f"id_in_{OTHER[campus].lower()}"
    return dict(RecordLink.objects.filter(
        entity=entity, **{f"{here}__in": list(ids)}).values_list(here, there))


def newest(items):
    """The newest record wins. On equal times, Campus A wins, the same as in the sync."""
    return max(items, key=lambda item: (item[1].updated_at or FIRST, item[0] == "A"))


def find_enrollments(students):
    """[(campus, record, campuses)] with every enrollment once. students is {campus: ID}."""
    found = {campus: {} for campus in APPS}
    for campus, pk in students.items():
        records = campus_model(campus, "enrollment").objects.filter(student_id=pk)
        found[campus] = {record.pk: record for record in records}

    # Get the synced copy of each enrollment, even if it was just moved to another student.
    links = linked_ids("enrollment", "A", found["A"])  # Campus A ID -> Campus B ID
    links.update({in_a: in_b for in_b, in_a in linked_ids("enrollment", "B", found["B"]).items()})
    for campus, ids in (("A", links.keys()), ("B", links.values())):
        missing = [pk for pk in ids if pk not in found[campus]]
        records = campus_model(campus, "enrollment").objects.filter(pk__in=missing)
        found[campus].update({record.pk: record for record in records})

    groups = []
    for pk, record in found["A"].items():
        copy = found["B"].pop(links.get(pk), None)
        groups.append([("A", record)] + ([("B", copy)] if copy else []))
    groups += [[("B", record)] for record in found["B"].values()]

    result = []
    for group in groups:
        campus, record = newest(group)
        # The newest copy decides: is it deleted, and which student has it?
        if not record.is_deleted and record.student_id == students.get(campus):
            result.append((campus, record, {side for side, copy in group if not copy.is_deleted}))
    return result


def merge_same_course(items, courses):
    """The same course and semester in both campuses is one enrollment, also before the sync links it."""
    course_links = linked_ids("course", "B", courses["B"])

    def key(campus, record):
        course_id = record.course_id if campus == "A" else course_links.get(record.course_id)
        if course_id is None:  # not linked yet: compare the codes, the same as in the sync
            code = courses["B"][record.course_id].code.strip().upper()
            course_id = next((pk for pk, course in courses["A"].items()
                              if course.course_code.strip().upper() == code), record.course_id)
        return course_id, " ".join((record.semester or "").lower().split())

    groups = {}
    for item in items:
        groups.setdefault(key(item[0], item[1]), []).append(item)
    return [(*newest(group)[:2], set().union(*(item[2] for item in group))) for group in groups.values()]


def grade_values(rule, campus, grade):
    """(letter, points, note). Points are None if the grade does not count."""
    if is_blank(grade):
        return "", None, "No grade yet"
    try:
        letter = rule.to_b([grade])[0] if campus == "A" else str(grade).strip().upper()
        return letter, Decimal(str(rule.to_a([letter])[0])), ""
    except RuleError:
        return str(grade), None, "Not on the grade scale"


def semester_order(name):
    season, _, year = " ".join(name.lower().split()).partition(" ")
    return (int(year) if re.fullmatch(r"\d{4}", year) else 9999, SEASONS.get(season, 9), name)


def build_transcript(campus, student):
    """The transcript of an active student. The same person can also be in the other campus."""
    students, people = {campus: student.pk}, [campus]
    other = OTHER[campus]
    other_pk = linked_ids("student", campus, [student.pk]).get(student.pk)
    if other_pk and campus_model(other, "student").objects.filter(pk=other_pk, is_deleted=False).exists():
        students[other] = other_pk
        people.append(other)

    items = find_enrollments(students)
    courses = {
        side: {course.pk: course for course in campus_model(side, "course").objects.filter(
            pk__in=[record.course_id for c, record, _ in items if c == side], is_deleted=False)}
        for side in APPS
    }
    items = [item for item in items if item[1].course_id in courses[item[0]]]
    items = merge_same_course(items, courses)

    rule = RULES["grade"](FieldMapping.objects.get(entity="enrollment", transform_rule="grade").params)
    rows, points_sum, graded_credits = [], Decimal(0), 0
    for side, record, campuses in items:
        course = courses[side][record.course_id]
        letter, points, note = grade_values(rule, side, record.grade)
        if points is not None:
            points_sum += points * course.credits
            graded_credits += course.credits
        rows.append({
            "semester": record.semester, "campus": " + ".join(sorted(campuses)),
            "code": course.course_code if side == "A" else course.code,
            "title": course.title if side == "A" else course.name,
            "credits": course.credits, "letter": letter, "points": points, "note": note,
        })
    rows.sort(key=lambda row: (semester_order(row["semester"]), row["code"]))
    gpa = None
    if graded_credits:
        gpa = (points_sum / graded_credits).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return {
        "name": str(student), "email": student.email, "birth_date": student.birth_date,
        "campuses": " and ".join(f"Campus {side}" for side in sorted(people)),
        "rows": rows, "gpa": gpa, "graded_credits": graded_credits,
        "all_credits": sum(row["credits"] for row in rows),
        "skipped": sum(row["points"] is None for row in rows),
    }


# --------------------------------------------------------------------- PDF


def pdf_fonts():
    """Arial has more letters than the built-in PDF font, but only Windows is sure to have it."""
    try:
        for name, file in (("UB", "arial.ttf"), ("UB-Bold", "arialbd.ttf")):
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(Path("C:/Windows/Fonts") / file)))
        return "UB", "UB-Bold"
    except (TTFError, OSError):
        return "Helvetica", "Helvetica-Bold"


def transcript_pdf(transcript):
    font, bold = pdf_fonts()
    navy, line = colors.HexColor("#1f4e79"), colors.HexColor("#c9d6e2")
    normal = ParagraphStyle("normal", fontName=font, fontSize=9.5, leading=13)
    right = ParagraphStyle("right", parent=normal, alignment=2)
    head = ParagraphStyle("head", parent=normal, fontName=bold)
    head_right = ParagraphStyle("head_right", parent=head, alignment=2)
    title = ParagraphStyle("title", fontName=bold, fontSize=18, leading=26, textColor=navy)

    def text(value, style=normal):
        return Paragraph(escape(str(value)), style)

    def footer(canvas, document):
        canvas.setFont(font, 8)
        canvas.drawString(18 * mm, 10 * mm, f"UniBridge - unofficial transcript - {timezone.localdate():%d %b %Y}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {document.page}")

    names = ["Semester", "Course", "Title", "Campus", "Credits", "Grade", "Points"]
    table = [[text(name, head_right if name in ("Credits", "Points") else head) for name in names]]
    for row in transcript["rows"]:
        points = "-" if row["points"] is None else row["points"]
        table.append([text(row["semester"]), text(row["code"]), text(row["title"]), text(row["campus"]),
                      text(row["credits"], right), text(row["letter"] or "-"), text(points, right)])
    if not transcript["rows"]:
        table.append([text("No courses yet."), *[""] * 6])
    grid = Table(table, repeatRows=1, colWidths=[w * mm for w in (24, 22, 58, 18, 17, 18, 17)])
    grid.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        *([] if transcript["rows"] else [("SPAN", (0, 1), (-1, 1))]),
    ]))
    gpa = "no grades yet" if transcript["gpa"] is None else transcript["gpa"]
    story = [
        text("Student transcript", title), text(transcript["name"], head),
        text(f"Email: {transcript['email']}"), text(f"Birth date: {transcript['birth_date']}"),
        text(f"Student in: {transcript['campuses']}"), Spacer(1, 6 * mm), grid, Spacer(1, 6 * mm),
        text(f"GPA: {gpa}", head),
        text(f"Credits with a grade: {transcript['graded_credits']} of {transcript['all_credits']}"),
        text("Courses without a valid grade do not count in the GPA."),
    ]
    data = io.BytesIO()
    SimpleDocTemplate(
        data, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
        title=f"Transcript - {transcript['name']}", author="UniBridge",
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    return data.getvalue()
