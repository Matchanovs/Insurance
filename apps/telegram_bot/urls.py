from django.urls import path

from . import views

app_name = "telegram"
urlpatterns = [
    path("connect/", views.connect_staff, name="connect"),
    path("bot/<uuid:pk>/test/", views.test_bot, name="test"),
    path("claim/<uuid:claim_pk>/link/", views.make_link, name="make_link"),
    path("claim/<uuid:claim_pk>/remind/", views.remind, name="remind"),
    path("<uuid:pk>/", views.webhook, name="webhook"),
]
