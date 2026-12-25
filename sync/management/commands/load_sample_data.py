"""Made-up data for both campuses, with planned problems for the sync to find."""
import random
from datetime import date, timedelta

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from config.base import now_ms
from sync.engine import APPS, ENTITIES
from sync.mappings import SCALE
from sync.models import DataQualityError, FieldMapping, RecordLink, SourceSystem, SyncRun

FIRST = ["Adam", "Bilal", "Carla", "Dana", "Elias", "Farah", "George", "Hiba", "Ibrahim", "Jad",
         "Karim", "Layla", "Maya", "Nabil", "Omar", "Petra", "Rami", "Sara", "Tarek", "Yara"]
LAST = ["Aoun", "Bazzi", "Chahine", "Daher", "Fares", "Gemayel", "Harb", "Issa", "Jaber",
        "Khoury", "Lahoud", "Mansour", "Nasser", "Rahme", "Saab", "Tannous", "Younes", "Zein"]
CITIES = ["Beirut", "Tripoli", "Sidon", "Tyre", "Zahle", "Byblos", "Baalbek", "Nabatieh"]

# (Campus A name, Campus B name, birth date): the same people, written a little differently.
SHARED_STUDENTS = [
    (("Mohammad", "Haidar"), "Mohamad Haidar", date(2003, 4, 12)),
    (("Nour", "El Hajj"), "Nour El-Hajj", date(2004, 9, 3)),
    (("Christelle", "Abi Nader"), "Christel Abi Nader", date(2002, 1, 25)),
    (("Hussein", "Mokdad"), "Hussein Mokdad", date(2003, 11, 8)),
    (("Joelle", "Maalouf"), "Joelle Malouf", date(2005, 2, 17)),
    (("Abdallah", "Sleiman"), "Abdalla Sleiman", date(2004, 6, 30)),
]
DEPARTMENTS_A = [("CS", "Computer Science"), ("MATH", "Mathematics"), ("BUS", "Business"),
                 ("PHYS", "Physics")]
DEPARTMENTS_B = [("CMPS", "Computer Science"), ("MTHS", "Mathematics"), ("BADM", "Business"),
                 ("ENGL", "English")]
COURSES_A = [("CS101", "Introduction to Programming", 3, 0), ("CS210", "Data Structures", 3, 0),
             ("CS513", "Databases", 3, 0), ("MATH201", "Calculus", 4, 1),
             ("BUS110", "Accounting", 3, 2), ("PHYS101", "General Physics", 4, 3)]
COURSES_B = [("CS101", "Introduction to Programming", 3, 0), ("CS513", "Databases", 3, 0),
             ("CS330", "Web Development", 3, 0), ("MATH201", "Calculus", 4, 1),
             ("BUS220", "Marketing", 3, 2), ("ENGL102", "Academic Writing", 3, 3)]
SEMESTERS = ["Fall 2025", "Spring 2026", "Fall 2026"]


def model(side, entity):
    return apps.get_model(APPS[side], entity)


class Command(BaseCommand):
    help = "Prepare both databases and fill them with made-up sample data."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true",
                            help="Delete ALL data in both databases first.")

    def handle(self, *args, reset, **options):
        call_command("init_databases", stdout=self.stdout)
        if any(model(side, entity).objects.exists() for side in APPS for entity in ENTITIES):
            if not reset:
                raise CommandError(
                    "The databases already have data. To delete ALL data and start again, "
                    "run: python manage.py load_sample_data --reset"
                )
        if reset:
            for side in APPS:
                for entity in reversed(ENTITIES):
                    model(side, entity).objects.all().delete()
            for control in (DataQualityError, RecordLink, SyncRun, SourceSystem, FieldMapping):
                control.objects.all().delete()
            call_command("init_databases", stdout=self.stdout)

        self.random = random.Random(513)  # the same data on every computer
        self.now = now_ms()
        self._campus_a()
        self._campus_b()
        for side in APPS:
            totals = ", ".join(f"{model(side, e).objects.count()} {e}s" for e in ENTITIES)
            self.stdout.write(f"Campus {side}: {totals}")
        self.stdout.write(self.style.SUCCESS("Sample data is ready."))

    def _add(self, model_class, **values):
        """Save with a change time somewhere in the last 30 days."""
        record = model_class(**values)
        record.save()
        when = self.now - timedelta(minutes=self.random.randint(60, 43200))
        model_class.objects.filter(pk=record.pk).update(updated_at=when)
        return record

    def _people(self, offset, count):
        """Different names for each campus, so no wrong matches happen by accident."""
        names = [(first, last) for last in LAST for first in FIRST]
        random.Random(7).shuffle(names)
        for first, last in names[offset:offset + count]:
            yield first, last, date(2002, 1, 1) + timedelta(days=self.random.randint(0, 1400))

    def _phone(self):
        return self.random.choice(["3", "70", "71", "76", "81"]), f"{self.random.randint(0, 999999):06d}"

    def _campus_a(self):
        from campus_a.models import Course, Department, Enrollment, Instructor, Profile, Student

        depts = [self._add(Department, dept_code=c, dept_name=n) for c, n in DEPARTMENTS_A]
        teachers = [
            self._add(Instructor, dept=dept, first_name=first, last_name=last, email=email)
            for dept, first, last, email in [
                (depts[0], "Samir", "Barakat", "samir.barakat@unibridge.example"),  # in both
                (depts[1], "Rita", "Ghanem", "rita.ghanem@campus-a.example"),
                (depts[2], "Walid", "Sfeir", "walid.sfeir@campus-a.example"),
                (depts[3], "Mona", "Karam", "mona.karam@campus-a.example"),
            ]
        ]
        courses = [
            self._add(Course, dept=depts[i], instructor=teachers[i], course_code=code,
                      title=title, credits=credits)
            for code, title, credits, i in COURSES_A
        ]
        people = [(*name, born) for name, _, born in SHARED_STUDENTS]
        people += list(self._people(0, 24))
        students = []
        for first, last, born in people:
            area, number = self._phone()
            email = f"{first}.{last}".lower().replace(" ", "")
            students.append(self._add(
                Student, dept=self.random.choice(depts), first_name=first, last_name=last,
                email=f"{email}@campus-a.example", birth_date=born.strftime("%d/%m/%Y"),
                profile=Profile(phone=f"{area.zfill(2)}-{number}",
                                address=self.random.choice(CITIES), nationality="Lebanese"),
            ))
        for student in students:
            for course in self.random.sample(courses, 2):
                self._add(Enrollment, student=student, course=course,
                          semester=self.random.choice(SEMESTERS),
                          grade=self.random.choice(list(SCALE.values())[:8]))

        # Planned problems
        def bad(first, last, **values):
            data = {"dept": depts[0], "email": f"{first}.{last}@campus-a.example".lower(),
                    "birth_date": "10/10/2003",
                    "profile": Profile(phone="03-111222", address="Beirut", nationality="Lebanese")}
            return self._add(Student, first_name=first, last_name=last, **{**data, **values})

        bad("Wrong", "Date", birth_date="31/02/2004")
        bad("Missing", "Email", email="")
        bad("Bad", "Phone", profile=Profile(phone="12345", address="Tyre", nationality="Lebanese"))
        self._add(Enrollment, student=students[0], course=courses[5], semester="Fall 2024", grade=3.55)
        # Twins: same birth date and similar names, but two different people.
        bad("Rami", "Haddad", birth_date="14/03/2004")

    def _campus_b(self):
        from campus_b.models import Contact, Course, Department, Enrollment, Instructor, Student

        depts = [self._add(Department, code=c, title=t) for c, t in DEPARTMENTS_B]
        teachers = [
            self._add(Instructor, dept=dept, full_name=name, email=email)
            for dept, name, email in [
                (depts[0], "Samir Barakat", "samir.barakat@unibridge.example"),  # in both
                (depts[1], "Fadi Najjar", "fadi.najjar@campus-b.example"),
                (depts[2], "Lina Azar", "lina.azar@campus-b.example"),
                (depts[3], "Paul Bitar", "paul.bitar@campus-b.example"),
            ]
        ]
        courses = [
            self._add(Course, dept=depts[i], instructor=teachers[i], code=code, name=name,
                      credits=credits)
            for code, name, credits, i in COURSES_B
        ]
        people = [(name, born) for _, name, born in SHARED_STUDENTS]
        people += [(f"{first} {last}", born) for first, last, born in self._people(24, 20)]
        students = []
        for number_in_list, (name, born) in enumerate(people):
            area, number = self._phone()
            email = name.lower().replace(" ", ".")
            students.append(self._add(
                Student, dept=self.random.choice(depts), full_name=name,
                email=f"{email}@campus-b.example", birth_date=born.isoformat(),
                # The first two shared students have no address in Campus B.
                contact=Contact(phone=f"+961 {area} {number}",
                                address="" if number_in_list < 2 else self.random.choice(CITIES),
                                nationality="Lebanese"),
            ))
        for student in students:
            for course in self.random.sample(courses, 2):
                self._add(Enrollment, student=student, course=course,
                          semester=self.random.choice(SEMESTERS),
                          grade=self.random.choice(list(SCALE)[:8]))

        # Planned problems
        contact = Contact(phone="+961 3 333444", address="Sidon", nationality="Lebanese")
        self._add(Student, dept=depts[1], full_name="Missing Birthdate", birth_date="",
                  email="missing.birthdate@campus-b.example", contact=contact)
        self._add(Enrollment, student=students[1], course=courses[5], semester="Fall 2024", grade="Z")
        self._add(Student, dept=depts[1], full_name="Rana Haddad", birth_date="2004-03-14",
                  email="rana.haddad@campus-b.example", contact=contact)
