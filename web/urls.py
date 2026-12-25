from django.urls import path, re_path

from . import views

RECORDS = r"^campus/(?P<campus>[AB])/(?P<entity>department|instructor|course|student|enrollment)/"

urlpatterns = [
    path("", views.home, name="home"),
    path("sync/", views.sync_now, name="sync_now"),
    path("history/", views.history, name="history"),
    path("history/<str:run_id>/", views.run_detail, name="run_detail"),
    path("problems/", views.problems, name="problems"),
    path("problems/<str:problem_id>/decide/", views.decide, name="decide"),
    re_path(RECORDS + r"$", views.record_list, name="record_list"),
    re_path(RECORDS + r"add/$", views.record_form, name="record_add"),
    re_path(RECORDS + r"(?P<record_id>[0-9a-f]{24})/$", views.record_form, name="record_edit"),
    re_path(RECORDS + r"(?P<record_id>[0-9a-f]{24})/delete/$", views.record_delete, name="record_delete"),
]
