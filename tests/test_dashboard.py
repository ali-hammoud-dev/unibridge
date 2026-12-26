from datetime import timedelta
from pathlib import Path

from django.contrib.staticfiles import finders

from config.base import now_ms
from sync.models import SyncRun

from .test_sync import SyncCase, sync


class DashboardTests(SyncCase):
    def charts(self):
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 200)
        return {chart["name"]: chart for chart in response.context["charts"]}

    def test_empty_dashboard(self):
        response = self.client.get("/dashboard/")
        self.assertContains(response, "No syncs yet.")
        self.assertContains(response, "No open problems.")

    def test_only_active_records_are_counted(self):
        self.student_a()
        self.student_a(first="Old", last="Student", email="old@a.example").soft_delete()
        self.student_b()
        rows = dict(self.charts()["records"]["rows"])
        self.assertEqual(rows["Students"], (1, 1))
        self.assertEqual(rows["Departments"], (1, 1))

    def test_open_problems_by_type(self):
        bad = self.student_a(birth_date="wrong")
        self.student_a(first="Rami", last="Khoury", email="rami@a.example")
        self.student_b(name="Rana Khoury", email="rana@b.example", birth_date="2004-03-05")
        sync()
        self.assertEqual(dict(self.charts()["problems"]["rows"]),
                         {"Rejected (student)": (1,), "Possible duplicate (student)": (1,)})
        bad.soft_delete()  # still open until the next sync, but the record is gone
        self.assertEqual(dict(self.charts()["problems"]["rows"]), {"Possible duplicate (student)": (1,)})

    def test_changes_per_sync(self):
        student = self.student_a()
        self.student_b()
        sync()
        student.soft_delete()
        sync()
        rows = self.charts()["changes"]["rows"]
        self.assertEqual([values for _, values in rows], [(2, 0, 0), (0, 0, 1)])

    def test_failed_and_running_syncs(self):
        SyncRun.objects.create(started_at=now_ms() - timedelta(hours=1), status="failed")
        SyncRun.objects.create(started_at=now_ms(), status="running")
        rows = self.charts()["changes"]["rows"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][0].endswith("(failed)"))

    def test_chart_library_is_a_local_file(self):
        page = self.client.get("/dashboard/").content.decode()
        self.assertNotIn('src="http', page)
        self.assertNotIn('src="//', page)
        for name in ("web/vendor/chart-4.6.4.umd.min.js", "web/dashboard.js"):
            self.assertIn(f'src="/static/{name}"', page)
            self.assertTrue(Path(finders.find(name)).is_file())
