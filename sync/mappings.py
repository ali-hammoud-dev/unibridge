"""The first mapping rules. They are saved in the field_mapping collection.

The sync reads the rules from the database, not from this file.
"""
from django.db import connections

from .models import FieldMapping, SourceSystem

SCALE = {
    "A": 4.0, "A-": 3.7, "B+": 3.3, "B": 3.0, "B-": 2.7, "C+": 2.3,
    "C": 2.0, "C-": 1.7, "D+": 1.3, "D": 1.0, "F": 0.0,
}
CODES = {"CS": "CMPS", "MATH": "MTHS", "BUS": "BADM", "ENG": "ENGL"}

DEPT = ("dept_id", "dept_id", "reference", {"entity": "department"}, True)

# (Campus A field, Campus B field, rule, params, required)
MAPPINGS = {
    "department": [
        ("dept_code", "code", "code", {"codes": CODES}, True),
        ("dept_name", "title", "copy", {}, True),
    ],
    "instructor": [
        ("first_name + last_name", "full_name", "name", {}, True),
        ("email", "email", "email", {}, True),
        DEPT,
    ],
    "course": [
        ("course_code", "code", "copy", {}, True),
        ("title", "name", "copy", {}, True),
        ("credits", "credits", "number", {}, True),
        DEPT,
        ("instructor_id", "instructor_id", "reference", {"entity": "instructor"}, False),
    ],
    "student": [
        ("first_name + last_name", "full_name", "name", {}, True),
        ("email", "email", "email", {}, True),
        ("birth_date", "birth_date", "date", {}, True),
        DEPT,
        ("profile.phone", "contact.phone", "phone", {}, False),
        ("profile.address", "contact.address", "copy", {}, False),
        ("profile.nationality", "contact.nationality", "copy", {}, False),
    ],
    "enrollment": [
        ("student_id", "student_id", "reference", {"entity": "student"}, True),
        ("course_id", "course_id", "reference", {"entity": "course"}, True),
        ("semester", "semester", "copy", {}, True),
        ("grade", "grade", "grade", {"scale": SCALE}, False),
    ],
}


class DatabasesNotReady(Exception):
    def __init__(self):
        super().__init__(
            "The databases are not prepared yet. Run: python manage.py load_sample_data"
        )


def save_first_settings():
    """Add the two source systems and the mapping rules if they are missing."""
    for alias in ("default", "campus_b"):
        if "student" not in connections[alias].database.list_collection_names():
            raise DatabasesNotReady
    for campus in ("A", "B"):
        SourceSystem.objects.get_or_create(
            campus=campus, defaults={"name": f"Campus {campus} database"}
        )
    if not FieldMapping.objects.exists():
        for entity, rows in MAPPINGS.items():
            for position, (field_a, field_b, rule, params, required) in enumerate(rows):
                FieldMapping.objects.create(
                    entity=entity, position=position, field_a=field_a, field_b=field_b,
                    transform_rule=rule, params=params, is_required=required,
                )
