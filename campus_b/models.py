"""Campus B: full name in one field, dates as YYYY-MM-DD, letter grades (A-)."""
from django.db import models
from django_mongodb_backend.fields import EmbeddedModelField
from django_mongodb_backend.models import EmbeddedModel

from config.base import CampusRecord, unique_when_active


class Department(CampusRecord):
    code = models.CharField(max_length=20)
    title = models.CharField(max_length=120)

    class Meta:
        db_table = "department"
        ordering = ["code"]
        constraints = [unique_when_active("b_department_code", "code")]

    def __str__(self):
        return f"{self.code} - {self.title}"


class Instructor(CampusRecord):
    dept = models.ForeignKey(Department, models.PROTECT, null=True, verbose_name="department")
    full_name = models.CharField(max_length=160)
    email = models.CharField(max_length=160)

    class Meta:
        db_table = "instructor"
        ordering = ["full_name"]
        constraints = [unique_when_active("b_instructor_email", "email", email__gt="")]

    def __str__(self):
        return self.full_name


class Course(CampusRecord):
    dept = models.ForeignKey(Department, models.PROTECT, null=True, verbose_name="department")
    instructor = models.ForeignKey(Instructor, models.PROTECT, null=True, blank=True)
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=160)
    credits = models.IntegerField()

    class Meta:
        db_table = "course"
        ordering = ["code"]
        constraints = [unique_when_active("b_course_code", "code")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class Contact(EmbeddedModel):
    """Contact details, stored inside the student."""

    phone = models.CharField(max_length=40, blank=True)
    address = models.CharField(max_length=200, blank=True)
    nationality = models.CharField(max_length=60, blank=True)

    class Meta:
        managed = False  # part of student, so it needs no collection


class Student(CampusRecord):
    dept = models.ForeignKey(Department, models.PROTECT, null=True, verbose_name="department")
    full_name = models.CharField(max_length=160)
    email = models.CharField(max_length=160)
    birth_date = models.CharField(max_length=20, help_text="YYYY-MM-DD")
    contact = EmbeddedModelField(Contact, null=True, blank=True)

    class Meta:
        db_table = "student"
        ordering = ["full_name"]
        constraints = [unique_when_active("b_student_email", "email", email__gt="")]

    def __str__(self):
        return self.full_name


class Enrollment(CampusRecord):
    student = models.ForeignKey(Student, models.PROTECT)
    course = models.ForeignKey(Course, models.PROTECT)
    semester = models.CharField(max_length=30, help_text="Example: Fall 2026")
    grade = models.CharField(max_length=2, blank=True, help_text="Letter grade, example: A-")

    class Meta:
        db_table = "enrollment"
        ordering = ["semester", "id"]
        constraints = [unique_when_active("b_enrollment_once", "student", "course", "semester")]

    def __str__(self):
        return f"{self.student} / {self.course} / {self.semester}"
