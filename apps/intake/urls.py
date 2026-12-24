from django.urls import path

from . import views

app_name = "intake"
urlpatterns = [
    path("", views.inbox, name="list"),
    path("<uuid:pk>/", views.detail, name="detail"),
    path("<uuid:pk>/open/", views.open_claim, name="open"),
    path("<uuid:pk>/link/", views.link, name="link"),
    path("<uuid:pk>/ignore/", views.ignore, name="ignore"),
    path("mailbox/<uuid:pk>/test/", views.test_mailbox, name="test_mailbox"),
]
