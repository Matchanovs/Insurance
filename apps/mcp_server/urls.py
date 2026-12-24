from django.urls import path

from . import views

app_name = "mcp"
urlpatterns = [
    path("", views.token_list, name="tokens"),
    path("<uuid:pk>/revoke/", views.token_revoke, name="revoke"),
]
