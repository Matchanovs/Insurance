from django.urls import path

from . import views

app_name = "finance"
urlpatterns = [
    path("payments/", views.queue, name="queue"),
    path("payments/<uuid:claim_pk>/", views.pay, name="pay"),
    path("payments/<uuid:claim_pk>/close/", views.close, name="close"),
    path("reports/", views.reports, name="reports"),
]
