from django.urls import path, re_path

from . import views

RECORDS = r"^campus/(?P<campus>[AB])/(?P<entity>department|instructor|course|student|enrollment)/"
STUDENT = r"^campus/(?P<campus>[AB])/student/(?P<record_id>[0-9a-f]{24})/"

urlpatterns = [
    path("", views.home, name="home"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("sync/preview/", views.sync_preview, name="sync_preview"),
    path("sync/", views.sync_now, name="sync_now"),
    path("history/", views.history, name="history"),
    path("history/<str:run_id>/", views.run_detail, name="run_detail"),
    path("history/export.<str:extension>", views.export_history, name="export_history"),
    path("history/<str:run_id>/export.<str:extension>", views.export_run, name="export_run"),
    path("problems/", views.problems, name="problems"),
    path("problems/<str:problem_id>/decide/", views.decide, name="decide"),
    re_path(RECORDS + r"$", views.record_list, name="record_list"),
    re_path(STUDENT + r"transcript/$", views.transcript, name="transcript"),
    re_path(STUDENT + r"transcript\.pdf$", views.transcript_download, name="transcript_pdf"),
    re_path(r"^campus/(?P<campus>[AB])/(?P<entity>student|enrollment)/export\.(?P<extension>csv|xlsx)$",
            views.export_records, name="export_records"),
    re_path(RECORDS + r"add/$", views.record_form, name="record_add"),
    re_path(RECORDS + r"(?P<record_id>[0-9a-f]{24})/$", views.record_form, name="record_edit"),
    re_path(RECORDS + r"(?P<record_id>[0-9a-f]{24})/delete/$", views.record_delete, name="record_delete"),
]
