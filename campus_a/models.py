"""Campus A: split names, dates as DD/MM/YYYY, number grades (3.7)."""
from django.db import models
from django_mongodb_backend.fields import EmbeddedModelField
from django_mongodb_backend.models import EmbeddedModel

from config.base import CampusRecord, unique_when_active


class Department(CampusRecord):
    dept_code = models.CharField(max_length=20)
    dept_name = models.CharField(max_length=120)

    class Meta:
        db_table = "department"
        ordering = ["dept_code"]
        constraints = [unique_when_active("a_department_code", "dept_code")]

    def __str__(self):
        return f"{self.dept_code} - {self.dept_name}"


class Instructor(CampusRecord):
    dept = models.ForeignKey(Department, models.PROTECT, null=True, verbose_name="department")
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80, blank=True)
    email = models.CharField(max_length=160)

    class Meta:
        db_table = "instructor"
        ordering = ["first_name", "last_name"]
        constraints = [unique_when_active("a_instructor_email", "email", email__gt="")]

    def __str__(self):
        return f"{self.first_name} {self.last_name}".strip()


class Course(CampusRecord):
    dept = models.ForeignKey(Department, models.PROTECT, null=True, verbose_name="department")
    instructor = models.ForeignKey(Instructor, models.PROTECT, null=True, blank=True)
    course_code = models.CharField(max_length=20)
    title = models.CharField(max_length=160)
    credits = models.IntegerField()

    class Meta:
        db_table = "course"
        ordering = ["course_code"]
        constraints = [unique_when_active("a_course_code", "course_code")]

    def __str__(self):
        return f"{self.course_code} - {self.title}"


class Profile(EmbeddedModel):
    """Contact details, stored inside the student."""

    phone = models.CharField(max_length=40, blank=True)
    address = models.CharField(max_length=200, blank=True)
    nationality = models.CharField(max_length=60, blank=True)

    class Meta:
        managed = False  # part of student, so it needs no collection


class Student(CampusRecord):
    dept = models.ForeignKey(Department, models.PROTECT, null=True, verbose_name="department")
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80, blank=True)
    email = models.CharField(max_length=160)
    birth_date = models.CharField(max_length=20, help_text="DD/MM/YYYY")
    profile = EmbeddedModelField(Profile, null=True, blank=True)

    class Meta:
        db_table = "student"
        ordering = ["first_name", "last_name"]
        constraints = [unique_when_active("a_student_email", "email", email__gt="")]

    def __str__(self):
        return f"{self.first_name} {self.last_name}".strip()


class Enrollment(CampusRecord):
    student = models.ForeignKey(Student, models.PROTECT)
    course = models.ForeignKey(Course, models.PROTECT)
    semester = models.CharField(max_length=30, help_text="Example: Fall 2026")
    grade = models.FloatField(null=True, blank=True, help_text="4.0 scale, example: 3.7")

    class Meta:
        db_table = "enrollment"
        ordering = ["semester", "id"]
        constraints = [unique_when_active("a_enrollment_once", "student", "course", "semester")]

    def __str__(self):
        return f"{self.student} / {self.course} / {self.semester}"
