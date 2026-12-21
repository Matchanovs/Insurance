from django.urls import path

from . import views

app_name = "policies"
urlpatterns = [
    path("", views.policy_list, name="list"),
    path("import/", views.import_start, name="import_start"),
    path("import/<uuid:pk>/", views.import_job, name="import"),
    path("<uuid:pk>/", views.policy_detail, name="detail"),
]
