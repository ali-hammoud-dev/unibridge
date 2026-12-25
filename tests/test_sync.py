"""Sync tests. They use two real, temporary MongoDB databases."""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TransactionTestCase

from campus_a import models as a
from campus_b import models as b
from config.base import now_ms
from sync.engine import SyncAlreadyRunning, SyncEngine
from sync.models import DataQualityError, RecordLink, SourceSystem, SyncRun


def sync(**options):
    return SyncEngine(**options).run()


def set_time(record, **ago):
    """Pretend the record was changed some time ago."""
    type(record).objects.filter(pk=record.pk).update(updated_at=now_ms() - timedelta(**ago))


class SyncCase(TransactionTestCase):
    databases = {"default", "campus_b"}

    def setUp(self):
        self.dept_a = a.Department.objects.create(dept_code="CS", dept_name="Computer Science")
        self.dept_b = b.Department.objects.create(code="CMPS", title="Computer Science")

    def student_a(self, first="Ali", last="Hammoud", email="ali@a.example", **values):
        data = {"dept": self.dept_a, "birth_date": "05/03/2004",
                "profile": a.Profile(phone="03-123456", address="Beirut", nationality="Lebanese")}
        return a.Student.objects.create(first_name=first, last_name=last, email=email, **{**data, **values})

    def student_b(self, name="Sally Naim", email="sally@b.example", **values):
        data = {"dept": self.dept_b, "birth_date": "2003-07-21",
                "contact": b.Contact(phone="+961 70 654321", address="Tyre", nationality="Lebanese")}
        return b.Student.objects.create(full_name=name, email=email, **{**data, **values})

    def open_problems(self):
        return DataQualityError.objects.filter(status="open")


class CopyTests(SyncCase):
    def test_new_records_are_copied_in_the_other_format(self):
        student_a, student_b = self.student_a(), self.student_b()
        course = a.Course.objects.create(dept=self.dept_a, course_code="CS513", title="Databases", credits=3)
        a.Enrollment.objects.create(student=student_a, course=course, semester="Fall 2026", grade=3.7)
        sync()

        in_b = b.Student.objects.get(email="ali@a.example")
        self.assertEqual((in_b.full_name, in_b.birth_date), ("Ali Hammoud", "2004-03-05"))
        self.assertEqual(in_b.contact.phone, "+961 3 123456")
        self.assertEqual(in_b.dept, self.dept_b)
        in_a = a.Student.objects.get(email="sally@b.example")
        self.assertEqual((in_a.first_name, in_a.last_name, in_a.birth_date), ("Sally", "Naim", "21/07/2003"))
        self.assertEqual(in_a.profile.phone, "70-654321")
        self.assertEqual(in_a.dept, self.dept_a)
        self.assertEqual(b.Enrollment.objects.get().grade, "A-")
        self.assertIsNone(b.Course.objects.get().instructor_id)

    def test_second_sync_changes_nothing(self):
        self.student_a()
        self.student_b()
        sync()
        self.assertEqual(sync().changes, [])
        self.assertEqual((a.Student.objects.count(), b.Student.objects.count()), (2, 2))

    def test_edits_go_in_both_directions(self):
        student_a, student_b = self.student_a(), self.student_b()
        sync()
        student_a.profile.address = "Zahle"
        student_a.save()
        student_b.full_name = "Sally M Naim"
        student_b.save()
        engine = sync()
        self.assertEqual(b.Student.objects.get(email="ali@a.example").contact.address, "Zahle")
        self.assertEqual(a.Student.objects.get(email="sally@b.example").last_name, "M Naim")
        self.assertEqual(engine.counts["conflicts"], 0)

    def test_name_split_is_kept_when_another_field_changes(self):
        self.student_a(first="Mary Ann", last="Khoury")
        sync()
        in_b = b.Student.objects.get()
        in_b.contact.address = "Sidon"
        in_b.save()
        sync()
        in_a = a.Student.objects.get()
        self.assertEqual((in_a.first_name, in_a.last_name), ("Mary Ann", "Khoury"))
        self.assertEqual(in_a.profile.address, "Sidon")

    def test_deletes_are_copied(self):
        student = self.student_a()
        sync()
        student.soft_delete()
        engine = sync()
        self.assertTrue(b.Student.objects.get().is_deleted)
        self.assertEqual(engine.counts["deleted_in_b"], 1)
        # The email is free again, so a new student can use it.
        self.student_a(first="New", last="Person")
        sync()
        self.assertEqual(b.Student.objects.filter(is_deleted=False).count(), 1)

    def test_dry_run_saves_nothing(self):
        self.student_a()
        engine = sync(dry_run=True)
        self.assertEqual(engine.counts["new_in_b"], 1)
        self.assertEqual(b.Student.objects.count(), 0)
        self.assertEqual(SyncRun.objects.count() + RecordLink.objects.count(), 0)
        self.assertIsNone(SourceSystem.objects.get(campus="A").last_sync_at)


class ConflictTests(SyncCase):
    def edit_both(self, minutes_a, minutes_b):
        student = self.student_a()
        with mock.patch("sync.engine.now_ms", lambda: now_ms() - timedelta(hours=1)):
            set_time(student, hours=2)
            for department in (self.dept_a, self.dept_b):
                set_time(department, hours=2)
            sync()
        student.profile.address = "From A"
        student.save()
        in_b = b.Student.objects.get()
        in_b.contact.address = "From B"
        in_b.save()
        when = now_ms()
        a.Student.objects.update(updated_at=when - timedelta(minutes=minutes_a))
        b.Student.objects.update(updated_at=when - timedelta(minutes=minutes_b))
        return sync()

    def check(self, engine, value, old):
        self.assertEqual(a.Student.objects.get().profile.address, value)
        self.assertEqual(b.Student.objects.get().contact.address, value)
        self.assertEqual(engine.counts["conflicts"], 1)
        saved = SyncRun.objects.get(pk=engine.sync_run.pk).conflicts[0]
        self.assertIn(old, str(saved["old_values"]))
        self.assertEqual(sync().changes, [])

    def test_newest_change_in_b_wins(self):
        self.check(self.edit_both(20, 10), "From B", "From A")

    def test_newest_change_in_a_wins(self):
        self.check(self.edit_both(10, 20), "From A", "From B")

    def test_campus_a_wins_on_equal_times(self):
        self.check(self.edit_both(10, 10), "From A", "From B")


class MatchTests(SyncCase):
    def test_same_person_is_linked_and_blanks_are_filled(self):
        older = self.student_a("Mohammad", "Haidar", "m@a.example", birth_date="12/04/2003")
        set_time(older, hours=1)
        newest = self.student_b("Mohamad Haidar", "m@b.example", birth_date="2003-04-12",
                                contact=b.Contact(phone="", address="Tyre", nationality=""))
        engine = sync()
        self.assertEqual(engine.counts["students_linked"], 1)
        in_a, in_b = a.Student.objects.get(), b.Student.objects.get()
        self.assertEqual((in_a.first_name, in_a.email), ("Mohamad", "m@b.example"))
        self.assertEqual(in_a.profile.phone, "03-123456")
        self.assertEqual((in_b.pk, in_b.contact.phone), (newest.pk, "+961 3 123456"))
        self.assertEqual(sync().changes, [])

    def twins(self):
        self.student_a("Rami", "Haddad", "rami@a.example", birth_date="14/03/2004")
        self.student_b("Rana Haddad", "rana@b.example", birth_date="2004-03-14")
        sync()
        self.assertEqual((a.Student.objects.count(), b.Student.objects.count()), (1, 1))
        return self.open_problems().get(error_type="possible_duplicate")

    def test_similar_people_wait_for_a_person_then_different(self):
        problem = self.twins()
        self.client.post(f"/problems/{problem.pk}/decide/", {"answer": "different"})
        sync()
        self.assertEqual((a.Student.objects.count(), b.Student.objects.count()), (2, 2))
        self.assertEqual(self.open_problems().count(), 0)

    def test_similar_people_wait_for_a_person_then_same(self):
        problem = self.twins()
        self.client.post(f"/problems/{problem.pk}/decide/", {"answer": "same"})
        sync()
        self.assertEqual((a.Student.objects.count(), b.Student.objects.count()), (1, 1))
        self.assertEqual(a.Student.objects.get().email, b.Student.objects.get().email)
        self.assertEqual(self.open_problems().count(), 0)


class BadDataTests(SyncCase):
    def test_bad_record_is_rejected_then_accepted_after_the_fix(self):
        student = self.student_a(birth_date="31/02/2004", email="")
        engine = sync()
        self.assertEqual(engine.counts["rejected_a"], 1)
        self.assertEqual(set(self.open_problems().values_list("field_name", flat=True)),
                         {"birth_date", "email"})
        self.assertEqual(b.Student.objects.count(), 0)
        sync()
        self.assertEqual(self.open_problems().count(), 2)  # not saved twice
        student.birth_date, student.email = "28/02/2004", "ali@a.example"
        student.save()
        sync()
        self.assertEqual(self.open_problems().count(), 0)
        self.assertEqual(b.Student.objects.get().birth_date, "2004-02-28")

    def test_bad_edit_does_not_damage_the_other_campus(self):
        student = self.student_a()
        sync()
        student.birth_date = "wrong"
        student.save()
        sync()
        self.assertEqual(b.Student.objects.get().birth_date, "2004-03-05")
        self.assertEqual(self.open_problems().count(), 1)

    def test_email_used_by_another_student(self):
        self.student_a(email="same@x.example")
        self.student_b(email="same@x.example")
        engine = sync()
        self.assertEqual((engine.counts["rejected_a"], engine.counts["rejected_b"]), (1, 1))
        self.assertEqual(set(self.open_problems().values_list("field_name", flat=True)), {"email"})


class SafetyTests(SyncCase):
    def test_only_one_sync_at_a_time(self):
        running = SyncRun.objects.create(started_at=now_ms(), status="running")
        with self.assertRaises(SyncAlreadyRunning):
            sync()
        SyncRun.objects.filter(pk=running.pk).update(started_at=now_ms() - timedelta(minutes=16))
        sync()
        self.assertEqual(SyncRun.objects.get(pk=running.pk).status, "failed")

    def test_failed_sync_can_run_again_without_duplicates(self):
        self.student_a()
        self.student_b()
        # Stop after the copies are written, but before the links are saved.
        with mock.patch.object(RecordLink.objects.__class__, "bulk_create", side_effect=RuntimeError("stop")):
            with self.assertRaises(RuntimeError):
                sync()
        self.assertEqual(SyncRun.objects.first().status, "failed")
        self.assertIsNone(SourceSystem.objects.get(campus="A").last_sync_at)
        sync()
        self.assertEqual((a.Student.objects.count(), b.Student.objects.count()), (2, 2))
        self.assertEqual(sync().changes, [])

    def test_edit_during_a_sync_is_not_lost(self):
        student = self.student_a()
        sync()
        student.profile.address = "First"
        student.save()
        original = SyncEngine._write

        def edit_first(engine, side, entity, doc, values):
            other = b.Student.objects.get()
            other.contact.address = "During sync"
            other.save()
            return original(engine, side, entity, doc, values)

        with mock.patch.object(SyncEngine, "_write", edit_first):
            sync()
        self.assertEqual(b.Student.objects.get().contact.address, "During sync")
        sync()
        self.assertEqual(a.Student.objects.get().profile.address, "During sync")


class SampleDataTests(TransactionTestCase):
    databases = {"default", "campus_b"}

    def test_sample_data_and_command(self):
        out = StringIO()
        call_command("load_sample_data", stdout=out)
        call_command("sync_campuses", trigger="weekly", stdout=out)
        run = SyncRun.objects.get()
        self.assertEqual((run.trigger, run.status), ("weekly", "completed"))
        self.assertEqual(run.counts["students_linked"], 6)
        self.assertEqual(run.counts["to_check"], 1)
        self.assertEqual((run.counts["rejected_a"], run.counts["rejected_b"]), (4, 2))
        self.assertEqual(sync().changes, [])
