from unittest import mock

from django.utils import timezone
from pymongo.errors import ConnectionFailure

from campus_a import models as a
from campus_b import models as b
from sync.engine import ENTITIES
from sync.models import SyncRun

from .test_sync import SyncCase, sync


class WebTests(SyncCase):
    def test_all_pages_open(self):
        student = self.student_a(birth_date="wrong")
        course = a.Course.objects.create(dept=self.dept_a, course_code="CS1", title="T", credits=3)
        a.Enrollment.objects.create(student=student, course=course, semester="Fall 2026")
        run = sync().sync_run
        pages = ["/", "/history/", f"/history/{run.pk}/", "/problems/"]
        for campus in "AB":
            for entity in ENTITIES:
                pages += [f"/campus/{campus}/{entity}/", f"/campus/{campus}/{entity}/?q=x",
                          f"/campus/{campus}/{entity}/add/"]
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 200, page)
        self.assertEqual(self.client.get("/history/wrong/").status_code, 404)

    def test_add_edit_sync_delete(self):
        data = {"full_name": "Lara Ghassani", "email": "Lara@B.example", "birth_date": "2004-01-02",
                "dept": str(self.dept_b.pk), "phone": "+961 71 222333", "address": "Tyre", "nationality": ""}
        self.assertRedirects(self.client.post("/campus/B/student/add/", data), "/campus/B/student/")
        self.client.post("/sync/")
        in_a = a.Student.objects.get()
        self.assertEqual((in_a.first_name, in_a.email, in_a.profile.phone),
                         ("Lara", "lara@b.example", "71-222333"))
        self.assertContains(self.client.get("/campus/A/student/?q=lara"), "Ghassani")

        url = f"/campus/A/student/{in_a.pk}/"
        self.assertContains(self.client.get(url), "71-222333")
        self.client.post(url, {"first_name": "Lara", "last_name": "Ghassani", "email": "lara@b.example",
                               "birth_date": "02/01/2004", "dept": str(self.dept_a.pk),
                               "phone": "71-222333", "address": "Zahle", "nationality": ""})
        self.client.post("/sync/")
        self.assertEqual(b.Student.objects.get().contact.address, "Zahle")

        self.client.post(f"{url}delete/")
        self.client.post("/sync/")
        self.assertTrue(b.Student.objects.get().is_deleted)
        self.assertEqual(SyncRun.objects.filter(status="completed").count(), 3)

    def test_form_uses_the_mapping_rules(self):
        self.student_a()
        response = self.client.post("/campus/A/student/add/", {
            "first_name": "X", "last_name": "Y", "email": "ali@a.example",
            "birth_date": "2004-01-02", "dept": str(self.dept_a.pk), "phone": "1"})
        self.assertContains(response, "The date must be DD/MM/YYYY.")
        self.assertContains(response, "7 or 8 digits")
        self.assertContains(response, "already uses this value")

    def test_record_in_use_cannot_be_deleted(self):
        self.student_a()
        url = f"/campus/A/department/{self.dept_a.pk}/delete/"
        self.assertContains(self.client.post(url), "1 student")
        self.dept_a.refresh_from_db()
        self.assertFalse(self.dept_a.is_deleted)

    def test_clear_page_when_a_database_is_stopped(self):
        with mock.patch("web.views.save_first_settings", side_effect=ConnectionFailure("stopped")):
            response = self.client.get("/")
        self.assertContains(response, "Start-Service MongoDB", status_code=503)

    def test_semester_is_a_dropdown(self):
        course = a.Course.objects.create(dept=self.dept_a, course_code="CS1", title="T", credits=3)
        data = {"student": str(self.student_a().pk), "course": str(course.pk), "grade": ""}
        url = "/campus/A/enrollment/add/"
        semester = f"Fall {timezone.localdate().year}"
        self.assertContains(self.client.get(url), f'<option value="{semester}">')
        self.assertContains(self.client.post(url, {**data, "semester": "fall 26"}), "not one of the available")
        self.assertRedirects(self.client.post(url, {**data, "semester": semester}), "/campus/A/enrollment/")
        old = a.Enrollment.objects.get()
        a.Enrollment.objects.update(semester="Fall 2001")
        self.assertContains(self.client.get(f"/campus/A/enrollment/{old.pk}/"),
                            '<option value="Fall 2001" selected>')
