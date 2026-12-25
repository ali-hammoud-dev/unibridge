"""Forms for the records of both campuses. They use the same rules as the sync."""
from django import forms
from django.apps import apps
from django.utils import timezone

from sync.engine import APPS
from sync.models import FieldMapping
from sync.rules import RULES, RuleError, is_blank

FIELDS = {
    ("A", "department"): ["dept_code", "dept_name"],
    ("B", "department"): ["code", "title"],
    ("A", "instructor"): ["first_name", "last_name", "email", "dept"],
    ("B", "instructor"): ["full_name", "email", "dept"],
    ("A", "course"): ["course_code", "title", "credits", "dept", "instructor"],
    ("B", "course"): ["code", "name", "credits", "dept", "instructor"],
    ("A", "student"): ["first_name", "last_name", "email", "birth_date", "dept"],
    ("B", "student"): ["full_name", "email", "birth_date", "dept"],
    ("A", "enrollment"): ["student", "course", "semester", "grade"],
    ("B", "enrollment"): ["student", "course", "semester", "grade"],
}
EMBEDDED = {"A": "profile", "B": "contact"}  # where a student's contact details are stored
CONTACT_FIELDS = ["phone", "address", "nationality"]


def semester_choices(current=""):
    """Semesters from two years ago to next year, newest first."""
    year = timezone.localdate().year
    names = [f"{season} {y}" for y in range(year + 1, year - 3, -1)
             for season in ("Fall", "Summer", "Spring")]
    if current and current not in names:
        names.append(current)  # keep the value of an older record
    return [("", "---------")] + [(name, name) for name in names]


def grade_choices(campus, current=None):
    """The grades of one campus, from the scale saved in field_mapping."""
    scale = FieldMapping.objects.get(entity="enrollment", transform_rule="grade").params["scale"]
    grades = [str(float(points)) if campus == "A" else letter for letter, points in scale.items()]
    choices = [("", "No grade yet")] + [(grade, grade) for grade in grades]
    if not is_blank(current) and str(current) not in grades:
        choices.append((str(current), f"{current} (not on the grade scale)"))
    return choices


def campus_model(campus, entity):
    return apps.get_model(APPS[campus], entity)


class RecordForm(forms.ModelForm):
    campus = entity = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.ModelChoiceField):
                field.queryset = field.queryset.filter(is_deleted=False)
        if "dept" in self.fields:
            self.fields["dept"].required = True
        if self.entity == "enrollment":
            self.fields["semester"] = forms.ChoiceField(
                choices=semester_choices(self.instance.semester)
            )
            if self.instance._state.adding:
                del self.fields["grade"]  # a student gets the grade later
            else:
                self.fields["grade"] = forms.TypedChoiceField(
                    choices=grade_choices(self.campus, self.instance.grade),
                    coerce=float if self.campus == "A" else str,
                    empty_value=None if self.campus == "A" else "",
                    required=False,
                )
        if self.entity == "student":
            details = getattr(self.instance, EMBEDDED[self.campus])
            hints = {"phone": "Example: " + ("03-123456" if self.campus == "A" else "+961 3 123456")}
            for name in CONTACT_FIELDS:
                self.fields[name] = forms.CharField(
                    required=False, max_length=200, help_text=hints.get(name, ""),
                    initial=getattr(details, name, "") or "",
                )

    def clean(self):
        """Check every value with the rules in field_mapping, so the sync will accept it."""
        data = super().clean()
        for mapping in FieldMapping.objects.filter(entity=self.entity):
            if mapping.transform_rule == "reference":
                continue
            side = mapping.field_a if self.campus == "A" else mapping.field_b
            names = [name.strip().split(".")[-1] for name in side.split("+")]
            values = [data.get(name) for name in names]
            if any(name in self.errors for name in names) or all(is_blank(v) for v in values):
                continue
            rule = RULES[mapping.transform_rule](mapping.params)
            try:
                rule.to_b(values) if self.campus == "A" else rule.to_a(values)
            except RuleError as exc:
                self.add_error(names[0], str(exc))
        for name in ("email", "dept_code", "course_code", "code"):
            if isinstance(data.get(name), str):
                data[name] = data[name].strip()
                data[name] = data[name].lower() if name == "email" else data[name].upper()
        if self.campus == "B" and self.entity == "enrollment" and data.get("grade"):
            data["grade"] = data["grade"].strip().upper()
        self._check_unique(data)
        return data

    def _check_unique(self, data):
        groups = {
            "department": [["dept_code"], ["code"]], "instructor": [["email"]],
            "course": [["course_code"], ["code"]], "student": [["email"]],
            "enrollment": [["student", "course", "semester"]],
        }
        for names in groups[self.entity]:
            if not all(data.get(name) for name in names):
                continue
            found = self._meta.model.objects.filter(
                is_deleted=False, **{name: data[name] for name in names}
            )
            if self.instance.pk:
                found = found.exclude(pk=self.instance.pk)
            if found.exists():
                self.add_error(names[-1], f"Another {self.entity} already uses this value.")

    def save(self, commit=True):
        if self.entity == "student":
            name = EMBEDDED[self.campus]
            details_class = self._meta.model._meta.get_field(name).embedded_model
            values = {field: self.cleaned_data[field].strip() for field in CONTACT_FIELDS}
            setattr(self.instance, name, details_class(**values))
        return super().save(commit)


def record_form_class(campus, entity):
    base = type("Form", (RecordForm,), {"campus": campus, "entity": entity})
    return forms.modelform_factory(
        campus_model(campus, entity), form=base, fields=FIELDS[campus, entity]
    )
