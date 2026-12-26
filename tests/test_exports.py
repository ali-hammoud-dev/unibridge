import csv
import io

from django.test import SimpleTestCase
from openpyxl import load_workbook

from campus_a import models as a
from campus_b import models as b
from web.exports import csv_bytes, xlsx_bytes

from .test_sync import SyncCase, sync


def read_csv(data):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


class FormulaTests(SimpleTestCase):
    BAD = ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "  =1+1", '=HYPERLINK("http://x","y")', "＝1+1"]

    def test_csv_formulas_become_text(self):
        rows = read_csv(csv_bytes(("T", ["X"], [[value] for value in self.BAD])))
        self.assertEqual([row[0] for row in rows[1:]], [f"'{value}" for value in self.BAD])

    def test_excel_formulas_become_text(self):
        book = load_workbook(io.BytesIO(xlsx_bytes([("T", ["X"], [[value] for value in self.BAD])])))
        cells = [row[0] for row in book["T"].iter_rows(min_row=2)]
        self.assertEqual({cell.data_type for cell in cells}, {"s"})
        self.assertTrue(all(cell.quotePrefix for cell in cells))
        self.assertEqual(cells[0].value, "=1+1")

    def test_normal_values_do_not_change(self):
        rows = read_csv(csv_bytes(("T", ["X", "Y", "Z", "N"], [["A-", 3.7, -2, None], ["علي, X", 0, "", "a=b"]])))
        self.assertEqual(rows[1:], [["A-", "3.7", "-2", ""], ["علي, X", "0", "", "a=b"]])

    def test_letters_that_excel_does_not_allow(self):
        book = load_workbook(io.BytesIO(xlsx_bytes([("T", ["X"], [["a\x00b"]])])))
        self.assertEqual(book["T"]["A2"].value, "ab")


class ExportTests(SyncCase):
    def get(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        self.assertIn("attachment", response["Content-Disposition"])
        return response.content

    def table(self, url):
        """The same table from the CSV and from the Excel file, without the last column."""
        rows = [row[:-1] for row in read_csv(self.get(f"{url}.csv"))]
        sheet = load_workbook(io.BytesIO(self.get(f"{url}.xlsx"))).worksheets[0]
        in_excel = [["" if v is None else str(v) for v in row[:-1]] for row in sheet.iter_rows(values_only=True)]
        self.assertEqual(in_excel, [[value.removeprefix("'") for value in row] for row in rows])
        return rows

    def test_students(self):
        self.student_a()
        self.student_a("Old", "Student", "old@a.example").soft_delete()
        self.student_b()
        self.assertEqual(self.table("/campus/A/student/export")[1:], [
            ["Ali", "Hammoud", "ali@a.example", "05/03/2004", "03-123456", "Beirut", "Lebanese", "CS"]])
        self.assertEqual(self.table("/campus/B/student/export")[1:], [
            ["Sally Naim", "sally@b.example", "2003-07-21", "'+961 70 654321", "Tyre", "Lebanese", "CMPS"]])

    def test_enrollments(self):
        course = a.Course.objects.create(dept=self.dept_a, course_code="CS1", title="Intro", credits=3)
        student = self.student_a()
        a.Enrollment.objects.create(student=student, course=course, semester="Fall 2026", grade=3.7)
        a.Enrollment.objects.create(student=student, course=course, semester="Fall 2025").soft_delete()
        sync()
        start = ["Ali Hammoud", "ali@a.example", "CS1", "Intro", "3", "Fall 2026"]
        self.assertEqual(self.table("/campus/A/enrollment/export")[1:], [[*start, "3.7"]])
        self.assertEqual(self.table("/campus/B/enrollment/export")[1:], [[*start, "A-"]])

    def test_sync_reports(self):
        student = self.student_a(first="=1+1")
        run = sync().sync_run
        rows = self.table("/history/export")
        report = dict(zip(rows[0], rows[1]))
        self.assertEqual((report["Status"], report["Added to B"], report["Added to A"]), ("Completed", "1", "0"))

        student.profile.address = "From A"
        student.save()
        in_b = b.Student.objects.get()
        in_b.contact.address = "@From B"
        in_b.save()
        second = sync().sync_run
        rows = read_csv(self.get(f"/history/{run.pk}/export.csv"))
        self.assertIn(["New", "Student", "'=1+1 Hammoud", "A", "B", "", "", ""], rows)
        rows = read_csv(self.get(f"/history/{second.pk}/export.csv"))
        self.assertTrue(any(row[0] == "Conflict" and "@From B" in row[7] for row in rows))
        book = load_workbook(io.BytesIO(self.get(f"/history/{second.pk}/export.xlsx")))
        self.assertEqual(book.sheetnames, ["Summary", "Changes", "Conflicts"])

    def test_links_and_wrong_addresses(self):
        run = sync().sync_run
        for page, link in [("/campus/A/student/", "/campus/A/student/export.csv"),
                           ("/campus/B/enrollment/", "/campus/B/enrollment/export.xlsx"),
                           ("/history/", "/history/export.xlsx"),
                           (f"/history/{run.pk}/", f"/history/{run.pk}/export.csv")]:
            self.assertContains(self.client.get(page), f'href="{link}"')
        self.assertNotContains(self.client.get("/campus/A/course/"), "Export")
        for url in ("/history/export.exe", f"/history/{run.pk}/export.exe", "/history/wrong/export.csv",
                    "/campus/A/course/export.csv"):
            self.assertEqual(self.client.get(url).status_code, 404, url)
