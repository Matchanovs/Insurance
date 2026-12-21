from django.urls import path

from . import views

app_name = "claims"
urlpatterns = [
    path("", views.claim_list, name="list"),
    path("ai/", views.pending, name="pending"),
    path("ai/<uuid:pk>/", views.pending_decide, name="pending_decide"),
    path("new/<uuid:policy_pk>/", views.create, name="create"),
    path("<uuid:pk>/", views.detail, name="detail"),
    path("<uuid:pk>/facts/", views.save_facts, name="facts"),
    path("<uuid:pk>/loan/", views.loan_edit, name="loan_new"),
    path("<uuid:pk>/loan/<uuid:loan_pk>/", views.loan_edit, name="loan_edit"),
    path("<uuid:pk>/loan/<uuid:loan_pk>/delete/", views.loan_delete, name="loan_delete"),
    path("<uuid:pk>/note/", views.note, name="note"),
    path("<uuid:pk>/assign/", views.assign, name="assign"),
    path("<uuid:pk>/applicant/", views.applicant, name="applicant"),
    path("<uuid:pk>/checks/", views.run_checks, name="run_checks"),
    path("<uuid:pk>/override/", views.override, name="override"),
    path("<uuid:pk>/exclusions/", views.exclusions, name="exclusions"),
]
