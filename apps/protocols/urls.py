from django.urls import path

from . import views

app_name = "protocols"
urlpatterns = [
    path("claim/<uuid:claim_pk>/draft/", views.draft, name="draft"),
    path("claim/<uuid:claim_pk>/upload/", views.upload, name="upload"),
    path("template/<uuid:pk>/activate/", views.activate, name="activate"),
    path("template/<uuid:pk>/download/", views.download, name="template_download"),
]
