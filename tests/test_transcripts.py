from decimal import Decimal

from campus_a import models as a
from campus_b import models as b
from sync.models import RecordLink

from .test_sync import SyncCase, set_time, sync


class TranscriptTests(SyncCase):
    def setUp(self):
        super().setUp()
        self.in_a = self.student_a()
        self.course_1 = a.Course.objects.create(dept=self.dept_a, course_code="CS1", title="One", credits=3)
        self.course_2 = b.Course.objects.create(dept=self.dept_b, code="CS2", name="Two", credits=1)

    def both_campuses(self):
        """One linked student with one different course in each campus. Only the student is linked."""
        in_b = self.student_b("Ali Hammoud", "ali@a.example", birth_date="2004-03-05")
        RecordLink.objects.create(entity="student", id_in_a=self.in_a.pk, id_in_b=in_b.pk)
        self.enroll_a(3.0)
        b.Enrollment.objects.create(student=in_b, course=self.course_2, semester="Spring 2025", grade="A-")
        return in_b

    def enroll_a(self, grade=None, semester="Fall 2025"):
        return a.Enrollment.objects.create(
            student=self.in_a, course=self.course_1, semester=semester, grade=grade)

    def transcript(self, campus, student):
        response = self.client.get(f"/campus/{campus}/student/{student.pk}/transcript/")
        self.assertEqual(response.status_code, 200)
        return response.context["t"]

    def test_courses_of_both_campuses_and_weighted_gpa(self):
        in_b = self.both_campuses()
        for campus, student in (("A", self.in_a), ("B", in_b)):
            t = self.transcript(campus, student)
            self.assertEqual([(r["code"], r["letter"], r["campus"]) for r in t["rows"]],
                             [("CS2", "A-", "B"), ("CS1", "B", "A")])
            self.assertEqual(t["gpa"], Decimal("3.18"))  # (3.0 * 3 + 3.7 * 1) / 4 = 3.175

    def test_synced_enrollments_are_counted_once(self):
        in_b = self.both_campuses()
        sync()
        self.assertEqual((a.Enrollment.objects.count(), b.Enrollment.objects.count()), (2, 2))
        for campus, student in (("A", self.in_a), ("B", in_b)):
            t = self.transcript(campus, student)
            self.assertEqual([r["campus"] for r in t["rows"]], ["A + B", "A + B"])
            self.assertEqual((t["graded_credits"], t["gpa"]), (4, Decimal("3.18")))

    def test_same_course_in_both_campuses_before_the_link(self):
        in_b = self.both_campuses()
        same = b.Course.objects.create(dept=self.dept_b, code="cs1", name="One", credits=3)
        b.Enrollment.objects.create(student=in_b, course=same, semester="fall 2025", grade="A")
        t = self.transcript("A", self.in_a)
        self.assertEqual([(r["code"].upper(), r["letter"]) for r in t["rows"]], [("CS2", "A-"), ("CS1", "A")])

    def test_newest_copy_is_used(self):
        self.enroll_a(3.0)
        sync()
        copy = b.Enrollment.objects.get()
        set_time(a.Enrollment.objects.get(), hours=1)
        copy.grade = "A"
        copy.save()
        self.assertEqual(self.transcript("A", self.in_a)["gpa"], Decimal("4.00"))
        copy.soft_delete()
        self.assertEqual(self.transcript("A", self.in_a)["rows"], [])

    def test_enrollment_moved_to_another_student(self):
        record = self.enroll_a(3.0)
        sync()
        set_time(b.Enrollment.objects.get(), hours=1)
        record.student = self.student_a("Omar", "Saad", "omar@a.example")
        record.save()
        self.assertEqual(self.transcript("B", b.Student.objects.get())["rows"], [])
        self.assertEqual(len(self.transcript("A", record.student)["rows"]), 1)

    def test_courses_without_a_grade_are_skipped(self):
        self.enroll_a(0.0)
        self.enroll_a(None, "Spring 2026")
        self.enroll_a(3.55, "Fall 2026")
        t = self.transcript("A", self.in_a)
        self.assertEqual((t["gpa"], t["graded_credits"], t["all_credits"], t["skipped"]),
                         (Decimal("0.00"), 3, 9, 2))  # an F counts
        self.assertEqual([r["note"] for r in t["rows"]], ["", "No grade yet", "Not on the grade scale"])

    def test_deleted_records_are_ignored(self):
        in_b = self.both_campuses()
        a.Enrollment.objects.get().soft_delete()
        self.assertEqual([r["code"] for r in self.transcript("A", self.in_a)["rows"]], ["CS2"])
        in_b.soft_delete()
        t = self.transcript("A", self.in_a)
        self.assertEqual((t["rows"], t["gpa"], t["campuses"]), ([], None, "Campus A"))
        for page in ("transcript/", "transcript.pdf"):
            self.assertEqual(self.client.get(f"/campus/B/student/{in_b.pk}/{page}").status_code, 404)

    def test_pdf(self):
        self.in_a.first_name = "<b>Ali & Zoé"
        self.in_a.save()
        url = f"/campus/A/student/{self.in_a.pk}/transcript.pdf"
        self.assertTrue(self.client.get(url).content.startswith(b"%PDF"))  # no courses
        for year in range(1950, 2020):  # more than one page
            self.enroll_a(3.7, f"Fall {year}")
        response = self.client.get(url)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_link_in_the_student_list(self):
        self.assertContains(self.client.get("/campus/A/student/"), f"/{self.in_a.pk}/transcript/")
        self.assertNotContains(self.client.get("/campus/A/course/"), "Transcript")
