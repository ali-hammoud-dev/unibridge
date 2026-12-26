from django.db import connections

from campus_a import models as a
from campus_b import models as b

from .test_sync import SyncCase, set_time, sync


def everything():
    """All documents of both databases."""
    return {
        (alias, name): sorted(map(repr, connections[alias].get_collection(name).find()))
        for alias in ("default", "campus_b")
        for name in connections[alias].database.list_collection_names()
    }


class PreviewTests(SyncCase):
    def preview(self):
        response = self.client.get("/sync/preview/")
        self.assertEqual(response.status_code, 200)
        return response

    def groups(self, response):
        return {title: [change["label"] for change in changes]
                for title, changes in response.context["groups"]}

    def test_preview_shows_every_kind_of_change_and_saves_nothing(self):
        edited, deleted = self.student_a(), self.student_a("Old", "Student", "old@a.example")
        sync()
        for model in (a.Student, b.Student):
            for record in model.objects.all():
                set_time(record, hours=1)
        edited.profile.address = "Zahle"
        edited.save()
        deleted.soft_delete()
        self.student_b()
        self.student_a("Wrong", "Date", "wrong@a.example", birth_date="31/02/2004")

        before = everything()
        response = self.preview()
        self.assertEqual(everything(), before)
        self.assertEqual(self.groups(response), {
            "Would be added": ["Sally Naim"], "Would be updated": ["Ali Hammoud"],
            "Would be deleted": ["Old Student"],
        })
        self.assertContains(response, "Would be rejected (1)")
        self.assertContains(response, "This date does not exist.")

        # The real sync does exactly what the preview said.
        self.assertEqual(sync().counts, response.context["counts"])

    def test_preview_shows_possible_duplicates_and_conflicts(self):
        student = self.student_a()
        sync()
        student.profile.address = "From A"
        student.save()
        in_b = b.Student.objects.get()
        in_b.contact.address = "From B"
        in_b.save()
        self.student_a("Rami", "Khoury", "rami@a.example")
        self.student_b("Rana Khoury", "rana@b.example", birth_date="2004-03-05")
        response = self.preview()
        self.assertContains(response, "Possible duplicate students (1)")
        self.assertContains(response, "Conflicts (1)")
        self.assertContains(response, "From A")

    def test_a_record_with_two_wrong_fields_is_one_rejected_record(self):
        self.student_a(birth_date="wrong", email="wrong")
        response = self.preview()
        self.assertContains(response, "Would be rejected (1)")
        self.assertEqual(len(response.context["rejected"]), 2)

    def test_sync_now_button_on_the_preview_page(self):
        self.student_a()
        page = self.preview().content.decode()
        self.assertIn('action="/sync/"', page.split("<main>")[1])
        self.client.post("/sync/")
        self.assertEqual(b.Student.objects.count(), 1)
        self.assertEqual([len(names) for names in self.groups(self.preview()).values()], [0, 0, 0])
