from django.urls import path

from . import views

app_name = "documents"
urlpatterns = [
    path("claim/<uuid:claim_pk>/upload/", views.upload, name="upload"),
    path("<uuid:pk>/", views.detail, name="detail"),
    path("<uuid:pk>/review/", views.review, name="review"),
]
